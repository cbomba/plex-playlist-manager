# Plex Playlist Manager — community edition

Sign in with Plex, see your own audio playlists, share selected playlists with specific members of the same Plex server, and pull shared playlists into your own account. Python 3.9-compatible WSGI application using only the standard library, designed for Synology Web Station.

## 0.3.4 — Verify and repair destination order

If a confirmed sync moves entries but the resulting order differs, the app reads the full destination again. A matching second read needs no more writes. If both reads show the same incorrect order and every expected destination entry ID still maps to its expected track, the app plans one move-only pass from the observed order. It verifies the entire result again. It never repeats additions or deletions during repair. Logs show initial_mismatch and repair_moves (included in moved). A persistent mismatch retains the recovery record.

After a partial sync, upgrade using the file replacement steps below and generate a fresh preview. Confirm only after reviewing the current destination. If track occurrences already match, only order changes are needed. Previous failed operations keep their own recovery records. Avoid simultaneous edits from other Plex clients.

## 0.3.3 release notes and upgrade

Direct copies and recipient pulls now reuse matching destination entries. The old update required a second copy of every source entry to coexist with the originals. If Plex accepted a request but skipped existing tracks, verification stopped before deletion. The new update only adds missing occurrences in batches of up to 100, verifies additions, moves destination entries using their own playlistItemIDs and removes surplus IDs. A fresh read compares every ordered ratingKey and checks the destination listing. If Plex omits a required duplicate, the operation stops. A large reorder may exceed a proxy timeout. Check completion before taking any other action.

For an existing 0.3.2 installation, stop the Web Station app, back up plex.wsgi and the private state directory outside the web root, and replace only plex.wsgi. Retain the installed CONFIG_FILE and PUBLIC_URL settings and file permissions. Start the app, refresh the browser, sign in and preview without confirming. The private database gains a sync_recovery table automatically. To roll back, stop the app, restore the previous WSGI file with its permissions and restart. Keep the database and recovery records. Rolling back code cannot reverse Plex edits.

### Sync diagnostics and manual recovery

Look for the operation reference in the WSGI error log. The sync record includes stage, destination ID, request methods and sanitized paths, HTTP statuses received during the write and verification phase, source and destination counts, submitted additions, acknowledged deletes, observed removals, moves and first differing position (one-based). Missing counts mean the destination could not be read. No URL queries, headers or response bodies are logged. Keep logs private and rotate them.

Before updating an existing playlist, the app commits a private recovery record and removes it only after verified success. After an interruption, stop further changes. Back up community.sqlite3 securely. On a private read-only copy, run `SELECT id,created,machine,recipient,target,original,proposed FROM sync_recovery ORDER BY created DESC;`. Match the reference, server, account and playlist. Original is an ordered JSON array of [playlistItemID, ratingKey] pairs. Proposed contains the desired ratingKeys. Compare the recipient's current entries with the original, restore missing occurrences by ratingKey, reorder retained and restored entries and verify the full original sequence before removing extras. Deleted entry IDs cannot be restored. Recovery requires access to the media and manual intervention. Recovery records are never automatically restored. Retain unresolved records securely and purge resolved records according to your privacy policy.

## Complete playlist reads in 0.3.2

Shuffle, undo, snapshot publishing, destination comparisons and copy verification use one playlist reader. Pages request 200 entries via X-Plex-Container-Start and X-Plex-Container-Size. The next offset advances by the actual number returned. The reader checks size and offset where present and reconciles totalSize and leafCount with the expected count. If no count is available it reads until an empty page. Inconsistent counts, early empty pages and repeated playlistItemIDs stop processing. Repeated ratingKeys with distinct entry IDs are preserved.

The preview shows 25 entries per column and reports full counts. Keep the tab open through all move batches. Progress counts moves, which can be fewer than tracks. Final verification compares every ordered playlistItemID and its ratingKey. On interruption inspect the playlist before using Undo Last Shuffle. Refresh older portal snapshots manually to replace any incomplete saved data.

## Direct destination copies in 0.3.1

With writes enabled, sign in as the Plex server owner. In My playlists choose **Choose recipients** or **Manage recipients**, check people, then **Preview Plex copy / sync**. Review each destination and confirm individually. No recipient login to this portal is required. **Save portal invitation only** retains the optional snapshot and pull workflow. Previous invitations do not trigger any automatic copies.

