"""An in-memory stand-in for the Google Calendar API, enough for the sync engine."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from custom_components.ha_gcalendar_sync.api import ApiError, SyncTokenExpired


class FakeCalendar:
    def __init__(self, cal_id: str, *, utc_times: bool = False) -> None:
        self.cal_id = cal_id
        self.events: dict[str, dict[str, Any]] = {}
        self.changes: list[str] = []
        self.counter = 0
        self.expire_token = False
        # Return times in UTC regardless of what was sent, like a calendar in
        # another time zone formats them differently.
        self.utc_times = utc_times

    def _store(self, event: dict[str, Any]) -> None:
        if self.utc_times:
            for key in ("start", "end"):
                value = event.get(key) or {}
                if "dateTime" in value:
                    value["dateTime"] = (
                        datetime.fromisoformat(value["dateTime"]).astimezone(UTC).isoformat()
                    )
        self.events[event["id"]] = event
        self.changes.append(event["id"])

    # What a person does in Google Calendar -----------------------------------

    def add(self, **fields: Any) -> str:
        self.counter += 1
        event_id = f"{self.cal_id.lower()}{self.counter}"
        self._store({"status": "confirmed", **deepcopy(fields), "id": event_id})
        return event_id

    def add_occurrence(self, master_id: str, suffix: str, **fields: Any) -> str:
        event_id = f"{master_id}_{suffix}"
        self._store(
            {
                "status": "confirmed",
                **deepcopy(fields),
                "id": event_id,
                "recurringEventId": master_id,
            }
        )
        return event_id

    def edit(self, event_id: str, **fields: Any) -> None:
        self._store({**self.events[event_id], **deepcopy(fields)})

    def remove(self, event_id: str) -> None:
        old = self.events.get(event_id, {})
        gone = {"id": event_id, "status": "cancelled"}
        if "recurringEventId" in old:
            gone["recurringEventId"] = old["recurringEventId"]
        elif "_" in event_id:
            gone["recurringEventId"] = event_id.partition("_")[0]
        self._store(gone)
        if "_" not in event_id:
            for other_id, other in list(self.events.items()):
                if other.get("recurringEventId") == event_id and other["status"] != "cancelled":
                    self._store(
                        {"id": other_id, "status": "cancelled", "recurringEventId": event_id}
                    )

    def live(self) -> list[dict[str, Any]]:
        return [e for e in self.events.values() if e["status"] != "cancelled"]

    def copies(self) -> list[dict[str, Any]]:
        return [e for e in self.live() if "extendedProperties" in e]


class FakeApi:
    def __init__(self, *calendars: FakeCalendar) -> None:
        self.calendars = {cal.cal_id: cal for cal in calendars}
        self.writes = 0

    async def async_list_events(self, calendar_id: str, sync_token: str | None):
        cal = self.calendars[calendar_id]
        if sync_token is not None and cal.expire_token:
            cal.expire_token = False
            raise SyncTokenExpired(410, "fullSyncRequired")
        if sync_token is None:
            items = [
                e
                for e in cal.events.values()
                if e["status"] != "cancelled" or "recurringEventId" in e
            ]
        else:
            ids = dict.fromkeys(cal.changes[int(sync_token) :])
            items = [cal.events[event_id] for event_id in ids]
        return deepcopy(items), str(len(cal.changes))

    async def async_insert_event(self, calendar_id: str, body: dict[str, Any]):
        self.writes += 1
        cal = self.calendars[calendar_id]
        event_id = cal.add(**body)
        return deepcopy(cal.events[event_id])

    async def async_patch_event(self, calendar_id: str, event_id: str, body: dict[str, Any]):
        self.writes += 1
        cal = self.calendars[calendar_id]
        event = cal.events.get(event_id)
        if event is None or event["status"] == "cancelled":
            master_id = event_id.partition("_")[0]
            master = cal.events.get(master_id)
            if "_" not in event_id or master is None or master["status"] == "cancelled":
                raise ApiError(404, "Not Found")
            event = {"id": event_id, "recurringEventId": master_id, "status": "confirmed"}
        cal._store({**event, **deepcopy(body)})
        return deepcopy(cal.events[event_id])

    async def async_delete_event(self, calendar_id: str, event_id: str) -> None:
        cal = self.calendars[calendar_id]
        event = cal.events.get(event_id)
        if event is not None and event["status"] == "cancelled":
            return
        if event is None and ("_" not in event_id or event_id.partition("_")[0] not in cal.events):
            return
        self.writes += 1
        cal.remove(event_id)
