# Changelog

## 0.4.0

- Replace in-place synchronization for direct copies and portal pulls with confirmed deletion and recreation. Shuffle and Undo Last Shuffle still use item moves.
- Bind confirmation to the current version, account, source, destination ID and ordered contents. Show both counts and permanent loss of destination customization.
- Restrict whole-playlist DELETE to the approved ID during the deletion stage. Check the recipient's flat playlist collection before deletion, after deletion and after creation. Reject ambiguous, shared, protected and source matches.
- Submit ordered batches of up to 100 entries. Verify the new ID, title, destination context, count and every ordered ratingKey. Report an absent or incomplete replacement without retrying.
- Stop writing sync recovery records. Existing records remain untouched.
- Replace obsolete in-place sync tests with mocked deletion, confirmation, pagination, duplicate and failure scenarios.

## 0.3.4

- Added a bounded move-only repair pass for in-place sync. Superseded by 0.4.0.