Each direct preview and confirmation reads the current source from Plex, including any saved shuffle. The app resolves a fresh Music share token by server and user ID. For eligible Home accounts without one, it switches accounts and verifies the identity and server resource. It never falls back to the owner token. The recipient's regular audio list excludes entries marked shared, unowned or noneditable. A unique exact title is the matching rule. Confirming an update replaces that same-title playlist, even if independently created. Rename unrelated same-title playlists first. Duplicate matches and smart conflicts stop the operation.

Not Copied and Out of Sync require confirmation. Copied and Synchronized require a destination list match and complete ordered track verification. Verification Failed may mean partial changes. Check the destination and preview again before retrying. No native Plex sharing or scheduled synchronization occurs. Removing an invitation does not delete a copy.

Upgrade from 0.3.0 by backing up the WSGI file outside the web root, preserving its CONFIG_FILE and PUBLIC_URL settings, replacing only plex.wsgi and reloading Web Station. No database migration or new dependencies are required. Existing signed-in pages need a refresh.

## Permanent playlist order in 0.3.0

With enable_sync enabled, choose **Shuffle Playlist** under My playlists. Balanced Shuffle uses Plex track artist (originalTitle or grandparentTitle) and album metadata, randomizes tracks within albums and prefers different artists and albums. It relaxes spacing for uneven libraries and missing tags. Random Shuffle uses Python SystemRandom.shuffle without filtering outcomes. A shuffle can legitimately return the current order.

Generate or regenerate to compare the first 25 tracks. Preview only reads Plex. Apply and confirm to reorder the entire playlist, including tracks beyond the preview. Keep the page open. Published shares remain snapshots until refreshed. No music files or playlist objects are replaced.

