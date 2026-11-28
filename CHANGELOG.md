# Changelog

All notable changes to HA Gcalendar Sync are listed here.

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
