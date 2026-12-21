# Contributor and Codex instructions

These instructions apply to the entire repository.

## Purpose and scope

Plex Playlist Manager is an independent, Python 3.9-compatible, standard-library-only WSGI application for Synology Web Station and other compatible Unix WSGI hosts. Its two workflows are (1) authenticated, recipient-scoped portal invitations and manual pulls and (2) owner-confirmed direct copies into separate, destination-owned Plex audio playlists. It also supports permanent random/balanced playlist reordering with preview and undo.

**Do not confuse a portal invitation or Plex-native sharing with a destination-owned playlist copy.** A successful copy or sync must be verified by reading the target playlist with the recipient's own authorization and confirming complete track order.

## Before changing code

1. Read `README.md`, `CHANGELOG.md`, `LICENSE`, and `THIRD_PARTY_NOTICES.md`; inspect current `plex.wsgi`, tests, and relevant Git history.
2. Inspect the current branch, working tree, and remote before modifying files. Do not overwrite uncommitted or newer NAS changes.
3. Reproduce the bug with mocked/test data first, where feasible. Identify the actual failure mode before changing unrelated code.
4. Keep compatibility with Python 3.9 and the existing single-file WSGI deployment. Do not add Flask, PlexAPI, or other runtime dependencies without an explicit decision and updated docs.
5. Avoid repository-wide rewrites. Make the smallest supportable change and add regression coverage.

## Plex data integrity

- Read **all** playlist pages; respect Plex pagination, actual page size, and reported totals. Never truncate silently.
- Preserve intentional duplicate occurrences, distinguished by `playlistItemID`. Compare ordered `ratingKey` values between different users; playlist entry IDs are account/playlist-specific.
- Treat smart playlists as read-only in copy/reorder workflows.
- Write only with the correct authenticated recipient token. Do not substitute the owner's token.
- Preview must make no playlist writes. Apply operations require explicit confirmation, server-side authorization, CSRF protection, and checks against stale preview state.
- Preserve the destination playlist object and unrelated playlists. Reject ambiguous same-title matches; do not treat a native share as a destination-owned copy.
- Verify complete destination membership, count, order, and ownership before reporting a successful write.
- A playlist write may partially succeed. Save recovery information before mutations, log safe diagnostics, and never claim atomicity or auto-rollback.
- Test large (>200), mixed-artist, reordered, and duplicate-containing playlists. Ensure copying after a shuffle retains the stored sequence.
- **Never run tests against live Plex data or perform a live playlist write without the user's explicit authorization.** Tests should mock Plex API responses.

## Security

- The `config.json`, Plex tokens, account tokens, private SQLite state, snapshots, recovery records, and logs must remain outside the served directory and out of Git.
- Do not print or commit tokens, credentials, session cookies, authenticated URLs, complete Plex logs, or private user/account identifiers.
- Sanitize logs to method, path without query, response status, stage and safe counts. Avoid raw upstream response bodies.
- Keep authentication, user/server membership validation, rate limits, Secure/HttpOnly cookies, CSRF checks, and strict Origin validation intact.
- Keep old or backup `.wsgi` files outside the web root, especially earlier unauthenticated versions.
- Do not expose the portal publicly or loosen access controls as a debugging shortcut.

## Validation and release

Run `python3 -m unittest discover -s tests -v` and confirm Python 3.9 syntax compatibility. CI must remain green. Update documentation and tests for changed behavior. The `VERSION` constant, `README.md`, and `CHANGELOG.md` should agree about the released version; document unreleased changes under an Unreleased heading.

For code releases, provide: changed files, test results, deployment/rollback procedure, any live verification still needed, and commit SHA. Prefer a reviewable branch/PR to direct commits on main for substantive changes. Do not force push, rewrite history, auto-merge, or deploy to the NAS without explicit authorization.

## Licensing

The project is currently MIT-licensed. Preserve the existing `LICENSE`; do not change or relicense it without the owner's approval. Record any copied third-party code, artwork, or externally bundled assets with appropriate attribution and applicable licensing in `THIRD_PARTY_NOTICES.md`. Consulting PlexAPI for API behavior is not the same as bundling PlexAPI. Do not use Plex branding in a way that implies official affiliation.
