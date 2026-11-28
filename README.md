# HA Gcalendar Sync

[![HACS: Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![Validate](https://github.com/4Sayken/ha-gcalendar-sync/actions/workflows/validate.yml/badge.svg)](https://github.com/4Sayken/ha-gcalendar-sync/actions/workflows/validate.yml)
[![Tests](https://github.com/4Sayken/ha-gcalendar-sync/actions/workflows/tests.yml/badge.svg)](https://github.com/4Sayken/ha-gcalendar-sync/actions/workflows/tests.yml)

Keep two Google calendars in sync from Home Assistant. Pick a calendar to sync
**from** and one to sync **to**. After that, events created, edited or deleted
in either calendar are copied to the other, usually within seconds.

- **Two-way.** Changes made in either calendar are copied to the other. If the
  same event changes in both calendars at once, the **from** calendar's version
  wins.
- **Deletes are mirrored.** Deleting an event, or its copy, deletes it from both
  calendars.
- **Existing events are copied when you set it up.** Anything that hasn't
  finished yet is copied straight away. Past events are left alone.
- **Works across Google accounts.** The two calendars can be in the same
  account or in different accounts, e.g. your own calendar and a family account.
- **More than one pair.** Add the integration once for each pair of calendars,
  e.g. *Work ↔ Family* and *Kids ↔ Family*.
- **Filters.** You can copy only events whose title contains certain words,
  skip events whose title contains certain words, skip private events, and skip
  invitations you've declined.
- **Near-instant.** Google tells Home Assistant as soon as something changes,
  and there's a regular check as a backup (see
  [Push notifications](#push-notifications)).

## What gets copied

The copy gets the original's title, description, location, start and end
(including all-day events and time zones), repeat rule, changed or cancelled
occurrences of a repeating event, colour, reminders, busy/free and visibility.

These **aren't** copied:

- **Guests.** Copying them would send everyone a second invitation. The copy is
  just on your calendar. Changes you make through a copy aren't emailed to the
  original's guests either.
- **Video-call links and attachments.**
- **Special event types**: out of office, focus time, working location,
  birthdays, and events Gmail added. Google doesn't allow these to be created
  as ordinary events.

Each copy carries a hidden tag pointing to its original. That's how edits and
deletes find the right event, how changes are stopped from bouncing back and
forth forever, and how nothing gets duplicated if Home Assistant loses its saved
data.

## Installation

### 1. Create a Google OAuth client

Google requires every Home Assistant install to use its own OAuth client. It's
free and takes about five minutes.

1. Go to the [Google Cloud Console](https://console.cloud.google.com/) and
   create a project, e.g. *Home Assistant*.
2. [Enable the Google Calendar API](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com)
   for the project.
3. Open the [OAuth consent screen](https://console.cloud.google.com/apis/credentials/consent):
   - Choose **External** and fill in the app name and your email address.
   - Under **Audience**, set the publishing status to **In production**.
     ⚠️ If you leave it in **Testing**, Google logs Home Assistant out every
     7 days. Your app doesn't need Google's verification for personal use. When
     you sign in, Google shows *"Google hasn't verified this app"*: choose
     **Advanced** → **Go to … (unsafe)**.
4. Open [Credentials](https://console.cloud.google.com/apis/credentials) →
   **Create credentials** → **OAuth client ID**:
   - Application type: **Web application**
   - Authorised redirect URI: `https://my.home-assistant.io/redirect/oauth`
5. Copy the **Client ID** and **Client secret**.

### 2. Install the integration

1. In Home Assistant, open **HACS** → ⋮ → **Custom repositories**.
2. Add `https://github.com/4Sayken/ha-gcalendar-sync` with type **Integration**.
3. Search for **HA Gcalendar Sync**, download it and restart Home Assistant.

### 3. Add a sync pair

1. Go to **Settings → Devices & services → Add integration** and choose
   **HA Gcalendar Sync**.
2. If Home Assistant asks for application credentials, paste in the Client ID
   and Client secret from step 1.
3. Sign in to the Google account that has the calendar to sync **from**.
4. Choose whether the calendar to sync **to** is in the same Google account or
   a different one. If it's a different one, sign in to that account too.
5. Choose the **Sync from** and **Sync to** calendars from the drop-downs.
   Only calendars you can edit are listed.
6. Set the filters (you can change them later), then choose **Submit**.

The first sync starts straight away. To sync another pair of calendars, add
the integration again.

## Push notifications

Google can only notify Home Assistant when Home Assistant can be reached from
the internet over **HTTPS**:

- **Home Assistant Cloud (Nabu Casa):** works automatically.
- **Your own domain** (reverse proxy, DuckDNS, etc.): set the **Internet** URL
  under **Settings → System → Network**.

Without an HTTPS address, changes are picked up by polling every 5 minutes
instead. The **Last sync** sensor's `push_notifications` attribute shows which
one is being used.

## Options

Open the integration and choose **Configure** to change:

| Option | What it does |
| --- | --- |
| Only copy events whose title contains | Comma-separated words. When set, only events with one of them in the title are copied. |
| Don't copy events whose title contains | Comma-separated words. Events with any of them in the title aren't copied. |
| Skip private events | Events marked private aren't copied. |
| Skip events you've declined | Invitations you've said no to aren't copied (on by default). |
| Check Google every | The backup check interval. Leave blank for automatic: every 15 minutes with push notifications, every 5 without. |

Filters decide which **originals** get copied. A copy always syncs back to its
original, even if you rename it to something a filter would skip. When you
change the filters, every event is re-checked on the next sync. Copies of
originals that no longer pass the filters are removed, and newly matching
events are copied.

## Entities

Each pair gets a device with:

- **Last sync** (sensor): when the pair last synced. Its attributes show how
  many events are linked, whether push notifications are on, and what the last
  sync created, updated and deleted.
- **Sync now** (button): syncs straight away.

## Things to know

- **Deleting a copy deletes the original.** That's what two-way means. To
  remove an event from only one calendar, use a filter instead.
- **Invitations you didn't organise:** Google won't let you change these, so
  edits made to their copy can't be copied back. They're skipped and noted in
  the log.
- **Events already in both calendars:** if the two calendars already have the
  same events (e.g. you copied them by hand), setup copies each one across
  again, so you'll see doubles. Delete the duplicates first.
- **Removing the integration** stops syncing. Copies that were already made
  stay in both calendars.

## Troubleshooting

- **"Google hasn't verified this app"**: expected for your own OAuth client.
  Choose **Advanced** → **Go to … (unsafe)**.
- **Asked to sign in again every week**: your OAuth consent screen is still in
  **Testing**. Set it to **In production** (step 1.3), then sign in again.
- **Debug logging**: add this to `configuration.yaml`:

  ```yaml
  logger:
    logs:
      custom_components.ha_gcalendar_sync: debug
  ```
