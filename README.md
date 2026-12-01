# HA Gcalendar Sync

[![HACS: Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![Validate](https://github.com/4Sayken/ha-gcalendar-sync/actions/workflows/validate.yml/badge.svg)](https://github.com/4Sayken/ha-gcalendar-sync/actions/workflows/validate.yml)
[![Tests](https://github.com/4Sayken/ha-gcalendar-sync/actions/workflows/tests.yml/badge.svg)](https://github.com/4Sayken/ha-gcalendar-sync/actions/workflows/tests.yml)

Copy the events you choose from one calendar to another, inside Home
Assistant. Pick a calendar to sync **from** and one to sync **to** from
drop-downs, then tick the events you want. New events, changes and deletions
are kept in sync from then on.

For example, copy just the kids' activities from your busy Google calendar into
a calendar that a kids' dashboard or tablet shows.

**No Google Cloud project or sign-in is needed.** HA Gcalendar Sync works with
calendars that are already in Home Assistant.

- **Choose events in three ways.** Tick them in a list, add a tag word (like
  `#kids`) to the event in Google, or match words in the title. Or just copy
  everything.
- **One-way or two-way.** One-way (the default) keeps the **to** calendar an
  exact copy of what you chose. Two-way also copies changes made in the **to**
  calendar back.
- **More than one pair.** Add the integration once for each pair of calendars.

## Before you start: get your calendars into Home Assistant

### The calendar to sync from

The easiest way to bring in a Google calendar needs **no sign-in**:

1. In Google Calendar on a computer, open **Settings**, then click the calendar
   under **Settings for my calendars**.
2. Under **Integrate calendar**, copy the **Secret address in iCal format**.
   Keep it private: anyone with the link can see the calendar.
3. In Home Assistant, go to **Settings → Devices & services → Add integration**,
   choose **Remote Calendar**, and paste the link.

Any other calendar in Home Assistant works as well, such as one from HA's
**Google Calendar** integration, **CalDAV** or **Local Calendar**.

> A calendar added with **Remote Calendar** is read-only, and Home Assistant
> only re-reads the link from time to time. Changes in Google reach Home
> Assistant on Remote Calendar's own schedule, not instantly.

### The calendar to sync to

This must be a calendar Home Assistant can **add events to**. The simplest is
a **Local Calendar**: go to **Settings → Devices & services → Add integration →
Local Calendar** and name it, e.g. *Kids*.

A Google calendar added with HA's own **Google Calendar** integration also works
(it needs that integration's Google setup).

## Installation

1. In Home Assistant, open **HACS** → ⋮ → **Custom repositories**.
2. Add `https://github.com/4Sayken/ha-gcalendar-sync` with type **Integration**.
3. Search for **HA Gcalendar Sync**, download it and restart Home Assistant.

## Add a sync pair

1. Go to **Settings → Devices & services → Add integration** and choose
   **HA Gcalendar Sync**.
2. Choose **Sync from** and **Sync to**. Leave **Two-way sync** off unless you
   want changes in the **to** calendar copied back.
3. Choose **Which events**:
   - **All events**: copy everything, apart from titles containing words under
     **Never copy events whose title contains**.
   - **Only events I choose**: copy events that you tick, that contain the
     **tag word**, or whose title contains one of the **Also copy** words.
4. If you chose **Only events I choose**, tick the upcoming events to copy.
   Ticking a repeating event copies every occurrence of it, including future
   ones.

The first sync starts straight away.

### Changing things later

Open the integration and choose **Configure**:

- **Choose events**: tick or untick upcoming events. Unticking removes the copy.
- **Settings**: two-way sync, which events, tag word, keywords, how many days
  ahead to sync (default 60), and how often to check (default every 5 minutes).

## How it works

- **What gets copied:** title, start and end (including all-day events),
  description and location. Each occurrence of a repeating event is copied as
  its own event.
- **Tag words:** in one-way sync the tag is removed from the copy, so
  *Nan's birthday #kids* shows as *Nan's birthday*.
- **One-way:** the **to** calendar always matches what you chose. Edits or
  deletions made to a copy there are undone on the next sync. Events you add
  yourself to the **to** calendar are left alone.
- **Two-way:** new events and changes in either calendar are copied to the
  other. Deleting a copy deletes the original. If an event changes in both
  calendars between syncs, the **from** calendar's version wins. Both calendars
  must be ones Home Assistant can add events to.
- **Which dates:** events from today up to the number of days ahead you set
  are kept in sync. Once an event is over it's left as it is in both calendars.
- **Safety check:** if a calendar suddenly returns no events while several
  copies point to it (for example, because it failed to load), the sync does
  nothing that run instead of deleting everything.
- **Removing the integration** stops syncing. Copies already made stay where
  they are.

## Entities

Each pair gets a device with:

- **Last sync** (sensor): when the pair last synced. Its attributes show how
  many events are linked, the direction, and what the last sync created,
  updated and deleted.
- **Sync now** (button): syncs straight away.

## Upgrading from 0.1.0

Version 0.1.0 signed in to Google directly. From 0.2.0 it syncs calendars that
are already in Home Assistant. To upgrade:

1. Delete any pairs you set up with 0.1.0 (**Settings → Devices & services →
   HA Gcalendar Sync**).
2. In HACS, **remove** HA Gcalendar Sync and then download it again, rather
   than just updating it. Updating can leave 0.1.0's Google sign-in files
   behind, and Home Assistant then keeps asking for Google application
   credentials.
3. Restart Home Assistant and add your pairs again.

## Troubleshooting

- **The 'to' calendar I want isn't in the list:** Home Assistant can't add
  events to it. Calendars from **Remote Calendar** are read-only. Use a
  **Local Calendar** instead.
- **A change in Google takes a while to appear:** if the **from** calendar is a
  Remote Calendar, Home Assistant only re-reads the iCal link from time to time.
- **Debug logging**: add this to `configuration.yaml`:

  ```yaml
  logger:
    logs:
      custom_components.ha_gcalendar_sync: debug
  ```
