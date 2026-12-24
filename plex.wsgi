"""Plex Playlist Manager: authenticated, opt-in sharing. Python 3.9 stdlib."""
import bisect, heapq
import base64
import contextlib
import contextvars
import logging

sync_trace = contextvars.ContextVar('sync_trace', default=None)
shuffle_log = logging.getLogger('playlist.shuffle')
shuffle_trace = contextvars.ContextVar('shuffle_trace', default=None)
sync_log = logging.getLogger('playlist.sync')


def trace_response(method, path, status):
    batch = shuffle_trace.get()
    if batch is not None:
        batch['http'] = status
    trace = sync_trace.get()
    if trace is not None:
        if not re.fullmatch(r'/playlists(?:/[0-9]+(?:/items)?)?', path):
            path = 'other'
        trace['responses'].append((method, path, status))

import fcntl
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http.cookies import SimpleCookie

CONFIG_FILE = os.environ.get("PLEX_PLAYLIST_CONFIG", "/etc/plex-playlist-manager/config.json")
try:
    with open(CONFIG_FILE, encoding="utf-8") as f:
        SETTINGS = json.load(f)
except FileNotFoundError:
    SETTINGS = {}
PLEX_URL = SETTINGS.get("plex_url", "http://127.0.0.1:32400").rstrip("/")
SERVER_NAME = SETTINGS.get("server_name", "Plex Media Server")
MACHINE = SETTINGS.get("machine_identifier", "")
PUBLIC_URL = SETTINGS.get("public_url", "")
STATE_DIR = SETTINGS.get("state_dir", "/var/lib/plex-playlist-manager")
ENABLE_SYNC = SETTINGS.get("enable_sync", False) is True
PRODUCT = "Plex Playlist Manager"
VERSION = "0.4.2"
CLIENT_ID = ""
SESSION_SECONDS = 8 * 3600
COOKIE = "plex_pm_session"

class PlexError(Exception):
    pass

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def request(url, token=None, accept=None, method="GET", write=False):
    parsed = urllib.parse.urlsplit(url)
    local = urllib.parse.urlsplit(PLEX_URL)
    home_switch = (parsed.scheme == "https" and parsed.netloc == "plex.tv"
                   and (parsed.path == "/api/v2/pins" or re.fullmatch(r"/api/home/users/[0-9]+/switch", parsed.path)))
    local_write = ((parsed.scheme, parsed.netloc) == (local.scheme, local.netloc) and write and (
        (method == "POST" and parsed.path == "/playlists") or
        (method == "PUT" and re.fullmatch(r"/playlists/[0-9]+/items/[0-9]+/move", parsed.path)
         and re.fullmatch(r"(after=[0-9]+)?", parsed.query)) or
        (method == "PUT" and re.fullmatch(r"/playlists/[0-9]+/items", parsed.path)) or
        (method == "DELETE" and token and not parsed.query and not parsed.fragment
         and re.fullmatch(r"/playlists/[1-9][0-9]*", parsed.path)
         and sync_trace.get() and sync_trace.get()['stage'] == 'delete'
         and parsed.path == '/playlists/' + sync_trace.get()['target'])))
    if method != "GET" and not (method == "POST" and home_switch) and not local_write:
        raise PlexError("This Plex write is not permitted.")
    if (parsed.scheme, parsed.netloc) not in {
        (local.scheme, local.netloc), ("https", "plex.tv")
    }:
        raise PlexError("Unexpected Plex endpoint.")
    headers = {
        "X-Plex-Product": PRODUCT,
        "X-Plex-Version": VERSION,
        "X-Plex-Client-Identifier": CLIENT_ID,
        "X-Plex-Platform": "Synology",
    }

    if token:
        headers["X-Plex-Token"] = token

    if accept:
        headers["Accept"] = accept

    req = urllib.request.Request(url, headers=headers, method=method,
                                 data=b"" if method == "POST" else None)
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=15) as response:
            trace_response(method, parsed.path, response.status)
            return response.read()
    except urllib.error.HTTPError as exc:
        trace_response(method, parsed.path, exc.code)
        raise PlexError("Plex returned HTTP %s." % exc.code) from None
    except Exception:
        raise PlexError("Could not reach Plex. Check connectivity and account access.") from None

def get_server_identity(token):
    data = request(
        PLEX_URL + "/identity",
        token=token,
        accept="application/xml",
    )

    root = ET.fromstring(data)

    return {
        "name": SERVER_NAME,
        "version": root.attrib.get("version", "Unknown"),
        "machineIdentifier": root.attrib.get(
            "machineIdentifier", ""
        ),
    }

def get_playlists(token):
    items = collection("/playlists?playlistType=audio", token)

    playlists = []

    for item in items:
        # We only want regular audio playlists.
        if (item.tag != "Playlist" or item.get("playlistType") != "audio"
                or item.get("shared", "").lower() in ("1", "true")
                or item.get("owned", "").lower() in ("0", "false")
                or item.get("allowEdit", "").lower() in ("0", "false")):
            continue

        is_smart = item.attrib.get("smart") == "1"

        playlists.append(
            {
                "ratingKey": item.attrib.get("ratingKey", ""),
                "title": item.attrib.get("title", "Untitled"),
                "tracks": int(item.get("leafCount")) if item.get("leafCount") is not None else None,
                "duration": int(item.attrib.get("duration", "0")),
                "smart": is_smart,
            }
        )

    playlists.sort(
        key=lambda x: x["title"].lower()
    )

    return playlists

def collection(path, token, expected=None):
    """Advance by actual page length. A server can cap pages below 200."""
    items = []
    playlist = path.startswith('/playlists/') and path.endswith('/items')
    total = expected
    seen = set()
    while True:
        start = len(items)
        sep = "&" if "?" in path else "?"
        url = PLEX_URL + path + sep + urllib.parse.urlencode({
            "X-Plex-Container-Start": start, "X-Plex-Container-Size": 200})
        root = ET.fromstring(request(url, token, "application/xml"))
        batch = list(root)
        if (root.tag != "MediaContainer" or int(root.get("offset", start)) != start
                or int(root.get("size", len(batch))) != len(batch)):
            raise PlexError("Plex returned an inconsistent page offset or size.")
        for attr in (("totalSize", "leafCount") if playlist else ("totalSize",)):
            if root.get(attr) is not None:
                count = int(root.get(attr))
                if total is not None and total != count:
                    raise PlexError("Plex count mismatch. Expected %d, received %d." % (total, count))
                total = count
        if path == '/playlists?type=15':
            for item in batch:
                key = item.get('ratingKey')
                if not key or key in seen:
                    raise PlexError('Incomplete or repeated destination playlist page.')
                seen.add(key)
        if playlist:
            for item in batch:
                entry = item.get('playlistItemID', '')
                if (item.tag != 'Track' or not item.get('ratingKey', '').isdigit()
                        or not entry.isdigit() or entry in seen):
                    raise PlexError('Invalid or repeated playlist entry. Reload and try again.')
                seen.add(entry)
        items.extend(batch)
        if total is None:
            if not batch or (not playlist and path != '/playlists?type=15'):
                return items
            # No totals anywhere. Probe even after a short page.
            continue
        if len(items) == total:
            return items
        if not batch or len(items) > total:
            raise PlexError("Incomplete Plex collection. Expected %d, retrieved %d." % (total, len(items)))


def playlist_keys(key, token, expected=None):
    return keys_of(read_target_items(key, token, expected))


