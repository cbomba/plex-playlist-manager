# Plex Playlist Manager — community edition

Sign in with Plex, see your own audio playlists, share selected playlists with specific members of the same Plex server, and pull shared playlists into your own account. Python 3.9-compatible WSGI application using only the standard library, designed for Synology Web Station.

## Repository documentation

- [README](README.md): installation, security, features, sync behavior and recovery.
- [CHANGELOG](CHANGELOG.md): versioned changes and release history.
- [AGENTS](AGENTS.md): development guardrails for contributors and Codex.
- [LICENSE](LICENSE): MIT license for project-authored code.
- [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES.md): third-party references, license considerations and trademark disclaimer.
- [Configuration example](config.example.json): placeholder-only configuration. Keep your actual configuration private.

## What it does

Plex Playlist Manager lets Plex users manage regular audio playlists on the same Plex Media Server:

- Sign in with a Plex account; passwords stay with Plex.
- Browse your own music playlists and see their track counts.
- Select specific recipients for a **portal invitation**, allowing them to preview and manually pull a saved playlist snapshot.
- As the Plex server owner, **copy/sync directly** to a recipient's account. This creates or **deletes and recreates**, when out of sync, a separate, recipient-owned playlist—not a Plex-native shared playlist.
- Permanently reorder your own regular playlists with **Balanced Shuffle** (spreads artists/albums apart) or **Random Shuffle**; preview before applying and use **Undo Last Shuffle** if available.
- Compare complete playlist track membership **and order**, including repeated tracks, before syncing.

Smart playlists are displayed but cannot be copied or shuffled. Syncing is manual, not continuous. The application does not copy audio files.

## How to use

### Sign in

Open the configured HTTPS portal and choose **Sign in with Plex**. The application must be configured with the correct local Plex server, public URL and private state directory. Each participant needs a full Plex account with Music access to that server; Plex Home managed profiles without their own credentials are not currently supported.

### Copy a playlist into another user's Plex account (server owner)

1. Under **My playlists**, find a regular audio playlist and choose **Choose recipients** or **Manage recipients**.
2. Select the intended recipient(s).
3. Click **Preview Plex copy / sync**. Review each recipient separately: **Not Copied**, **Out of Sync**, or **Synchronized**.
4. For an out-of-sync playlist, explicitly confirm that the existing destination playlist will be **permanently deleted and recreated**. Its previous ID, artwork, customization and any recipient additions will be lost. For a missing playlist, confirm creation.
5. Switch to the recipient's Plex account and check their normal Music playlists.

**Important:** **Save portal invitation only** does *not* copy the playlist into the recipient's Plex account. It makes a portal snapshot available for manual pulling. A native Plex share is also not the same as a destination-owned copy.

A direct copy requires the server owner to be signed in and `enable_sync` to be `true`. Matching an existing destination playlist uses a unique exact title; inspect conflicts before confirming. The source playlist is never deliberately changed by a destination sync. Deletion and recreation are not transactional: a failed rebuild may leave no destination playlist. Only confirm after reviewing the destination identity and title.

### Invite someone to pull a playlist themselves

1. Open **My playlists** and choose a regular playlist.
2. Choose recipients and click **Save portal invitation only**.
3. Recipients sign in, open **Portal invitations**, then use **Preview pull** and **Sync to my account**.
4. Refresh the published snapshot after editing the source playlist; invitations are not live subscriptions.

Recipients can pull only snapshots explicitly shared with them. Removing an invitation stops new portal pulls, but does not remove a playlist already copied to someone's Plex account.

### Shuffle an existing playlist (0.4.2)

1. In **My playlists**, choose **Shuffle Playlist** on a regular audio playlist.
2. Choose **Balanced Shuffle** for artist/album variety, or **Random Shuffle** for a fully randomized order.
3. Review the first and last 25 entries. The full playlist is processed.
4. Confirm the change, keep the page open, and allow the reorder operation to finish and verify.
5. Use **Undo Last Shuffle** to preview and restore the previous order when the saved original entries are still eligible.

**Resume Interrupted Shuffle** appears for a saved unfinished shuffle or undo. If the last request disconnected, wait two minutes for its reservation to expire. Reload the page, choose Resume, and review the remaining moves and checkpoint status. A different order can mean a partially applied batch or manual edits. Confirm only if you want the saved target to replace the current order. Entry changes block resume. This uses the original undo point and accepts unfinished 0.4.1 jobs. No playlist writes occur until you confirm.

In the WSGI error log, look for JSON lines prefixed with `shuffle`. An `awaiting_continue` record means the batch verified and the browser must send another request. An `authorize` event shows the request reached the app. Match the operation reference and batch number across read, move and outcome entries. A start without an outcome can indicate worker termination or missing logs. Acknowledged moves count successful responses. Only verification establishes the stored order. A checkpoint mismatch stops the operation without automatic retries.

