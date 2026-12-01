# Changelog

All notable changes to HA Gcalendar Sync are listed here.

## [0.2.0] - 2026-12-01

### Changed

- **No Google sign-in any more.** HA Gcalendar Sync now syncs between calendars
  already in Home Assistant, chosen from drop-downs. To bring in a Google
  calendar without a Google Cloud project, add its secret iCal link with HA's
  built-in **Remote Calendar** integration, and sync into a **Local Calendar**.
- **One-way by default**, with an optional **Two-way sync** switch.
- Pairs set up with 0.1.0 need to be deleted and added again.
- Requires Home Assistant 2025.4 or later.

### Added

- **Choose events**: tick upcoming events in a checklist. Ticking a repeating
  event copies every occurrence.
- **Tag word** (e.g. `#kids`): events with it in the title or description are
  copied. One-way sync removes the tag from the copy.
- **All events** or **Only events I choose**, plus **Also copy** and **Never
  copy** title words.
- **Days ahead to sync** and **Check every** settings.
- A safety check that skips a sync instead of deleting copies when a calendar
  suddenly returns no events.

### Removed

- Google OAuth sign-in, Google push notifications, and the skip private and
  skip declined filters (Home Assistant calendars don't share those details).

## [0.1.0] - 2026-11-28

### Added

- First release: two-way sync between two Google calendars, which can be in
  different Google accounts.
- Choose the **from** and **to** calendars from drop-downs during setup. If the
  same event changes in both, the **from** calendar wins.
- Creates, edits and deletes are mirrored, including repeating events and their
  changed or cancelled occurrences.
- Events that haven't finished yet are copied when a pair is set up.
- Filters: title keywords to include or exclude, skip private events, skip
  declined invitations.
- Google push notifications when Home Assistant has a public HTTPS address
  (Nabu Casa or your own), with polling as a backup.
- **Last sync** sensor and **Sync now** button for each pair.
