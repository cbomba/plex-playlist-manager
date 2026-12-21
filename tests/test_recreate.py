import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import test_community as tc

app = tc.app
original_request = app.request


class Recreate(unittest.TestCase):
    tracks = tc.CommunityTests.tracks

    def setUp(self):
        tc.CommunityTests.setUp(self)
        self.keys = [str(i % 91 + 1) for i in range(213)]
        self.source = self.tracks(self.keys)
        self.target = '200'
        self.items = self.tracks(list(reversed(self.keys)) + ['7']*11)
        self.flags = {}
        self.events = []
        self.failure = None
        self.start_patch('request', side_effect=self.plex)
        self.start_patch('recipient_token', return_value='recipient')

    def start_patch(self, name, **kw):
        mock = patch.object(app, name, **kw)
        self.addCleanup(mock.stop)
        mock.start()

    def plex(self, url, token, accept=None, method='GET', write=False):
        parsed = urlsplit(url)
        path = parsed.path
        query = parse_qs(parsed.query)
        start = int(query.get('X-Plex-Container-Start',['0'])[0])
        self.events.append((method,path,start))
        if method != 'GET':
            self.assertEqual(token,'recipient')
            self.assertTrue(write)
            self.writes.append((method,path))
            if method == 'DELETE':
                self.assertEqual(path,'/playlists/200')
                self.assertFalse(query)
                if self.failure == 'delete':
                    raise app.PlexError('HTTP 403')
                if self.failure != 'still-present':
                    self.target = None
                    self.items = []
                return b''
            if method == 'POST':
                self.assertIsNone(self.target)
                self.assertEqual(query['title'],['Concert'])
                if self.failure == 'create':
                    raise app.PlexError('HTTP 500')
                self.target = '300'
            else:
                self.assertEqual((method,path),('PUT','/playlists/300/items'))
            batch = query['uri'][0].rsplit('/',1)[-1].split(',')
            self.assertLessEqual(len(batch),100)
            self.items.extend(self.tracks(batch))
            return b'<MediaContainer><Playlist ratingKey="300"/></MediaContainer>'
        if token=='owner':
            rows = self.source if path=='/playlists/100/items' else [
                app.ET.Element('Playlist',ratingKey='100',playlistType='audio',
                               title='Concert',leafCount=str(len(self.source)))]
        elif path=='/playlists':
            self.assertEqual(query['type'],['15'])
            rows = []
            if self.target:
                row = app.ET.Element('Playlist',ratingKey=self.target,title='Concert',
                                     playlistType='audio',leafCount=str(len(self.items)),owned='1')
                row.attrib.update(self.flags)
                if self.target=='300' and self.failure=='wrong-owner':
                    row.set('ownerID','9')
                rows.append(row)
                if self.failure=='ambiguous':
                    rows.append(app.ET.Element('Playlist',ratingKey='201',title='Concert',playlistType='audio'))
            elif self.failure=='unreadable':
                raise app.PlexError('HTTP 503')
        elif path.startswith('/library/metadata/'):
            rows = self.tracks(path.split('/')[-1].split(','))
        else:
            self.assertEqual(path,'/playlists/'+self.target+'/items')
            rows = self.items[:]
            if self.target=='300' and self.failure=='wrong-order':
                rows[-1],rows[-2] = rows[-2],rows[-1]
        page = rows[start:start+200]
        root = app.ET.Element('MediaContainer',totalSize=str(len(rows)),offset=str(start),size=str(len(page)))
        root.extend(page)
        return app.ET.tostring(root)

    def run_copy(self, plan=None, confirm=True):
        data = dict(action='copy_preview',playlist='100',recipient='2')
        if plan:
            data.update(action='copy_apply',ticket=plan['ticket'],confirmed=True,confirm_delete=confirm)
        return app.direct_copy(self.store,self.user,dict(id='1',server_owner=True),'owner',data)

    def test_replace_224_with_213_and_duplicates(self):
        plan = self.run_copy()
        self.assertIn('213',plan['detail'])
        self.assertIn('224',plan['detail'])
        self.assertTrue(plan['delete_required'])
        self.assertFalse(self.writes)
        self.assertEqual(self.run_copy(plan)['status'],'Synchronized')
        self.assertEqual(self.writes,[('DELETE','/playlists/200'),('POST','/playlists'),
                                    ('PUT','/playlists/300/items'),('PUT','/playlists/300/items')])
        i = self.events.index(('DELETE','/playlists/200',0))
        self.assertEqual(self.events[i+1],('GET','/playlists',0))
        for key in ['100','200','300']:
            self.assertIn(('GET','/playlists/'+key+'/items',200),self.events)
        self.assertEqual(app.keys_of(self.items),self.keys)

    def test_confirm_required(self):
        with self.assertRaises(app.AppError):
            self.run_copy(self.run_copy(),False)
        self.assertFalse(self.writes)

    def test_unowned_shared_and_source_rejected(self):
        for flags in [dict(owned='0'),dict(shared='1'),dict(ownerID='3'),dict(allowEdit='0'),
                      dict(ratingKey='100'),dict(smart='1')]:
            self.flags = flags
            with self.assertRaises(app.AppError):
                self.run_copy()
        self.assertFalse(self.writes)

    def test_ambiguous_after_preview(self):
        plan = self.run_copy()
        self.failure = 'ambiguous'
        with self.assertRaises(app.AppError):
            self.run_copy(plan)
        self.assertFalse(self.writes)

    def test_deletion_must_be_verified(self):
        for mode in ['delete','still-present','unreadable']:
            self.failure = mode
            self.writes.clear()
            result = self.run_copy(self.run_copy())
            self.assertEqual(result['status'],'Verification Failed')
            self.assertEqual(self.writes,[('DELETE','/playlists/200')])

    def test_creation_failure_after_delete(self):
        self.failure = 'create'
        result = self.run_copy(self.run_copy())
        self.assertIn('Original deleted',result['detail'])
        self.assertEqual(self.writes,[('DELETE','/playlists/200'),('POST','/playlists')])

    def test_order_mismatch_on_second_page(self):
        self.failure = 'wrong-order'
        result = self.run_copy(self.run_copy())
        self.assertEqual(result['status'],'Verification Failed')
        self.assertIn('212',result['detail'])

    def test_invalid_new_owner_blocks_append(self):
        self.failure = 'wrong-owner'
        result = self.run_copy(self.run_copy())
        self.assertEqual(result['status'],'Verification Failed')
        self.assertEqual(len(self.writes),2)

    def test_create_1001_and_noop(self):
        self.target = None
        self.items = []
        self.keys = [str(i%45) for i in range(1001)]
        self.source = self.tracks(self.keys)
        plan = self.run_copy()
        self.assertEqual(plan['status'],'Not Copied')
        self.assertEqual(self.run_copy(plan)['status'],'Copied')
        self.assertEqual(app.keys_of(self.items),self.keys)
        self.assertEqual(self.run_copy()['status'],'Synchronized')
        self.assertEqual(len(self.writes),11)

    def test_delete_allowlist(self):
        marker = app.sync_trace.set(dict(stage='delete',target='200',responses=[]))
        self.addCleanup(app.sync_trace.reset,marker)
        with patch.object(app.urllib.request,'build_opener') as opener:
            for path in ['/playlists/100','/playlists/200/items/1','/playlists/200?x=1','/playlists']:
                with self.assertRaises(app.PlexError):
                    original_request(app.PLEX_URL+path,'recipient',method='DELETE',write=True)
            opener.assert_not_called()
            original_request(app.PLEX_URL+'/playlists/200','recipient',method='DELETE',write=True)
            opener.assert_called_once()

    def test_pull_requires_explicit_confirmation(self):
        with patch.object(app,'pull_state',return_value=(
                dict(id='shared-1',title='Concert',name='Publisher',source='100',revision='1'),
                self.keys,'200',self.items,'UPDATE')):
            plan = app.preview_pull(self.store,self.other,'recipient','shared-1')
            with self.assertRaises(app.AppError):
                app.sync_pull(self.store,self.other,'recipient',plan['ticket'])
        self.assertFalse(self.writes)

    def test_pre_upgrade_ticket_rejected(self):
        with patch.object(app,'VERSION','0.3.4'):
            plan = self.run_copy()
        with self.assertRaises(app.AppError):
            self.run_copy(plan)
        self.assertFalse(self.writes)