def fingerprint(title, keys, target_id, other):
    payload = json.dumps([title, keys, target_id, other], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

def read_target_items(key, token, expected=None):
    if not str(key).isdigit():
        raise PlexError("Invalid playlist ID.")
    return collection("/playlists/%s/items" % key, token, expected)


def keys_of(items):
    return [i.get("ratingKey") for i in items]

def create_copy(keys, token, share, uid, previous, trace):
    """Bound request URLs; never retry an uncertain write automatically."""
    target_id = None
    for offset in range(0, len(keys), 100):
        batch = keys[offset:offset + 100]
        uri = "server://%s/com.plexapp.plugins.library/library/metadata/%s" % (MACHINE, ",".join(batch))
        params = {"uri": uri}
        creating = target_id is None
        if creating:
            params.update(type="audio", title=share["title"], smart=0)
        path = "/playlists" if creating else "/playlists/%s/items" % target_id
        trace['submitted'] += len(batch)
        data = request(PLEX_URL + path + "?" + urllib.parse.urlencode(params), token,
                       "application/xml", method="POST" if creating else "PUT", write=True)
        if creating:
            root = ET.fromstring(data)
            created = root.find("Playlist")
            if created is None or not re.fullmatch('[1-9][0-9]*', created.get('ratingKey', '')):
                raise PlexError("Creation response could not be verified. Preview again before retrying.")
            target_id = created.get("ratingKey")
            trace['created'] = target_id
            if target_id in (share['source'], previous):
                raise AppError('Plex returned a protected or reused playlist ID.')
            if len(keys) > len(batch):
                verify_listing(share, token, uid, target_id)
                trace['stage'] = 'append'
    return target_id

def safe_error(exc):
    return str(exc) if isinstance(exc, PlexError) else "Unable to read Plex data. Check access and retry."

class AppError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def config_check():
    public = urllib.parse.urlsplit(PUBLIC_URL)
    local = urllib.parse.urlsplit(PLEX_URL)
    if (public.scheme != 'https' or not public.netloc or public.username or
            public.query or public.fragment or not public.path.endswith('/') or
            not MACHINE or not os.path.isabs(STATE_DIR)):
        raise AppError('Configure an HTTPS public_url ending in /, machine_identifier, and private state_dir.', 503)
    if local.scheme not in ('http', 'https') or not local.netloc or local.username or local.path or local.query or local.fragment:
        raise AppError('Configure a Plex server base URL without credentials or a path.', 503)


class Store:
    def __init__(self):
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
        if os.stat(STATE_DIR).st_mode & 0o077:
            raise AppError('The private state directory must have permissions 0700.', 503)
        path = os.path.join(STATE_DIR, 'community.sqlite3')
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(path, 0o600)
        self.db = sqlite3.connect(path, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
              id TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires INTEGER NOT NULL,
              account TEXT, user_id TEXT, name TEXT, pin TEXT, code TEXT, state TEXT);
            CREATE TABLE IF NOT EXISTS shares (
              id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL,
              source TEXT NOT NULL, title TEXT NOT NULL, tracks TEXT NOT NULL,
              revision TEXT NOT NULL, updated INTEGER NOT NULL,
              UNIQUE(owner, source));
            CREATE TABLE IF NOT EXISTS shuffle_state (scope TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS members (id TEXT PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS share_recipients (
              share_id TEXT NOT NULL, user_id TEXT NOT NULL, PRIMARY KEY(share_id,user_id));
            CREATE TABLE IF NOT EXISTS limits (key TEXT PRIMARY KEY, count INTEGER, until INTEGER);
        ''')
        for key in ('client', 'secret'):
            self.db.execute('INSERT OR IGNORE INTO meta VALUES (?,?)', (key, secrets.token_urlsafe(32)))
        self.db.execute('DELETE FROM sessions WHERE expires < ?', (time.time(),))
        self.db.execute('DELETE FROM limits WHERE until < ?', (time.time(),))
        self.db.commit()

    def meta(self, key):
        return self.db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()[0]

    def session(self, raw):
        if not raw:
            return None
        row = self.db.execute('SELECT * FROM sessions WHERE id=? AND expires>?', (digest(raw), time.time())).fetchone()
        return dict(row) if row else None

    def new_session(self, account=None, user=None):
        raw = secrets.token_urlsafe(32)
        self.db.execute('INSERT INTO sessions(id,csrf,expires,account,user_id,name) VALUES (?,?,?,?,?,?)',
                        (digest(raw), secrets.token_urlsafe(32), int(time.time()) + (SESSION_SECONDS if account else 600),
                         account, user['id'] if user else None, user['name'] if user else None))
        self.db.commit()
        return raw, self.session(raw)

    def remove(self, session):
        if session:
            self.db.execute('DELETE FROM sessions WHERE id=?', (session['id'],))
            self.db.commit()

    def rate_limit(self, key, maximum=20):
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO limits VALUES (?,0,?)', (key, int(time.time()) + 600))
            self.db.execute('UPDATE limits SET count=count+1 WHERE key=?', (key,))
            count = self.db.execute('SELECT count FROM limits WHERE key=?', (key,)).fetchone()[0]
        if count > maximum:
            raise AppError('Too many sign-in attempts. Try again in ten minutes.', 429)

    @contextlib.contextmanager
    def locked(self):
        # Shared by sync, publish and unpublish across WSGI workers.
        with open(os.path.join(STATE_DIR, 'changes.lock'), 'a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise AppError('Another playlist change is running. Try again shortly.', 409)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


def signed_in(session):
    if not session or not session['account']:
        raise AppError('Sign in with Plex to continue.', 401)


def identity(account):
    user = json.loads(request('https://plex.tv/api/v2/user', account, 'application/json'))
    uid = str(user.get('id', ''))
    if not uid.isdigit():
        raise AppError('Plex did not return a valid account.', 403)
    resources = ET.fromstring(request('https://plex.tv/api/resources?includeHttps=1', account, 'application/xml'))
    matches = [d for d in resources.iter('Device') if d.get('clientIdentifier') == MACHINE
               and 'server' in d.get('provides', '').split(',') and d.get('accessToken')]
    if len(matches) != 1:
        raise AppError('Your Plex account does not have access to this server.', 403)
    token = matches[0].get('accessToken')
    if get_server_identity(token)['machineIdentifier'] != MACHINE:
        raise AppError('The configured Plex server identity does not match.', 503)
    # An actual authenticated library request is required, not just /identity.
    sections = ET.fromstring(request(PLEX_URL + '/library/sections', token, 'application/xml'))
    if not any(s.get('type') == 'artist' for s in sections.findall('Directory')):
        raise AppError('Your Plex account needs access to a Music library.', 403)
    return {'id': uid, 'name': user.get('username') or user.get('title') or ('Plex user ' + uid),
            'server_owner': matches[0].get('owned') in ('1', 'true')}, token


def member(session):
    signed_in(session)
    user, token = identity(session['account'])
    if user['id'] != session['user_id']:
        raise AppError('Account identity changed. Sign out and sign in again.', 403)
    return user, token


def cookie_value(raw, age):
    cookie = SimpleCookie()
    cookie[COOKIE] = raw
    cookie[COOKIE]['path'] = urllib.parse.urlsplit(PUBLIC_URL).path or '/'
    cookie[COOKIE]['secure'] = True
    cookie[COOKIE]['httponly'] = True
    cookie[COOKIE]['samesite'] = 'Lax'
    cookie[COOKIE]['max-age'] = age
    return cookie.output(header='').strip()


def read_cookie(environ):
    try:
        cookie = SimpleCookie(environ.get('HTTP_COOKIE', ''))
        return cookie[COOKIE].value if COOKIE in cookie else None
    except Exception:
        return None


def csrf_check(environ, session, data):
    if not session or not hmac.compare_digest(str(data.get('csrf', '')), session['csrf']):
        raise AppError('Session expired or request could not be verified. Refresh the page.', 403)
    public = urllib.parse.urlsplit(PUBLIC_URL)
    if environ.get('HTTP_ORIGIN') != public.scheme + '://' + public.netloc:
        raise AppError('Request origin was rejected.', 403)


def start_login(store, session, environ):
    store.rate_limit('login:' + digest(environ.get('REMOTE_ADDR', 'unknown')))
    data = json.loads(request('https://plex.tv/api/v2/pins?strong=true', accept='application/json', method='POST'))
    if not str(data.get('id', '')).isdigit() or not data.get('code'):
        raise AppError('Plex could not start sign-in. Try again.', 502)
    state = secrets.token_urlsafe(32)
    with store.db:
        store.db.execute('UPDATE sessions SET pin=?,code=?,state=? WHERE id=?',
                         (str(data['id']), data['code'], state, session['id']))
    forward = PUBLIC_URL + '?' + urllib.parse.urlencode({'auth': 'return', 'state': state})
    return 'https://app.plex.tv/auth#?' + urllib.parse.urlencode({
        'clientID': CLIENT_ID, 'code': data['code'], 'forwardUrl': forward,
        'context[device][product]': PRODUCT})


def finish_login(store, session, state):
    if not session or session['account'] or not session['pin'] or not hmac.compare_digest(state, session['state'] or ''):
        raise AppError('Sign-in expired or belongs to another browser. Start again.', 403)
    data = json.loads(request('https://plex.tv/api/v2/pins/' + session['pin'] + '?' +
                             urllib.parse.urlencode({'code': session['code']}), accept='application/json'))
    account = data.get('authToken')
    if not account:
        raise AppError('Plex sign-in was not completed. Return to the app and try again.', 401)
    user, unused = identity(account)
    # Consume once and rotate the browser session after authentication.
    with store.db:
        changed = store.db.execute('DELETE FROM sessions WHERE id=? AND state=?', (session['id'], state)).rowcount
    if not changed:
        raise AppError('Sign-in was already completed. Refresh the page.', 403)
    return store.new_session(account, user)


def owned_playlist(key, token):
    if not isinstance(key, str) or not key.isdigit():
        raise AppError('Invalid playlist selection.')
    match = next((p for p in get_playlists(token) if p['ratingKey'] == key), None)
    if not match or match['smart']:
        raise AppError('Choose one of your regular audio playlists.', 403)
    return match


def remember_member(store, user):
    with store.db:
        store.db.execute('INSERT INTO members VALUES (?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name',
                         (user['id'], user.get('name') or ('Plex user ' + user['id'])))


def discover_people(store, session, user):
    """Only the authenticated server owner can seed the full Plex directory.
    Persist names and IDs, never shared-server credentials or email addresses.
    """
    warning = ''
    if user.get('server_owner'):
        try:
            url = 'https://plex.tv/api/servers/' + urllib.parse.quote(MACHINE, safe='') + '/shared_servers'
            root = ET.fromstring(request(url, session['account'], 'application/xml'))
            for shared in root.iter('SharedServer'):
                uid = shared.get('userID', '')
                music = any(sec.get('shared', '').lower() in ('1','true','yes') and
                            (sec.get('type') == 'artist' or sec.get('title', '').lower() == 'music')
                            for sec in shared.iter('Section'))
                if uid.isdigit() and music:
                    remember_member(store, {'id':uid, 'name':shared.get('username') or ('Plex user ' + uid)})
        except Exception:
            warning = 'Could not refresh the Plex member list. Previously discovered people are still shown.'
        try:
            home = json.loads(request('https://plex.tv/api/v2/home/users', session['account'], 'application/json'))
            for person in home.get('users', []):
                uid = str(person.get('id', ''))
                # Managed Home profiles without independent credentials cannot log in here.
                if uid.isdigit() and person.get('username'):
                    remember_member(store, {'id':uid, 'name':person['username']})
        except Exception:
            pass  # Shared-server and already authenticated members remain available.
    people = [dict(row) for row in store.db.execute('SELECT id,name FROM members WHERE id!=? ORDER BY name COLLATE NOCASE', (session['user_id'],))]
    if not people and not warning:
        warning = 'No other people are listed yet. The server owner can sign in once to load Plex users; other people also appear after their first sign-in.'
    return people, warning


def recipients_for(store, sid):
    return [dict(row) for row in store.db.execute(
        'SELECT m.id,m.name FROM share_recipients r JOIN members m ON m.id=r.user_id WHERE r.share_id=? ORDER BY m.name COLLATE NOCASE', (sid,))]


def publish(store, session, token, key, recipients):
    if (not isinstance(recipients, list) or not recipients or len(recipients) > 200 or
            any(not isinstance(uid, str) or not uid.isdigit() for uid in recipients)):
        raise AppError('Select at least one person to share with.')
    recipients = list(dict.fromkeys(recipients))
    known = {r['id'] for r in store.db.execute('SELECT id FROM members')}
    if session['user_id'] in recipients or any(uid not in known for uid in recipients):
        raise AppError('Choose people from the available member list.', 403)
    with store.locked():
        playlist = owned_playlist(key, token)
        keys = playlist_keys(key, token, playlist['tracks'])
        if not keys:
            raise AppError('Share a playlist containing at least one track.')
        existing = store.db.execute('SELECT id FROM shares WHERE owner=? AND source=?',
                                    (session['user_id'], key)).fetchone()
        sid = existing[0] if existing else secrets.token_urlsafe(18)
        with store.db:
            store.db.execute('''INSERT INTO shares VALUES (?,?,?,?,?,?,?,?)
              ON CONFLICT(owner,source) DO UPDATE SET name=excluded.name,title=excluded.title,
              tracks=excluded.tracks,revision=excluded.revision,updated=excluded.updated''',
              (sid, session['user_id'], session['name'], key, playlist['title'], json.dumps(keys),
               secrets.token_hex(16), int(time.time())))
            store.db.execute('DELETE FROM share_recipients WHERE share_id=?', (sid,))
            store.db.executemany('INSERT INTO share_recipients VALUES (?,?)', [(sid,uid) for uid in recipients])
    return {'message': 'Portal access saved for %s selected %s. No Plex copy was made.' % (len(recipients), 'person' if len(recipients)==1 else 'people')}


def unpublish(store, session, sid):
    with store.locked(), store.db:
        changed = store.db.execute('DELETE FROM shares WHERE id=? AND owner=?', (sid, session['user_id'])).rowcount
        if not changed:
            raise AppError('This shared playlist is not yours or is no longer available.', 403)
        store.db.execute('DELETE FROM share_recipients WHERE share_id=?', (sid,))
    return {'message': 'Sharing stopped. Copies already pulled into other accounts are unchanged.'}


def share_row(store, sid):
    row = store.db.execute('SELECT * FROM shares WHERE id=?', (sid,)).fetchone()
    if not row:
        raise AppError('This playlist is no longer shared. Refresh the page.', 404)
    return dict(row)


def pull_state(store, session, token, sid):
    share = share_row(store, sid)
    if share['owner'] == session['user_id']:
        raise AppError('This is your own shared playlist.')
    if not store.db.execute('SELECT 1 FROM share_recipients WHERE share_id=? AND user_id=?', (sid,session['user_id'])).fetchone():
        raise AppError('This playlist is not shared with your account.', 403)
    keys = json.loads(share['tracks'])
    return destination_state(share, keys, token, session['user_id'])


def destination_list(token):
    # User-scoped flat list, including folders' contents and conflicting titles.
    rows = collection('/playlists?type=15', token)
    if any(i.tag != 'Playlist' or not i.get('title') or
           not re.fullmatch('[1-9][0-9]*', i.get('ratingKey', '')) for i in rows):
        raise AppError('Cannot verify the destination playlist collection.')
    return rows


def destination_matches(share, token, uid):
    matches = []
    for item in destination_list(token):
        if item.get('title') != share['title']:
            continue
        # Plex lists this user's playlists. Reject conflicting ownership metadata.
        if (item.get('ratingKey') == share['source'] or item.get('playlistType') != 'audio'
                or item.get('isShared', '0').lower() not in ('0', 'false')
                or item.get('isOwned', '1').lower() not in ('1', 'true')
                or item.get('shared', '0').lower() not in ('0', 'false')
                or item.get('owned', '1').lower() not in ('1', 'true')
                or item.get('allowEdit', '1').lower() not in ('1', 'true')
                or any(item.get(k, uid) != uid for k in ('ownerID','ownerId','userID','userId'))):
            raise AppError('Title conflicts with a shared, protected or unowned playlist.', 403)
        matches.append(dict(ratingKey=item.get('ratingKey'),
                            smart=item.get('smart','0').lower() not in ('0','false'),
                            tracks=int(item.get('leafCount')) if 'leafCount' in item.attrib else None))
    return matches


def verify_listing(share, token, uid, target):
    matches = destination_matches(share, token, uid)
    if len(matches) != 1 or matches[0]['smart'] or matches[0]['ratingKey'] != target:
        raise AppError('Could not verify the unique destination playlist and its ownership.')
    return matches[0]['tracks']


def destination_state(share, keys, token, uid):
    if not keys or not share['title'] or not all(re.fullmatch('[0-9]+', k) for k in keys):
        raise AppError('Empty or invalid source playlist.')
    matches = destination_matches(share, token, uid)
    if len(matches) > 1 or (matches and matches[0]['smart']):
        raise AppError('Your account has duplicate titles or a smart playlist with this title. Rename it before pulling.')
    target = matches[0]['ratingKey'] if matches else None
    if target is not None and not target.isdigit():
        raise AppError('Invalid destination playlist ID.')
    if target == share['source']:
        raise AppError('Destination resolved to the publisher playlist. Sync blocked.', 403)
    old = read_target_items(target, token, matches[0].get("tracks")) if target else []
    if matches and matches[0].get('tracks') not in (None, len(old)):
        raise AppError('Incomplete destination playlist.')
    status = 'CREATE' if target is None else ('UP TO DATE' if keys == keys_of(old) else 'UPDATE')
    for offset in range(0, len(keys), 100):
        batch = list(dict.fromkeys(keys[offset:offset + 100]))
        visible = collection('/library/metadata/' + ','.join(batch), token)
        if {i.get('ratingKey') for i in visible if i.tag == 'Track'} != set(batch):
            raise AppError('You do not have access to every track in this shared playlist. No changes made.', 403)
    return share, keys, target, old, status


def make_ticket(store, session, share, keys, target, old, copy_to=None):
    payload = dict(version=VERSION, delete_id=target, copy_to=copy_to, session=session['id'], user=session['user_id'], share=share['id'], revision=share['revision'],
                   machine=MACHINE, expires=int(time.time())+600,
                   fingerprint=fingerprint(share['title'], keys, target, keys_of(old)))
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(',', ':')).encode()).decode()
    sig = hmac.new(store.meta('secret').encode(), raw.encode(), hashlib.sha256).hexdigest()
    return raw + '.' + sig


def verify_ticket(store, session, ticket):
    try:
        raw, sig = ticket.split('.')
        expected = hmac.new(store.meta('secret').encode(), raw.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise ValueError()
        data = json.loads(base64.urlsafe_b64decode(raw))
        if (data.get('version') != VERSION or data['expires'] < time.time() or data['session'] != session['id'] or
                data['user'] != session['user_id'] or data['machine'] != MACHINE):
            raise ValueError()
        return data
    except Exception:
        raise AppError('Preview expired or belongs to another session. Preview again.', 403) from None


def copy_preview(keys, old, status):
    labels = {'CREATE':'Not Copied', 'UPDATE':'Out of Sync', 'UP TO DATE':'Synchronized'}
    actions = {'CREATE':'Create a new playlist.', 'UP TO DATE':'No changes required.',
               'UPDATE':'Permanently delete the destination playlist and recreate it with a new Plex ID. '
                        'All destination customization will be lost. There is no backup if creation fails.'}
    return dict(status=labels[status], delete_required=status == 'UPDATE',
                detail='Source: %d tracks. Destination: %d tracks. %s' % (len(keys), len(old), actions[status]))


def preview_pull(store, session, token, sid):
    share, keys, target, old, status = pull_state(store, session, token, sid)
    result = copy_preview(keys, old, status)
    result.update(title=share['title'], publisher=share['name'])
    if ENABLE_SYNC and status != 'UP TO DATE':
        result['ticket'] = make_ticket(store, session, share, keys, target, old)
    return result


def sync_pull(store, session, token, ticket, confirm_delete=False):
    if not ENABLE_SYNC:
        raise AppError('Sync is disabled in server configuration.', 403)
    plan = verify_ticket(store, session, ticket)
    if plan.get('copy_to'):
        raise AppError('Wrong preview type.', 403)
    with store.locked():
        share, keys, target, old, status = pull_state(store, session, token, plan['share'])
        check_reorder(store, session['user_id'], target)
        if share['revision'] != plan['revision']:
            raise AppError('The publisher refreshed this playlist. Preview again.', 409)
        if status == 'UP TO DATE':
            return {'status': status, 'detail': 'Your tracks already match. No changes made.'}
        if fingerprint(share['title'], keys, target, keys_of(old)) != plan['fingerprint']:
            raise AppError('Your playlist changed after preview. Preview again.', 409)
        return write_copy(share, keys, target, old, token, session['user_id'], plan, confirm_delete)


def mismatch(expected, actual):
    for position, (a, b) in enumerate(zip(expected, actual), 1):
        if a != b:
            return position
    if len(expected) != len(actual):
        return min(len(expected), len(actual)) + 1


def write_copy(share, keys, target, old, token, uid, plan, confirm_delete):
    if target and (confirm_delete is not True or plan.get('delete_id') != target
                   or target == share['source'] or not token):
        raise AppError('Explicit deletion confirmation for this destination is required.', 403)
    op = secrets.token_hex(8)
    trace = dict(operation=op, target=target, source_count=len(keys), before=len(old),
                 after=None, submitted=0, deleted=False, stage='preflight', responses=[])
    marker = sync_trace.set(trace)
    try:
        if target:
            verify_listing(share, token, uid, target)
            trace['stage'] = 'delete'
            request(PLEX_URL + '/playlists/' + target, token, method='DELETE', write=True)
            trace['stage'] = 'verify deletion'
            if any(i.get('ratingKey') == target or i.get('title') == share['title']
                   for i in destination_list(token)):
                raise AppError('Original ID or matching title still present. Creation stopped.')
            trace['deleted'] = True
        trace['stage'] = 'create'
        created = create_copy(keys, token, share, uid, target, trace)
        trace['stage'] = 'verify ownership'
        count = verify_listing(share, token, uid, created)
        trace['stage'] = 'verify entries'
        actual = playlist_keys(created, token, count)
        trace['after'] = len(actual)
        trace['first_mismatch'] = mismatch(keys, actual)
        if trace['first_mismatch']:
            raise AppError('Destination count or order differs at track %d.' % trace['first_mismatch'])
        trace['stage'] = 'verified'
        return dict(status='UPDATED' if target else 'CREATED',
                    detail='Verified %d tracks in order in the destination account.' % len(keys))
    except Exception as exc:
        reason = str(exc) if isinstance(exc, (PlexError, AppError)) else type(exc).__name__
        trace['reason'] = reason
        warning = ('Original deleted. Recreation failed or could not be verified.' if trace['deleted']
                   else 'Deletion not verified. No replacement attempted.' if target
                   else 'Creation failed or could not be verified.')
        return dict(status='CHECK REQUIRED', detail='%s %s: %s Inspect Plex before retrying. Reference %s.'
                    % (warning, trace['stage'], reason, op))
    finally:
        sync_trace.reset(marker)
        sync_log.warning('sync %s', json.dumps(trace))


def recipient_token(session, owner_token, uid):
    if not isinstance(uid, str) or not uid.isascii() or not uid.isdigit() or uid == session['user_id']:
        raise AppError('Choose another Plex account.')
    account = session['account']
    url = 'https://plex.tv/api/servers/' + urllib.parse.quote(MACHINE, safe='') + '/shared_servers'
    root = ET.fromstring(request(url, account, 'application/xml'))
    matches = [s for s in root.iter('SharedServer') if s.get('userID') == uid and
               any(section.get('shared', '').lower() in ('1','true','yes') and
                   (section.get('type') == 'artist' or section.get('title','').lower() == 'music')
                   for section in s.iter('Section'))]
    if len(matches) > 1:
        raise AppError('Ambiguous server membership.')
    token = matches[0].get('accessToken') if matches else None
    if not token:
        home = json.loads(request('https://plex.tv/api/v2/home/users', account, 'application/json'))
        person = next((u for u in home.get('users', []) if str(u.get('id')) == uid), None)
        if not person or person.get('protected') or person.get('admin'):
            raise AppError('No accessible recipient Music token or eligible Home account.')
        switch = ET.fromstring(request('https://plex.tv/api/home/users/%s/switch' % uid,
                                       account, 'application/xml', method='POST'))
        auth = switch.get('authenticationToken') or switch.get('authToken')
        if not auth or auth == account:
            raise AppError('Home switch failed.')
        who, token = identity(auth)
        if who['id'] != uid or who.get('server_owner'):
            raise AppError('Home account mismatch.')
    if not token or token in (owner_token, account):
        raise AppError('Recipient credentials unavailable.')
    return token


def check_reorder(store, uid, key):
    scope = json.dumps([MACHINE, uid, key])
    saved = store.db.execute('SELECT body FROM shuffle_state WHERE scope=?', (scope,)).fetchone()
    if saved and json.loads(saved[0]).get('job', {}).get('until', 0) > time.time():
        raise AppError('Shuffle in progress. Try syncing later.', 409)


def direct_copy(store, session, user, owner_token, data):
    if not user.get('server_owner') or user['id'] != session['user_id'] or not ENABLE_SYNC:
        raise AppError('Only the Plex server owner can copy to another account.', 403)
    apply = data['action'] == 'copy_apply'
    if apply:
        plan = verify_ticket(store, session, data.get('ticket'))
        if not plan.get('copy_to') or data.get('confirmed') is not True:
            raise AppError('Confirm the destination preview first.', 403)
        uid, key = plan['copy_to'], plan['share']
    else:
        uid, key = data.get('recipient'), data.get('playlist')
    with store.locked():
        check_reorder(store, user['id'], key)
        token = recipient_token(session, owner_token, uid)
        source = owned_playlist(key, owner_token)
        keys = playlist_keys(key, owner_token, source['tracks'])
        if not keys:
            raise AppError('Empty or incomplete source. Refresh and try again.')
        share = dict(id=key, title=source['title'], source=key, revision='direct', direct=True)
        _, _, target, old, status = destination_state(share, keys, token, uid)
        check_reorder(store, uid, target)
        if not apply or status == 'UP TO DATE':
            result = copy_preview(keys, old, status)
            if status != 'UP TO DATE':
                result['ticket'] = make_ticket(store, session, share, keys, target, old, uid)
            return result
        if fingerprint(source['title'], keys, target, keys_of(old)) != plan['fingerprint']:
            raise AppError('Source or destination changed. Preview again.', 409)
        result = write_copy(share, keys, target, old, token, uid, plan, data.get('confirm_delete'))
        result['status'] = {'CREATED':'Copied','UPDATED':'Synchronized',
                            'CHECK REQUIRED':'Verification Failed'}[result['status']]
        return result


def track_info(item):
    return [item.get('title') or 'Untitled', item.get('originalTitle') or
            item.get('grandparentTitle') or '', item.get('parentTitle') or '']


def balanced(items, rng):
    # Hold the last artist out when possible. Randomize among feasible
    # candidates, but take a majority artist before it becomes unavoidable.
    groups = {}
    for item in items:
        _, artist, album = track_info(item)
        artist = artist.strip().casefold() or item.get('grandparentRatingKey') or ''
        album = item.get('parentRatingKey') or album.strip().casefold()
        groups.setdefault(artist, {}).setdefault(album, []).append(item)
    artists, albums = [], {}
    for artist, records in groups.items():
        albums[artist] = []
        for album, tracks in records.items():
            rng.shuffle(tracks)
            heapq.heappush(albums[artist], (-len(tracks), rng.random(), album))
        heapq.heappush(artists, (-sum(map(len, records.values())), rng.random(), artist))
    result = []
    last = previous = None
    while artists:
        pool = [heapq.heappop(artists) for _ in range(min(8, len(artists)))]
        def score(entry):
            count, _, artist = entry
            records = albums[artist]
            clash = len(records) == 1 and previous and records[0][2] == previous
            return (bool(artist and artist == last),
                    -count * 2 < len(items) - len(result) + 1,
                    bool(clash), -rng.random() ** (1 / -count))
        # Random ties should favor larger buckets.
        n, tie, artist = min(pool, key=score)
        pool.remove((n, tie, artist))
        for entry in pool:
            heapq.heappush(artists, entry)
        records = albums[artist]
        record = heapq.heappop(records)
        if previous and record[2] == previous and records:
            other = heapq.heappop(records)
            heapq.heappush(records, record)
            record = other
        m, _, album = record
        result.append(groups[artist][album].pop())
        if m < -1:
            heapq.heappush(records, (m+1, rng.random(), album))
        if n < -1:
            heapq.heappush(artists, (n+1, rng.random(), artist))
        last, previous = artist, album
    return result


def moves(before, after):
    # Keep a longest increasing subsequence of original positions.
    positions = {key: i for i, key in enumerate(before)}
    tails, ends, parents = [], [], {}
    for key in after:
        index = positions[key]
        level = bisect.bisect_left(tails, index)
        parents[key] = ends[level-1] if level else None
        tails[level:level+1] = [index]
        ends[level:level+1] = [key]
    fixed = set()
    key = ends[-1] if ends else None
    while key is not None:
        fixed.add(key)
        key = parents[key]
    return [(key, after[i-1] if i else None) for i, key in enumerate(after) if key not in fixed]


def shuffle_action(store, session, token, data):
    if data['action'] == 'shuffle_preview':
        with store.locked():
            return reorder(store, session, token, data, {})
    started = time.monotonic()
    batch = dict(action=data['action'], stage='lock', acknowledged=0)
    marker = shuffle_trace.set(batch)
    try:
        with store.locked():
            result = reorder(store, session, token, data, batch)
            batch.update(stage='complete' if result['done'] else 'awaiting_continue',
                         remaining=result.get('remaining', 0), verified=result.get('verified', 0))
            return result
    except Exception as exc:
        batch['failure'] = type(exc).__name__
        raise
    finally:
        shuffle_trace.reset(marker)
        batch['elapsed_ms'] = int((time.monotonic()-started)*1000)
        shuffle_log.warning('shuffle %s', json.dumps(batch))


def reorder(store, session, token, data, batch):
    key, action = data.get('playlist'), data['action']
    db = store.db
    scope = json.dumps([MACHINE, session['user_id'], key])
    row = db.execute('SELECT body FROM shuffle_state WHERE scope=?', (scope,)).fetchone()
    state = json.loads(row[0]) if row else {}
    def save():
        with db:
            db.execute('INSERT OR REPLACE INTO shuffle_state VALUES (?,?)', (scope, json.dumps(state)))
    job = state.get('job')
    if action != 'shuffle_preview':
        prior = job or {}
        batch.update(operation=prior.get('operation') or secrets.token_hex(8),
                     batch=prior.get('batch', 0)+1, stage='read')
        shuffle_log.warning('shuffle %s', json.dumps(batch))
    playlist = owned_playlist(key, token)
    items = read_target_items(key, token, playlist['tracks'])
    if playlist['tracks'] not in (None, len(items)):
        raise AppError('Playlist changed or returned incomplete data. Reload and try again.', 409)
    pairs = {i.get('playlistItemID'): i.get('ratingKey') for i in items}
    current = list(pairs)
    now = time.time()
    batch.update(stage='validate', tracks=len(items))
    if action == 'shuffle_preview':
        if job and job['until'] > now:
            raise AppError('Reordering is already in progress.', 409)
        if len(items) < 2:
            raise AppError('At least two tracks are needed to shuffle.')
        undo = data.get('method') == 'undo'
        check = data.get('method') == 'check'
        resume = data.get('method') == 'resume'
        checkpoint = None
        interruption = None
        if resume:
            if not job:
                raise AppError('No interrupted shuffle to resume.', 409)
            target = job['target']
            undo = job['undo']
            if state.get('backup', {}).get('pairs') != pairs or sorted(target) != sorted(current):
                raise AppError('Cannot resume. Playlist entries changed.', 409)
            checkpoint = current == job['expected']
            interruption = ('The app caught a move or verification error.' if job['until'] == 0
                            else 'The reservation expired without a recorded batch result or continuation.')
            if job['expected'] != state['backup']['order'] and not undo:
                interruption += ' An intermediate order was saved.'
        elif check:
            backup = state.get('backup', {})
            target = backup.get('target')
            if not target or backup.get('pairs') != pairs:
                raise AppError('No saved shuffle target for these entries. Generate a new shuffle preview.')
        elif undo:
            backup = state.get('backup')
            if not backup or backup['pairs'] != pairs:
                raise AppError('Undo unavailable. Entries were added, removed or replaced, or there is no backup.')
            target = backup['order']
        else:
            if job and state['backup']['pairs'] == pairs:
                raise AppError('Previous operation interrupted. Choose Resume Interrupted Shuffle or Undo Last Shuffle.')
            rng = secrets.SystemRandom()
            if data.get('method') == 'balanced':
                proposed = balanced(items, rng)
            elif data.get('method') == 'random':
                proposed = items[:]
                rng.shuffle(proposed)
            else:
                raise AppError('Unknown shuffle method.')
            target = [i.get('playlistItemID') for i in proposed]
        info = {i.get('playlistItemID'): track_info(i) for i in items}
        ticket = secrets.token_urlsafe(32)
        state['preview'] = dict(ticket=digest(ticket), session=session['id'], expires=now+900,
                                original=current, pairs=pairs, target=target, undo=undo, check=check, resume=resume)
        save()
        return dict(ticket=ticket, current=[info[k] for k in current[:25]],
                    proposed=[info[k] for k in target[:25]], count=len(items), retrieved=len(items), included=len(target),
                    moves=len(moves(current, target)), undo=undo, checkpoint=checkpoint, interruption=interruption,
                    first_difference=mismatch(current, target),
                    tail_start=max(26, len(items)-24),
                    current_tail=[info[k] for k in current[max(25, len(items)-25):]],
                    proposed_tail=[info[k] for k in target[max(25, len(items)-25):]])
    if not ENABLE_SYNC:
        raise AppError('Playlist writes are disabled.', 403)
    ticket = digest(str(data.get('ticket', '')))
    if action == 'shuffle_apply':
        if job and job['until'] > now:
            raise AppError('Another reorder is in progress.', 409)
        plan = state.pop('preview', None)
        if (not plan or plan['session'] != session['id'] or plan['ticket'] != ticket
                or plan['expires'] < now or data.get('confirmed') is not True):
            raise AppError('Generate a new preview and confirm it.', 403)
        if current != plan['original'] or pairs != plan['pairs']:
            raise AppError('Playlist changed since preview. Generate a new preview.', 409)
        if sorted(plan['target']) != sorted(current):
            raise AppError('Saved order does not match these entries.', 409)
        if plan.get('resume') and (not job or job['target'] != plan['target']):
            raise AppError('Interrupted job changed. Preview again.', 409)
        if current == plan['target']:
            if plan['undo'] or plan.get('check') or plan.get('resume'):
                state.pop('job', None)
                save()
            return dict(done=True, verified=len(current), message='Already in the proposed order. No changes made.')
        if not plan['undo'] and not plan.get('check') and not plan.get('resume'):
            state['backup'] = dict(order=current[:], pairs=pairs, target=plan['target'])
        batch['resume'] = plan.get('resume', False)
        job = state['job'] = dict(operation=batch['operation'], batch=batch['batch'], ticket=ticket, session=session['id'], expected=current[:],
                                  target=plan['target'], undo=plan['undo'], until=now+120)
        save()
    elif (not job or job['ticket'] != ticket or job['session'] != session['id']
          or job['until'] < now):
        batch['stage'] = 'expired' if job and job['until'] <= now else 'invalid_continuation'
        raise AppError('Operation expired or session changed. Use Resume Interrupted Shuffle.', 409)
    try:
        job['operation'], job['batch'] = batch['operation'], batch['batch']
        batch.update(stage='checkpoint', first_difference=mismatch(job['expected'], current))
        if current != job['expected'] or pairs != state['backup']['pairs']:
            raise AppError('Playlist changed during reordering.')
        pending = moves(current, job['target'])
        batch.update(stage='move', pending=len(pending), planned=min(100,len(pending)))
        shuffle_log.warning('shuffle %s', json.dumps(batch))
        deadline = time.monotonic() + 6
        for entry, anchor in pending[:100]:
            path = '/playlists/%s/items/%s/move' % (key, entry)
            if anchor:
                path += '?after=' + anchor
            batch['http'] = None
            request(PLEX_URL + path, token, 'application/xml', method='PUT', write=True)
            batch['acknowledged'] += 1
            current.remove(entry)
            current.insert(current.index(anchor)+1 if anchor else 0, entry)
            if time.monotonic() >= deadline:
                break
        batch.update(stage='verify_batch', http=None)
        actual = read_target_items(key, token, len(current))
        observed = {i.get('playlistItemID'): i.get('ratingKey') for i in actual}
        batch.update(first_difference=mismatch(current, list(observed)), entries_match=observed == pairs)
        if observed != pairs or list(observed) != current:
            raise AppError('Plex returned an unexpected order or changed entries.')
        if current == job['target'] and not job['undo']:
            # Verify a separate full read after the batch result, without retrying writes.
            batch.update(stage='verify_final', http=None)
            time.sleep(1)
            final = read_target_items(key, token, len(current))
            position = mismatch([(entry, pairs[entry]) for entry in current],
                                [(i.get('playlistItemID'), i.get('ratingKey')) for i in final])
            batch['first_difference'] = position
            if position:
                raise AppError('Stored order changed at track %d on the second read.' % position)
        if current == job['target']:
            del state['job']
            if job['undo']:
                del state['backup']
            save()
            return dict(done=True, verified=len(current), message='Original order restored and verified.' if job['undo']
                        else 'Shuffle saved and verified. All %d entries preserved.' % len(current))
        batch['checkpoint_verified'] = len(current)
        job.update(expected=current, until=time.time()+120)
        save()
        return dict(done=False, remaining=len(moves(current, job['target'])))
    except Exception as exc:
        job['until'] = 0
        save()
        reason = str(exc) if isinstance(exc, (AppError, PlexError)) else 'Move or verification failed.'
        raise AppError(reason + ' Order may be partial. Original saved. Use Resume Interrupted Shuffle or Undo Last Shuffle.', 409) from None


def catalogue(store, session, token):
    mine = get_playlists(token)
    own_shares = {r['source']: r['id'] for r in store.db.execute('SELECT source,id FROM shares WHERE owner=?', (session['user_id'],))}
    for playlist in mine:
        scope = json.dumps([MACHINE, session['user_id'], playlist['ratingKey']])
        saved = store.db.execute('SELECT body FROM shuffle_state WHERE scope=?', (scope,)).fetchone()
        playlist['unfinished'] = bool(saved and json.loads(saved[0]).get('job'))
        playlist['share_id'] = own_shares.get(playlist['ratingKey'])
        playlist['recipients'] = recipients_for(store, playlist['share_id']) if playlist['share_id'] else []
    shared = [dict(r) for r in store.db.execute('SELECT id,owner,name,source,title,revision,updated,tracks FROM shares WHERE owner=? OR id IN (SELECT share_id FROM share_recipients WHERE user_id=?) ORDER BY name,title', (session['user_id'],session['user_id']))]
    for row in shared:
        row['tracks'] = len(json.loads(row['tracks']))
        row['mine'] = row['owner'] == session['user_id']
        if row['mine']:
            row['recipients'] = recipients_for(store, row['id'])
        del row['owner']
        del row['source']
        del row['revision']
    return {'mine': mine, 'shared': shared, 'name': session['name'], 'sync_enabled': ENABLE_SYNC}
def page(session, nonce):
    logged = bool(session and session['account'])
    csrf = session['csrf']
    base = html.escape(PUBLIC_URL, quote=True)
    if not logged:
        content = '''<section><h1>Your playlists, shared with your Plex community.</h1>
        <p>Sign in to see your playlists, share selected playlists, and copy shared playlists into your own account.</p>
        <button type="button" id="login">Sign in with Plex</button>
        <p id="loginMessage" role="status" aria-live="polite"></p>
        <noscript>Enable JavaScript to sign in with Plex.</noscript>
        <p class="muted">You enter your password on Plex. This app never receives it. You must already have Music access to this server.</p></section>'''
        script = r'''
const base = BASE_URL, csrf = CSRF;
const loginButton = document.getElementById('login');
const loginMessage = document.getElementById('loginMessage');
loginButton.addEventListener('click', async () => {
    loginButton.disabled = true;
    loginMessage.textContent = 'Connecting to Plex…';
    try {
        if (location.origin !== new URL(base).origin) {
            throw new Error('Open the configured app address to sign in: ' + base);
        }
        const response = await fetch(base, {method:'POST', credentials:'same-origin', redirect:'error',
            headers:{'Content-Type':'application/json'}, body:JSON.stringify({action:'login',csrf})});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Could not start Plex sign-in.');
        const auth = new URL(data.auth_url);
        if (auth.origin !== 'https://app.plex.tv' || auth.pathname !== '/auth') {
            throw new Error('Plex returned an unexpected sign-in address.');
        }
        location.assign(auth.href);
    } catch(error) {
        loginMessage.textContent = error.message;
        loginButton.disabled = false;
    }
});
'''.replace('BASE_URL', json.dumps(PUBLIC_URL).replace('<', '\\u003c')).replace('CSRF', json.dumps(csrf))
    else:
        content = '''<div class="account"><span>Signed in as <strong>%s</strong></span><button id="logout" class="secondary">Sign out</button></div>
        <p class="notice">Portal invitations let recipients pull a snapshot.
        Only a confirmed Plex copy writes directly to another account.</p>
        <div id="message" role="status" aria-live="polite"></div>
        <div class="columns"><section><h2>My playlists</h2><p class="muted">Choose people for each regular audio playlist, update recipients, or stop sharing.</p><div id="mine">Loading…</div></section>
        <section><h2>Portal invitations</h2><p class="muted">Preview a playlist before pulling it into your account.</p><input id="search" type="search" placeholder="Find a playlist or person" aria-label="Search shared playlists"><div id="shared">Loading…</div></section></div>
        <section id="recipients" hidden><h2 id="recipientTitle">Choose people</h2>
        <p>Select people. A portal invitation alone does not copy a playlist into Plex.</p>
        <p id="peopleWarning" role="status"></p><input id="peopleSearch" type="search" placeholder="Search people" aria-label="Search people">
        <div id="peopleList"></div><p id="recipientCount"></p>
        <button id="saveRecipients">Save portal invitation only</button> <button id="cancelRecipients" class="secondary">Cancel</button><button hidden id="direct">Preview Plex copy / sync</button><div id="copyResults"></div></section>
        <section id="preview" hidden><h2>Preview pull</h2><p id="previewText"></p><button id="sync" hidden>Sync to my account</button></section>''' % html.escape(session['name'])
        script = r'''
const base = BASE_URL, csrf = CSRF;
let busy = false, ticket = null, sharedRows = [], people = [], peopleWarning = "", sharingPlaylist = null;
let selectedPeople = new Set();
const message = document.getElementById('message');
const previewBox = document.getElementById('preview');
const syncButton = document.getElementById('sync');
async function api(action, fields = {}) {
    const response = await fetch(base, {method:'POST', credentials:'same-origin',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({action,csrf,...fields})});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'The request failed.');
    return data;
}
async function run(task) {
    if (busy) return;
    busy = true;
    document.querySelectorAll('button,select').forEach(b => b.disabled = true);
    message.textContent = 'Working…';
    try { await task(); }
    catch (error) { ticket = null; syncButton.hidden = true; message.textContent = error.message; }
    finally { busy = false; document.querySelectorAll('button,select').forEach(b => b.disabled = false); }
}
function button(label, fn) {
    const b = document.createElement('button'); b.textContent = label;
    b.className = 'secondary'; b.addEventListener('click', () => run(fn)); return b;
}
function card(title, detail) {
    const box = document.createElement('article');
    const heading = document.createElement('h3'); heading.textContent = title;
    const meta = document.createElement('p'); meta.className='muted'; meta.textContent = detail;
    box.append(heading,meta); return box;
}
function clearPreview() { ticket=null; syncButton.hidden=true; previewBox.hidden=true; }
function shufflePanel(p, row) {
    const panel=document.createElement('div');
    row.appendChild(panel);
    let plan;
    const resumeButton=button('Resume Interrupted Shuffle',()=>open(false,false,true));
    resumeButton.hidden=!p.unfinished;
    async function open(undo,check=false,resume=false) {
        panel.innerHTML='<select aria-label="Shuffle method"><option value="balanced">Balanced Shuffle</option><option value="random">Random Shuffle</option></select><p role="status"></p><div class="orders"></div>';
        const [method,status,orders]=panel.children;
        method.hidden=undo || check || resume;
        const apply=button(resume?'Confirm resume':undo?'Restore original order':check?'Reapply saved shuffle':'Apply shuffle',async()=>{
            if(!plan || !confirm((resume?'Resume the interrupted operation? Later manual edits will be overwritten. ':'')+'Permanently '+(plan.undo?'restore':'reorder')+' all '+plan.count+' entries in “'+p.title+'”?')) {
                message.textContent='No changes made.'; return;
            }
            const fields={playlist:p.ratingKey,ticket:plan.ticket,confirmed:true};
            const counts=summary(plan), totalMoves=plan.moves;
            status.textContent=counts+' · Starting '+totalMoves+' moves. Keep this page open.';
            plan=null; apply.hidden=true;
            try {
                let action='shuffle_apply';
                while(true) {

                    const result=await api(action,fields);
                    if(result.done) {
                        resumeButton.hidden=true; orders.replaceChildren();
                        status.textContent=message.textContent=counts+' · '+result.verified+' tracks verified · '+result.message;
                        return;
                    }
                    action='shuffle_continue';
                    message.textContent=counts+' · '+(totalMoves-result.remaining)+' of '+totalMoves+' moves complete. Keep this page open.';
                    status.textContent=message.textContent;
                }
            } catch(e) {
                resumeButton.hidden=false;
                status.textContent=e.message+' If interrupted, wait two minutes and choose Resume Interrupted Shuffle.';
                throw e;
            }
        });
        function summary(data) {
            return data.count+' total tracks · '+data.retrieved+' retrieved · '+data.included+' included';
        }
        async function generate() {
            apply.hidden=true; plan=null; orders.replaceChildren();
            status.textContent='Reading playlist…';
            try {
                plan=await api('shuffle_preview',{playlist:p.ratingKey,method:resume?'resume':undo?'undo':check?'check':method.value});
            } catch(e) { status.textContent=e.message; throw e; }
            status.textContent=summary(plan)+' · '+plan.moves+' moves · Showing first '+plan.current.length+'. '+(plan.moves?'':'Order already matches.');
            if(resume) status.textContent+=' '+plan.interruption+' Resuming '+(plan.undo?'undo':'shuffle')+'. '+(plan.checkpoint?'Matches the last saved checkpoint.':'Order differs from the last checkpoint. Review before overwriting later edits.');
            if(check) status.textContent+=plan.first_difference?
                ' First difference at track '+plan.first_difference+'. Reapplying will overwrite later manual edits.':
                ' All entries match the saved shuffle.';
            const columns=[['Current',plan.current],['Proposed',plan.proposed]];
            if(plan.proposed_tail.length) columns.push(['Current ending',plan.current_tail],['Proposed ending',plan.proposed_tail]);
            for(const [label,tracks] of columns) {
                const list=document.createElement('ol'), heading=document.createElement('strong');
                if(tracks===plan.proposed_tail || tracks===plan.current_tail) list.start=plan.tail_start;
                heading.textContent=label;
                const col=document.createElement('div'); col.append(heading,list); orders.append(col);
                tracks.forEach(([title,artist,album])=>{
                    const li=document.createElement('li'), meta=document.createElement('div');
                    meta.className='muted'; meta.textContent=(artist||'Unknown artist')+' · '+(album||'Unknown album');
                    li.append(title,meta); list.append(li);
                });
            }
            apply.hidden=!plan.moves && !undo && !check && !resume;
            if(check && !plan.moves) apply.textContent="Confirm matching order";
            message.textContent='Preview only. No changes made.';
        }
        method.onchange=()=>{plan=null;apply.hidden=true;orders.replaceChildren();status.textContent='Generate a new preview.';};
        if(!undo && !check && !resume) panel.append(button('Generate / regenerate preview',generate));
        panel.append(apply,button('Close',async()=>{panel.replaceChildren();message.textContent='';}));
        apply.hidden=true;
        if(undo || check || resume) await generate(); else message.textContent='Choose a shuffle method and generate a preview.';
    }
    panel.before(resumeButton,button('Shuffle Playlist',()=>open(false)),button('Check last shuffle',()=>open(false,true)),button('Undo Last Shuffle',()=>open(true)));
}
async function load() {
    const data = await api('catalogue');
    direct.hidden=!data.can_copy;
    people=data.people || []; peopleWarning=data.people_warning || '';
    const mine = document.getElementById('mine'); mine.replaceChildren();
    if (!data.mine.length) mine.textContent='No audio playlists found in your account.';
    data.mine.forEach(p => {
        const row = card(p.title, (p.tracks ?? 'Unknown') + ' tracks' + (p.smart ? ' · Smart playlist (sharing unavailable)' : ''));
        if(p.share_id) {
            const audience=document.createElement('p');
            audience.textContent=p.recipients.length ? 'Portal invitation: '+p.recipients.map(r=>r.name).join(', ') : 'Choose recipients — visible only to you until selected.';
            row.appendChild(audience);
        }
        if (!p.smart) row.append(button(p.share_id ? 'Manage recipients' : 'Choose recipients…', async () => {
            openRecipients(p);
        }));
        if (!p.smart && data.sync_enabled) shufflePanel(p,row);
        mine.appendChild(row);
    });
    sharedRows = data.shared; renderShared();
    if (!data.sync_enabled) message.textContent='Preview-only mode: the server administrator has not enabled syncing.';
}
function renderShared() {
    const box=document.getElementById('shared'); box.replaceChildren();
    const term=document.getElementById('search').value.toLowerCase();
    const rows=sharedRows.filter(p => (p.title+' '+p.name).toLowerCase().includes(term));
    if (!rows.length) box.textContent=term ? 'No shared playlists match this search.' : 'No playlists have been shared with you yet. Use Choose recipients on one of yours.';
    rows.forEach(p => {
        const row=card(p.title,p.name+' · '+p.tracks+' tracks · Invited '+new Date(p.updated*1000).toLocaleDateString());
        if(p.mine) { const audience=document.createElement('p'); audience.textContent=p.recipients.length ? 'Portal invitation: '+p.recipients.map(r=>r.name).join(', ') : 'Only you — select recipients in My playlists.'; row.appendChild(audience); }
        if(p.mine) row.append(button('Remove invitation',async () => {
            clearPreview(); const result=await api('unshare',{share:p.id}); await load(); message.textContent=result.message;
        }));
        else row.append(button('Preview pull',async () => {
            clearPreview(); const result=await api('preview',{share:p.id});
            document.getElementById('previewText').textContent=result.status+' — '+result.title+' by '+result.publisher+'. '+result.detail;
            syncButton.textContent=result.delete_required?'Delete and recreate my playlist':'Create in my account';
            ticket=result.ticket || null; syncButton.hidden=!ticket; previewBox.hidden=false;
            previewBox.scrollIntoView({behavior:'smooth',block:'nearest'}); message.textContent='Preview complete. No changes made.';
        }));
        box.appendChild(row);
    });
}
syncButton.addEventListener('click', () => run(async () => {
    if(!ticket) return;
    if(!confirm(document.getElementById('previewText').textContent)) return;
    const reviewed=ticket; ticket=null; syncButton.hidden=true;
    // No automatic retry: a disconnected request might already have written.
    try {
        const result=await api('sync',{ticket:reviewed,confirm_delete:true});
        document.getElementById('previewText').textContent=result.status+' — '+result.detail;
        await load(); message.textContent=result.detail;
    } catch(error) { throw new Error(error.message+' A request may have completed. Inspect your Plex playlist and preview again before retrying.'); }
}));
const direct=document.getElementById('direct');
direct.onclick=()=>run(async()=>{
    const output=document.getElementById('copyResults');
    output.replaceChildren();
    if(!selectedPeople.size) throw new Error('Select at least one recipient.');
    const selected=people.filter(p=>selectedPeople.has(p.id));
    const source=sharingPlaylist;
    for(const person of selected) {
        const row=card(person.name+' · '+source.title,'Checking destination…');
        output.append(row);
        const detail=row.querySelector('p');
        try {
            const plan=await api('copy_preview',{playlist:source.ratingKey,recipient:person.id});
            detail.textContent=plan.status+' — '+plan.detail;
            if(plan.ticket) row.append(button((plan.delete_required?'Delete and recreate for ':'Create for ')+person.name,async()=>{
                if(!confirm(source.title+' → '+person.name+'\n'+plan.detail)) {
                    message.textContent='Cancelled.'; return;
                }
                row.querySelector('button').remove();
                detail.textContent='Copying and verifying…';
                try {
                    const result=await api('copy_apply',{ticket:plan.ticket,confirmed:true,confirm_delete:plan.delete_required});
                    detail.textContent=result.status+' — '+result.detail;
                } catch(e) { detail.textContent='Verification Failed — '+e.message+' Preview again before retrying.'; }
                message.textContent=detail.textContent;
            }));
        } catch(e) { detail.textContent='Unsupported or unavailable — '+e.message; }
    }
    message.textContent='Review each destination before confirming.';
});
function openRecipients(playlist) {
    document.getElementById('copyResults').replaceChildren();
    clearPreview(); sharingPlaylist=playlist;
    selectedPeople=new Set((playlist.recipients || []).map(p=>p.id));
    document.getElementById('recipientTitle').textContent='Send “'+playlist.title+'” with…';
    document.getElementById('peopleSearch').value='';
    document.getElementById('peopleWarning').textContent=peopleWarning;
    document.getElementById('recipients').hidden=false;
    renderPeople();
    document.getElementById('recipients').scrollIntoView({behavior:'smooth',block:'nearest'});
    message.textContent='Select recipients and choose an action. Nothing has changed yet.';
}
function renderPeople() {
    const box=document.getElementById('peopleList'); box.replaceChildren();
    const term=document.getElementById('peopleSearch').value.toLowerCase();
    const matches=people.filter(p=>p.name.toLowerCase().includes(term));
    if(!matches.length) box.textContent=people.length ? 'No people match this search.' : 'No other people are available yet.';
    matches.forEach(person=>{
        const label=document.createElement('label'); label.className='person';
        const check=document.createElement('input'); check.type='checkbox'; check.checked=selectedPeople.has(person.id);
        check.addEventListener('change',()=>{
            document.getElementById('copyResults').replaceChildren();
            if(check.checked) selectedPeople.add(person.id); else selectedPeople.delete(person.id);
            document.getElementById('recipientCount').textContent=selectedPeople.size+' selected';
        });
        label.append(check,document.createTextNode(person.name)); box.appendChild(label);
    });
    document.getElementById('recipientCount').textContent=selectedPeople.size+' selected';
}
document.getElementById('peopleSearch').addEventListener('input',renderPeople);
document.getElementById('cancelRecipients').addEventListener('click',()=>{
    if(busy) return; sharingPlaylist=null; document.getElementById('recipients').hidden=true;
});
document.getElementById('saveRecipients').addEventListener('click',()=>run(async()=>{
    if(!sharingPlaylist || !selectedPeople.size) throw new Error('Select at least one person. Use Remove invitation to remove access for everyone.');
    const result=await api('share',{playlist:sharingPlaylist.ratingKey,recipients:[...selectedPeople]});
    sharingPlaylist=null; document.getElementById('recipients').hidden=true;
    await load(); message.textContent=result.message;
}));
document.getElementById('logout').addEventListener('click',()=>run(async()=>{await api('logout'); location.assign(base);}));
document.getElementById('search').addEventListener('input',renderShared);
run(async()=>{await load(); if(!message.textContent || message.textContent==='Working…') message.textContent='';});
'''.replace('BASE_URL', json.dumps(PUBLIC_URL).replace('<', '\\u003c')).replace('CSRF', json.dumps(csrf))
    return '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Plex Playlist Manager</title><style>
    *{box-sizing:border-box}body{margin:0;background:#f4f6f8;color:#202834;font:16px system-ui,sans-serif}
    header{padding:22px max(24px,calc((100vw - 1200px)/2));background:#151515;color:white;font-size:24px;font-weight:700}
    header span{color:#e5a00d}main{max-width:1200px;margin:30px auto;padding:0 24px 48px}
    section{background:white;border:1px solid #dfe3e8;border-radius:12px;padding:24px;margin-bottom:24px}
    .columns{display:grid;grid-template-columns:1fr 1fr;gap:24px}.account{display:flex;justify-content:space-between;align-items:center;gap:16px}
    h1{font-size:30px}h2{margin-top:0}h3{font-size:16px;margin:0}p{line-height:1.5}.muted{color:#637080;font-size:14px}
    .person{display:flex;gap:12px;align-items:center;padding:10px;border-bottom:1px solid #eee}.person input{width:18px;height:18px;accent-color:#e5a00d}#peopleList{max-height:320px;overflow:auto}.orders{display:grid;grid-template-columns:1fr 1fr;gap:10px;max-height:420px;overflow:auto;overflow-wrap:anywhere}.orders ol{padding-left:30px}.orders li{margin-bottom:10px}select{padding:9px;margin-top:12px}article{padding:18px 0;border-top:1px solid #e3e7ec}article button{margin:4px 8px 0 0}
    button{border:0;border-radius:7px;padding:12px 17px;background:#e5a00d;color:#151515;font:600 14px system-ui;cursor:pointer}
    button:disabled{opacity:.5;cursor:wait}.secondary{background:#eef0f3}input[type=search]{padding:12px;width:100%%;border:1px solid #ccd3dc;border-radius:7px;margin-bottom:18px}
    .notice{padding:16px;background:#fff8e6;border:1px solid #efd28b;border-radius:8px}#message{margin:18px 0;white-space:pre-wrap} [hidden]{display:none!important}
    @media(max-width:760px){.columns{grid-template-columns:1fr}.account{align-items:flex-start}}
    </style></head><body><header><span>Plex</span> Playlist Manager</header><main>%s</main><script nonce="%s">%s</script></body></html>''' % (content, nonce, script)


def application(environ, start_response):
    global CLIENT_ID
    store = None
    shuffle_entry = None
    nonce = secrets.token_urlsafe(24)
    extra = []
    content_type = 'application/json; charset=utf-8'
    status = 200
    try:
        config_check()
        store = Store()
        CLIENT_ID = store.meta('client')
        session = store.session(read_cookie(environ))
        method = environ.get('REQUEST_METHOD', 'GET')
        if method == 'GET':
            content_type = 'text/html; charset=utf-8'
            query = urllib.parse.parse_qs(environ.get('QUERY_STRING', ''))
            if query.get('auth') == ['return']:
                raw, session = finish_login(store, session, query.get('state', [''])[0])
                extra.extend([('Set-Cookie', cookie_value(raw, SESSION_SECONDS)), ('Location', PUBLIC_URL)])
                status, body = 303, ''
            else:
                if not session:
                    store.rate_limit('session:' + digest(environ.get('REMOTE_ADDR', 'unknown')), 120)
                    raw, session = store.new_session()
                    extra.append(('Set-Cookie', cookie_value(raw, 600)))
                body = page(session, nonce)
        elif method == 'POST':
            size = int(environ.get('CONTENT_LENGTH') or '0')
            if size <= 0 or size > 32768:
                raise AppError('Invalid request size.', 413)
            raw = environ['wsgi.input'].read(size).decode('utf-8')
            media = environ.get('CONTENT_TYPE', '').split(';')[0]
            if media == 'application/json':
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise AppError('Invalid request.')
            else:
                raise AppError('Unsupported content type.', 415)
            if data.get('action') in ('shuffle_apply', 'shuffle_continue'):
                shuffle_entry = dict(action=data['action'], stage='authorize')
                shuffle_log.warning('shuffle %s', json.dumps(shuffle_entry))
            csrf_check(environ, session, data)
            action = data.get('action')
            if action == 'login':
                if session['account']:
                    raise AppError('Sign out before changing accounts.')
                location = start_login(store, session, environ)
                body = json.dumps({'auth_url': location})
            elif action == 'logout':
                store.remove(session)
                body = json.dumps({'message': 'Signed out.'})
                extra.append(('Set-Cookie', cookie_value('', 0)))
            else:
                user, token = member(session)
                remember_member(store, user)
                if action == 'catalogue':
                    people, warning = discover_people(store, session, user)
                    result = catalogue(store, session, token)
                    result.update(can_copy=bool(user.get("server_owner") and ENABLE_SYNC), people=people, people_warning=warning)
                elif action in ('shuffle_preview', 'shuffle_apply', 'shuffle_continue'):
                    shuffle_entry = None
                    result = shuffle_action(store, session, token, data)
                elif action in ('copy_preview', 'copy_apply'):
                    result = direct_copy(store, session, user, token, data)
                elif action == 'share':
                    result = publish(store, session, token, data.get('playlist'), data.get('recipients'))
                elif action in ('unshare', 'preview'):
                    sid = data.get('share')
                    if not isinstance(sid, str) or len(sid) > 100:
                        raise AppError('Invalid share selection.')
                    result = unpublish(store, session, sid) if action == 'unshare' else preview_pull(store, session, token, sid)
                elif action == 'sync':
                    if not isinstance(data.get('ticket'), str):
                        raise AppError('Preview a shared playlist first.')
                    result = sync_pull(store, session, token, data['ticket'], data.get('confirm_delete'))
                else:
                    raise AppError('Unknown action. The old administrator endpoints are disabled.', 404)
                body = json.dumps(result)
        else:
            raise AppError('Method not allowed.', 405)
    except Exception as exc:
        status = exc.status if isinstance(exc, AppError) else (502 if isinstance(exc, PlexError) else 500)
        if shuffle_entry:
            shuffle_log.warning('shuffle %s', json.dumps(dict(shuffle_entry, status=status)))
        message = str(exc) if isinstance(exc, (AppError, PlexError)) else 'Unable to complete the request. Check configuration and server connectivity.'
        if content_type.startswith('text/html'):
            body = '<!doctype html><html lang="en"><title>Plex Playlist Manager</title><h1>Unable to continue</h1><p>%s</p><a href="%s">Return to sign in</a></html>' % (html.escape(message), html.escape(PUBLIC_URL, quote=True))
        else:
            body = json.dumps({'error': message})
    finally:
        if store:
            store.db.close()
    payload = body.encode('utf-8')
    reasons = {200:'OK',303:'See Other',400:'Bad Request',401:'Unauthorized',403:'Forbidden',404:'Not Found',405:'Method Not Allowed',409:'Conflict',413:'Payload Too Large',415:'Unsupported Media Type',429:'Too Many Requests',500:'Internal Server Error',502:'Bad Gateway',503:'Service Unavailable'}
    headers = [('Content-Type', content_type), ('Content-Length', str(len(payload))), ('Cache-Control', 'no-store'),
               ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'), ('X-Frame-Options', 'DENY'),
               ('Content-Security-Policy', "default-src 'none'; script-src 'nonce-%s'; style-src 'unsafe-inline'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'" % nonce)]
    start_response('%s %s' % (status, reasons.get(status, 'Error')), headers + extra)
    return [payload]