For shuffles applied in 0.4.1 or later, the app checks all entries again after one second before reporting success. **Check last shuffle** compares the saved target with the current Plex order without writing. If it differs, review the first mismatch and both ends of the playlist. **Reapply saved shuffle** requires confirmation and overwrites later manual order changes. The original undo order is retained. A change in membership or entry IDs blocks repair. Older completed shuffles have no saved target. Generate a new preview in that case.

This changes the **stored playlist order** used by normal playback; it is not a playback shuffle toggle. If you have destination copies, run a fresh sync to propagate the changed order.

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

## Install on Synology

For a new installation, prepare the Web Station Python WSGI service and a dedicated application directory. When upgrading an existing deployment, first back up its deployed `plex.wsgi`, private configuration and private SQLite state **outside the web root**. Use a separate staging directory for downloaded source; do not replace the running file until the configuration and private database are ready.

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

For out-of-sync destinations, sync **permanently deletes the matching destination-owned playlist**, verifies removal, and creates a replacement in original source order. The destination gets a new playlist ID; recipient changes and destination-specific customization are not preserved. The final ordered list, including duplicates, is verified. Plex does not offer a transaction: a write failure can leave the destination absent or incomplete and reports **CHECK REQUIRED**. Inspect the recipient's Plex account and run a fresh preview before deciding whether to retry. No automatic write retries, rollback, backup, or temporary replacement occur. A host file lock serializes app writes and publication changes; it cannot lock out edits made in another Plex client.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Automated tests cover signed-out access, session expiry/rotation, PIN state, CSRF, exact origin, server/library membership, account isolation, ownership, publication, signed previews, replay/staleness, create/update, duplicate ordering, pagination and partial failures. Tests simulate Plex and do not require credentials or modify real playlists. Python 3.9 syntax and browser JavaScript syntax have been checked locally. Live Plex sign-in and two-account sync validation remain required after installation; do not interpret simulated tests as proof of all Plex version behavior.

The CI workflow runs tests on Linux with multiple Python versions. Report reproducible bugs using synthetic playlist/user names and sanitized details. Do not upload credentials, database files, private configuration, or screenshots containing account details.

## Troubleshooting a failed copy or sync

If a write reports **Verification Failed** or **CHECK REQUIRED**, do **not** immediately retry. Plex write operations are not transactional, and the destination playlist may have changed partially. Inspect its current count and order and generate a new read-only preview before deciding what to do.

For recent syncs, the app emits a reference ID with sanitized diagnostics in the Python WSGI/uWSGI error log. On Synology, one possible log is `/volume1/@appdata/Python3.9/log/python3.9-uwsgi.log`; confirm the active logging path on your system. Log entries may include operation stage, request methods, sanitized API paths, HTTP statuses, track counts, moves, removals, and the first mismatching track position. Do not share full raw Plex server logs, tokens or query strings.

Version 0.4.2 does **not** create sync recovery records or preserve the deleted destination playlist. Existing recovery records from earlier releases remain in the private database and are not removed automatically. The [changelog](CHANGELOG.md) contains historical details. Back up the private state before app upgrades.

If a large reorder exceeds a reverse proxy or WSGI timeout, inspect the actual playlist in Plex before repeating or undoing the operation. Never assume a timeout means the server made no changes.

## Rollback

The installer prints a private backup location for the previous `plex.wsgi`. For manual upgrades, back up the existing file and the private state before replacement. Preserve your deployed `CONFIG_FILE` and `PUBLIC_URL` settings and permissions. Restoring a pre-community version reintroduces the old unauthenticated administrator interface, so keep it restricted to administrators. App rollback does not undo Plex playlist changes. The private SQLite database contains published snapshots and sessions; back it up securely before changing releases or removing it.

## License and attribution

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for third-party references and licensing review notes. See [AGENTS.md](AGENTS.md) for ongoing repository and security guardrails.

[MIT](LICENSE), copyright 2026 cbomba. This independent project is not affiliated with or endorsed by Plex or Synology. Product names belong to their respective owners. No Plex logo, third-party assets or external runtime packages are bundled. The app uses Python's standard library, embedded JavaScript and CSS, and the [Plex HTTP API](https://developer.plex.tv/pms/). The GitHub Actions checkout and setup-python actions are CI tools only.

The [Python-PlexAPI playlist implementation](https://python-plexapi.readthedocs.io/en/latest/_modules/plexapi/playlist.html) was consulted for protocol behavior. Python-PlexAPI is copyright Michael Shepanski, [BSD-3-Clause](https://github.com/pushingkarmaorg/python-plexapi/blob/master/LICENSE.txt). This project implements its own HTTP client and does not distribute that library.
