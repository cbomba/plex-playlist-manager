# Changelog

## Unreleased

- Published documentation, standalone installation/usage README, contributor guardrails, licensing notices, and enhanced repository hygiene.
- Deferred preservation of independently added recipient tracks to a future explicitly requested feature.

## 0.4.2

- Preview and explicitly resume interrupted shuffles and undo jobs from the current order. Preserve the original undo point and check entry identity and stale previews.
- Record sanitized per-batch stages, counts, status, elapsed time and first mismatch. Distinguish pending continuation from completion and expired requests.

## 0.4.1

- Show both ends of shuffle previews and repeat full order verification one second after the final move batch.
- Retain the proposed order alongside the original so users can check for later differences and explicitly reapply the same shuffle. No automatic retries or sync changes.

## 0.4.0

- Replace in-place synchronization for direct copies and portal pulls with confirmed deletion and recreation. Shuffle and Undo Last Shuffle still use item moves.
- Bind confirmation to the current version, account, source, destination ID and ordered contents. Show both counts and permanent loss of destination customization.
- Restrict whole-playlist DELETE to the approved ID during the deletion stage. Check the recipient's flat playlist collection before deletion, after deletion and after creation. Reject ambiguous, shared, protected and source matches.
- Submit ordered batches of up to 100 entries. Verify the new ID, title, destination context, count and every ordered ratingKey. Report an absent or incomplete replacement without retrying.
- Stop writing sync recovery records. Existing records remain untouched.
- Replace obsolete in-place sync tests with mocked deletion, confirmation, pagination, duplicate and failure scenarios.

## 0.3.4

- Added a bounded move-only repair pass for in-place sync. Superseded by 0.4.0.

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