The app uses the [Plex playlist move operation](https://python-plexapi.readthedocs.io/en/latest/_modules/plexapi/playlist.html#Playlist.moveItem) with playlistItemID and an optional after ID. It keeps a longest increasing subsequence fixed to minimize PUTs. A large shuffle can still need nearly one request per entry. Batches stop after 100 moves or about six seconds plus request latency. Every batch checks the stored order and entry-to-track mapping. A private SQLite table holds previews (valid 15 minutes), progress and one original order per account, server and playlist. A newer preview supersedes the previous preview for that playlist. The existing write lock and a two-minute reservation between batches exclude conflicting app syncs. Avoid external edits during writes.

**Undo Last Shuffle** previews the saved order. Confirm to restore it. Undo also recovers partial moves. After a disconnect wait two minutes for the reservation to expire. Undo will overwrite later manual order changes and refuses changed entry identities, including those replaced by sync. If Plex rejects move requests the app stops without recreating the playlist. Recovery also requires move support. Successful restoration consumes the backup. An interrupted operation can leave a partial order until restored.

### Upgrade from the community edition

Back up the deployed WSGI file outside the web root and the private SQLite state with workers paused. Retain the existing config path, canonical HTTPS URL and private directory. Replace only plex.wsgi and reload the Web Station worker. The new table is created automatically. No package install or new service is required. Test with a small disposable regular playlist, preview, confirm, check normal Plex playback order and undo before trying a large library. Roll back by restoring the previous WSGI file and reloading. Undo first if needed because code rollback does not reverse Plex moves.

## What changed in 0.2.1

The unauthenticated administrator interface has been replaced. Users sign in on Plex's own site; this application never collects passwords. Every playlist/API request revalidates the signed-in account, its access to the configured Plex server, and Music library access. Ordinary members can only write to their own accounts. The server owner also has the direct copy workflow above.

Sharing is **opt-in and recipient-specific**. Click **Choose recipients…**, search the member list, select recipients, and click **Save portal invitation only**. Only the owner and those recipients can browse or pull the share; checks apply to preview and sync as well as the catalogue. Existing shares from 0.2.0 become owner-only until recipients are chosen. Removing someone blocks future previews/pulls, including previously issued preview tickets; already imported Plex copies remain unchanged.

The authenticated server owner seeds the member directory from Plex Home and server-sharing data when opening the catalogue. Only names and account IDs are retained, never directory access tokens. Other authenticated members appear after their first sign-in too. If the owner has never opened this version, ordinary members initially see only already-known accounts. Managed profiles without independent Plex credentials are omitted. Previously discovered names may remain listed after their server invitation is revoked, but server-membership validation still prevents access.

Sharing is **opt-in**. The community catalogue shows only playlists their owners explicitly publish here. A share is a snapshot of the title and ordered track IDs; click **Refresh shared snapshot** to publish later edits. No publisher credentials are retained with a share, and no music files are copied or streamed by this application. Sharing means publishing to members of this server, not pushing into other people's accounts.

A user's first visit shows a sign-in page. After signing in:

1. **My playlists** shows their own audio playlists. Smart playlists are visible but cannot be shared.
2. **Choose recipients…** opens a recipient picker; **Save portal invitation only** publishes or refreshes the snapshot for the selected people. **Remove invitation** removes it from the catalogue; already imported copies remain.
3. **Portal invitations** shows snapshots addressed to you plus your own shares and recipient lists.
4. **Preview pull** compares a snapshot with a playlist of the same title in the signed-in user's account.
5. **Sync to my account** creates a playlist or replaces their existing matching playlist's tracks and order. It never writes to the publisher's account.

## Requirements

- Python 3.9+ with `sqlite3`, `fcntl`, and the remaining standard library; Linux/macOS (not native Windows).
- A configured Web Station Python WSGI service or compatible Unix WSGI host. No Flask/PlexAPI dependency.
- A stable **HTTPS** application URL, including its alias path and trailing slash.
- Connectivity to the configured Plex server and `https://plex.tv`.
- A private, persistent state directory outside all web roots, writable only by the WSGI worker account.
- Each person needs a full Plex account with Music access to this server. Managed Home profiles without independent Plex credentials are not supported in this version; it does not silently use the Home owner's identity.

## Configuration

The application reads `/etc/plex-playlist-manager/config.json` by default. Set `PLEX_PLAYLIST_CONFIG` in the WSGI process environment or change the default `CONFIG_FILE` path in `plex.wsgi` to use another path. Do not rely on an Apache request-level environment variable: this setting uses the Python process environment.

Start from `config.example.json`:

| Setting | Purpose |
| --- | --- |
| `plex_url` | Fixed server base URL, typically `http://127.0.0.1:32400` when hosted on the NAS. No path suffix or embedded credentials. |
| `server_name` | Friendly name reserved for display/configuration. |
| `machine_identifier` | Exact `machineIdentifier` from the server's `GET /identity` response. Login checks it against the user's Plex resources and the local server. |
| `public_url` | Full HTTPS URL, e.g. `https://nas.example.com/plex-playlists/`. Must end in `/`. Used for login return, cookie scope, and same-origin request checks. |
| `state_dir` | Absolute path to a dedicated persistent private directory; permissions **0700**, owned by the actual WSGI worker account. |
| `enable_sync` | Boolean. Defaults to `false`; sharing and preview work, but pulling cannot write until this is `true`. |

The old `token_file` and `preferences_file` settings are no longer used. There is no app-wide owner token. Settings load when the WSGI process imports the application; reload/restart it after edits.

## Install or upgrade on Synology

Back up the current app. Use a separate staging directory for the downloaded source; do not replace the running file until the configuration and private database are ready.

The included `install_synology.py` automates installation when run with sudo **on the NAS**. It queries the local Plex identity, writes private configuration, verifies startup as the selected service account, saves the old app outside the web root, and installs the new file. It also moves other `.wsgi` files in the application directory into the private backup directory so that old test/admin apps cannot provide an unprotected alternate endpoint. Use it only with a dedicated Plex Playlist Manager directory.

Example (adjust paths, URL, and service account):

```sh
sudo /usr/local/bin/python3.9 /volume1/Files/Scripts/plex-playlist-community-install/install_synology.py \
  --app-dir /volume1/Files/Scripts/plex-playlist-web \
  --private-dir /volume1/Files/Scripts/plex-playlist-private \
  --public-url https://nas.example.com/plex-playlists/ \
  --service-user http \
  --enable-sync
```

The installer must be next to the new `plex.wsgi`. `http` is an example: use the account that actually runs this Web Station WSGI application. A directory owned by a different account will prevent session storage. The installer startup check verifies the supplied account can use the configuration/database; verify the real Web Station worker uses the same account. Do not solve permission issues with `chmod 777`.

Reload the existing Web Station WSGI application and visit its HTTPS alias. Ensure no older `PLEX_PLAYLIST_CONFIG` process environment setting overrides the installed configuration. Signed-out visits must show **Sign in with Plex**, with no playlists or user directory. Test with two separate real Plex accounts: publish a disposable playlist from one, preview and pull it from the other, and verify the result in Plex. The installer does not perform real playlist writes or complete a Plex login.

Manual installation is also possible: configure the file path, create the private state directory with correct ownership/mode, install `plex.wsgi`, and reload the WSGI worker. The callable is `application`. Disable all older app/admin aliases. Web Station must execute WSGI, not serve Python or database files as downloads.

## Security and data handling

- Sign-in follows Plex's documented [PIN/Auth App flow](https://forums.plex.tv/t/authenticating-with-plex/609370). Passwords and MFA stay on Plex's site.
- Login state is bound to a short-lived browser session and consumed once. Successful authentication rotates the session ID.
- Cookies are opaque, Secure, HttpOnly, SameSite=Lax, scoped to the configured alias, and expire after eight hours. Sign out deletes the server-side session.
- Plex account tokens are stored server-side in the private SQLite database until logout/expiry. They are plaintext at rest inside a permissions-restricted directory, not encrypted by the application. Protect NAS backups and disk access accordingly. Publisher tokens are not attached to shared snapshots.
- All state-changing requests require the current session's CSRF token and exact configured Origin. Signed pull previews are bound to the user/session, source revision, server, and destination contents, and expire after ten minutes.
- The browser never receives Plex account/server access tokens. Errors avoid raw upstream response bodies or credential-bearing URLs. Redirects on server-side HTTP requests are blocked.
- Plex account and server membership are checked before catalogue, publish, preview, and sync operations. A Plex outage prevents these actions; there is no offline administrator bypass.
- Sharing makes a snapshot's title, author display name, count and ordered local track references available to the explicitly selected recipients who are signed-in Music users of this server. Unpublished playlists remain private. Published snapshots persist after logout and are not automatically withdrawn when a publisher leaves the server; administrators can remove them from the private database. Automatic publisher-membership cleanup is not implemented.
- Session records expire and are pruned as requests arrive. Sign-in/session creation is rate-limited by the directly connected IP. Behind a reverse proxy this may be the proxy's address; untrusted forwarded headers are not used.

Keep this early release on a trusted network or VPN until real-account testing is complete. Use a valid HTTPS certificate; Secure cookies will not work over plain HTTP. Do not expose the SQLite file, private config, old app backups, or state directory through Web Station, SMB guest access, or GitHub. Never enable Plex network-based authentication bypass for untrusted clients.

## Sync behavior and limits

Only regular audio playlists from the same server are supported. Recipients must have access to every referenced track. Exact title matches determine the destination; an UPDATE explicitly replaces that matching playlist's contents. Multiple matches and smart destinations are rejected. Artwork, descriptions, filters, and playlist sharing rules are not copied.

Smart and empty playlists cannot be published. Changes in the source Plex playlist are not live until its owner refreshes the snapshot. This is manual pull syncing, not a subscription or scheduled mirror.

Updates preserve the destination playlist object and reuse matching occurrences. The final ordered list, including duplicates, is verified. Plex does not offer a transaction: a write failure can leave partial changes and reports **CHECK REQUIRED**. Inspect your destination playlist and run a fresh preview before retrying. Failed HTTP writes are never retried automatically. There is no automatic rollback. A host file lock serializes app writes and publication changes; it cannot lock out edits made in another Plex client.

## Tests and release status

```sh
python3 -m unittest discover -s tests -v
```

73 automated tests cover signed-out access, session expiry/rotation, PIN state, CSRF, exact origin, server/library membership, account isolation, ownership, publication, signed previews, replay/staleness, create/update, duplicate ordering, pagination and partial failures. Tests simulate Plex and do not require credentials or modify real playlists. Python 3.9 syntax and browser JavaScript syntax have been checked locally. Live Plex sign-in and two-account sync validation remain required after installation; do not interpret simulated tests as proof of all Plex version behavior.

The CI workflow runs tests on Linux with multiple Python versions. Report reproducible bugs using synthetic playlist/user names and sanitized details. Do not upload credentials, database files, private configuration, or screenshots containing account details.

## Rollback

The installer prints a private backup location for the previous `plex.wsgi`. Restoring a pre-community version reintroduces the old unauthenticated administrator interface, so keep it restricted to administrators. App rollback does not undo Plex playlist changes. The private SQLite database contains published snapshots and sessions; back it up securely before changing releases or removing it.

## License and attribution

[MIT](LICENSE), copyright 2026 cbomba. This independent project is not affiliated with or endorsed by Plex or Synology. Product names belong to their respective owners. No Plex logo, third-party assets or external runtime packages are bundled. The app uses Python's standard library, embedded JavaScript and CSS, and the [Plex HTTP API](https://developer.plex.tv/pms/). The GitHub Actions checkout and setup-python actions are CI tools only.

The [Python-PlexAPI playlist implementation](https://python-plexapi.readthedocs.io/en/latest/_modules/plexapi/playlist.html) was consulted for protocol behavior. Python-PlexAPI is copyright Michael Shepanski, [BSD-3-Clause](https://github.com/pushingkarmaorg/python-plexapi/blob/master/LICENSE.txt). This project implements its own HTTP client and does not distribute that library.
