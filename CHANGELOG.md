# Changelog

Notable development history of Plex Playlist Manager. Dates below reflect repository commits, not confirmed deployment dates.

This project uses the version string in `plex.wsgi` as the application version. This log describes changes represented in Git; it does not certify the version currently installed on a Synology NAS.

## Unreleased

- Reorganized the README around installation and everyday use; moved release history into this changelog.
- Added repository contributor/development guardrails in `AGENTS.md`.
- Added dedicated third-party and trademark notices, and expanded repository ignore rules.
- Established a standalone changelog.
- Updated contributor instructions for the requested delete-and-recreate sync design; application implementation is pending.

## 0.3.4 — 2026-12-21

- Added a limited move-only repair pass after initial destination sync verification, with additional logging. The observed user failure persisted at position 131; do not describe this as a confirmed resolution.
- The next requested synchronization design is delete-and-recreate, documented as a development requirement in `AGENTS.md` but **not yet implemented in the 0.3.4 application code**.

## 0.3.3 — 2026-12-21

- Changed destination sync to reconcile existing playlist occurrences in place rather than requiring replacement copies of every track.
- Added missing occurrences in bounded batches; verified additions; reordered by destination `playlistItemID`; removed surplus entries; verified final ordered `ratingKey` sequence and ownership.
- Added sanitized stage/HTTP-status sync diagnostics and private recovery records for failed or interrupted syncs.
- Documented upgrade and manual recovery procedures.
- **Caution:** Plex writes are not transactional; interrupted operations can leave partial changes. The repository's mocked tests do not replace live recipient-account validation.

## 0.3.2 — 2026-12-21

- Standardized paginated playlist reads for shuffle, undo, snapshots, copy/sync comparison and verification.
- Added strict count, offset and repeated playlist-entry checks to prevent silent partial reads.
- Improved shuffle and verification for playlists extending beyond the first page.

## 0.3.1 — 2026-12-19 (UTC commit date: 2026-12-20)

- Restored owner-confirmed direct playlist copying into destination users' own Plex accounts, distinct from native sharing and portal invitations.
- Compared and verified destination playlist track order, including duplicates.
- Added related regression tests and deployment notes.

## 0.3.0 — 2026-12-19 (UTC commit date: 2026-12-20)

- Added permanent balanced/random playlist reorder with preview and saved undo state.
- Added Plex sign-in, account-scoped access and manual invitation/pull workflows.
- Added Synology installer and CI test coverage.

## 0.2.1 — Earlier development

- Introduced more restrictive authenticated, recipient-specific portal access and invitation handling.
- For implementation details, refer to the corresponding sections in `README.md` and Git history; an exact release date has not been verified.

## Earlier history

Earlier iterations and experiments predate the 0.3.x community release. Refer to Git commits for their complete history instead of assuming every experiment was a released feature.
