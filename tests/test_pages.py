import random
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
import test_community as tc

app = tc.app


class Pages(unittest.TestCase):
    setUp = tc.CommunityTests.setUp
    tracks = tc.CommunityTests.tracks

    def read(self, url, token, accept=None, method='GET', write=False):
        path = urlsplit(url)
        query = parse_qs(path.query)
        if method == 'PUT':
            self.assertTrue(write)
            if path.path.endswith('/move'):
                ids = self.ids()
                entry = path.path.split('/')[-2]
                item = self.items.pop(ids.index(entry))
                after = query.get('after')
                self.items.insert(self.ids().index(after[0])+1 if after else 0, item)
                return b''
            keys = query['uri'][0].split('/')[-1].split(',')
            self.items.extend(self.tracks(keys))
            return b''
        if method == 'DELETE':
            self.items.pop(self.ids().index(path.path.split('/')[-1]))
            return b''
        self.assertEqual(method, 'GET')
        start = int(query['X-Plex-Container-Start'][0])
        limit = min(150, int(query['X-Plex-Container-Size'][0]))
        batch = self.items[start:start+limit]
        root = app.ET.Element('MediaContainer', offset=str(start), size=str(len(batch)))
        if self.totals:
            root.set('totalSize', str(len(self.items)))
            root.set('leafCount', str(len(self.items)))
        root.extend(batch)
        return app.ET.tostring(root)

    def ids(self):
        return [i.get('playlistItemID') for i in self.items]

    def test_full_shuffle_and_undo(self):
        for n in [149,150,151,213,300,1001]:
            for method in ['balanced','random']:
                with self.subTest(n=n,method=method):
                    self.totals = method == 'random'
                    self.items = self.tracks([str(i%55) for i in range(n)])
                    for i,item in enumerate(self.items):
                        item.set('grandparentTitle',str(i//80))
                        item.set('parentTitle',str(i//20))
                    original = self.ids()
                    def run(action, **fields):
                        return app.shuffle_action(self.store,self.user,'mine',
                            dict(action='shuffle_'+action,playlist='100',**fields))
                    with patch.object(app,'request',side_effect=self.read), patch.object(
                            app,'owned_playlist',return_value={'tracks':n}), patch.object(
                            app.secrets,'SystemRandom',return_value=random.Random(44)):
                        for choice in [method,'undo']:
                            plan = run('preview',method=choice)
                            self.assertEqual((n,n,n,25),(plan['count'],plan['retrieved'],plan['included'],len(plan['proposed'])))
                            if choice != 'undo':
                                self.assertEqual(original,self.ids())
                            args = dict(ticket=plan['ticket'],confirmed=True)
                            result = run('apply',**args)
                            remaining = plan['moves']
                            while not result['done']:
                                self.assertLess(result['remaining'],remaining)
                                remaining = result['remaining']
                                result = run('continue',**args)
                            self.assertEqual(result['verified'],n)
                            self.assertCountEqual(original,self.ids())
                            if n>150 and choice!='undo':
                                self.assertNotEqual(original[150:],self.ids()[150:])
                        self.assertEqual(original,self.ids())

    def test_sync_difference_only_on_last_page(self):
        self.totals=False
        keys=[str(i%200) for i in range(1001)]
        self.items=self.tracks(keys[:-2]+keys[-2:][::-1])
        share=dict(title='Music',source='99')
        listing=[dict(title='Music',ratingKey='100',tracks=len(keys),smart=False)]
        with patch.object(app,'request',side_effect=self.read),patch.object(app,'get_playlists',return_value=listing):
            old=app.read_target_items('100','recipient',len(keys))
            self.assertNotEqual(app.keys_of(old),keys)
            result=app.write_copy(share,keys,'100',old,'UPDATE','recipient',self.store,'2')
            self.assertEqual(result['status'],'UPDATED')
            self.assertEqual(app.keys_of(self.items),keys)

    def test_incomplete_or_inconsistent_pages(self):
        item='<Track ratingKey="7" playlistItemID="1"/>'
        for attrs in ['size="2"', 'offset="1"', 'totalSize="1"', 'leafCount="1"','']:
            first=('<MediaContainer '+attrs+'>'+item+'</MediaContainer>').encode()
            for last in [b'<MediaContainer/>',first]:
                with patch.object(app,'request',side_effect=[first,last]),self.assertRaises(app.PlexError):
                    app.read_target_items('100','recipient',2)

    def run_update(self, before, keys, transport=None):
        self.items = self.tracks(before)
        self.totals = True
        def send(url, token, accept=None, method='GET', write=False):
            self.assertEqual(token, 'recipient')
            self.assertTrue(urlsplit(url).path.startswith('/playlists/100/items'))
            self.writes.append((method, url))
            return (transport or self.read)(url, token, accept, method, write)
        listing = [dict(title='Music', ratingKey='100', tracks=len(keys), smart=False)]
        with patch.object(app,'request',side_effect=send), patch.object(
                app,'get_playlists',return_value=listing), self.assertLogs('playlist.sync') as log:
            old = app.read_target_items('100','recipient',len(before))
            result = app.write_copy(dict(title='Music',source='99'),keys,'100',old,
                                    'UPDATE','recipient',self.store,'2')
        self.assertNotIn('recipient', log.output[0])
        return result['status'], app.json.loads(log.records[0].getMessage()[5:])

    def test_shrink_224_to_213_without_readding(self):
        before = [str(i%199) for i in range(224)]
        keys = before[:213][::-1]
        status, trace = self.run_update(before, keys)
        self.assertEqual(status,'UPDATED')
        self.assertEqual(app.keys_of(self.items),keys)
        self.assertEqual((224,213,213,11,0),tuple(trace[k] for k in
                         ('before','source_count','after','removed','submitted')))
        self.assertFalse(any('uri=' in url for method,url in self.writes))
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM sync_recovery').fetchone()[0],0)

    def test_add_213_in_order_across_batches(self):
        keys = list(map(str,range(213)))
        status, trace = self.run_update(['999']*151,keys)
        self.assertEqual(status,'UPDATED')
        self.assertEqual(app.keys_of(self.items),keys)
        self.assertEqual([100,100,13],[len(parse_qs(urlsplit(url).query)['uri'][0].split('/')[-1].split(','))
                                       for method,url in self.writes if 'uri=' in url])

    def test_silent_skip_preserves_original(self):
        def skip(url,token,accept,method,write):
            if method=='PUT':
                return b'<MediaContainer/>'
            return self.read(url,token,accept,method,write)
        status, trace = self.run_update(['7','8'],['7','7'],skip)
        self.assertEqual(status,'CHECK REQUIRED')
        self.assertEqual(trace['first_mismatch'],2)
        self.assertEqual(trace['append_mismatch'],3)
        self.assertEqual(app.keys_of(self.items),['7','8'])

    def test_partial_delete_recovery(self):
        def fail(url,token,accept,method,write):
            if method=='DELETE' and len(self.items)==2:
                app.trace_response(method,urlsplit(url).path,403)
                raise app.PlexError('Plex returned HTTP 403.')
            return self.read(url,token,accept,method,write)
        status, trace = self.run_update(['1','2','3'],['1'],fail)
        self.assertEqual(status,'CHECK REQUIRED')
        self.assertEqual((1,2,403),(trace['removed'],trace['after'],trace['responses'][0][-1]))
        row = self.store.db.execute('SELECT * FROM sync_recovery WHERE id=?',(trace['operation'],)).fetchone()
        self.assertEqual([k for i,k in app.json.loads(row['original'])],['1','2','3'])
        self.assertEqual(row['recipient'],'2')

    def test_http_status_excludes_query_and_headers(self):
        trace = {'responses':[]}
        marker = app.sync_trace.set(trace)
        self.addCleanup(app.sync_trace.reset,marker)
        url = app.PLEX_URL+'/playlists/100/items?uri=private'
        with patch.object(app.urllib.request,'build_opener') as opener:
            opener.return_value.open.side_effect = app.urllib.error.HTTPError(url,414,'private',{},None)
            with self.assertRaisesRegex(app.PlexError,'414'):
                app.request(url,'secret',method='PUT',write=True)
        self.assertEqual(trace['responses'],[('PUT','/playlists/100/items',414)])

    def test_99_moves_11_deletes_and_partial_retry(self):
        # 99 disjoint inversions, with 11 unwanted entries interleaved.
        keys = list(map(str,range(213)))
        before = keys[:]
        for i in range(0,198,2):
            before[i:i+2] = before[i:i+2][::-1]
        for i in range(11):
            before.insert(i*19,str(900+i))
        def skip_move(url,token,accept,method,write):
            if urlsplit(url).path.endswith('/move'):
                entry = urlsplit(url).path.split('/')[-2]
                if self.items[self.ids().index(entry)].get('ratingKey') == '130':
                    return b'<MediaContainer/>'
            return self.read(url,token,accept,method,write)
        status, trace = self.run_update(before,keys,skip_move)
        self.assertEqual(status,'CHECK REQUIRED')
        self.assertEqual((trace['moved']-trace['repair_moves'],trace['removed'],trace['first_mismatch']),(99,11,131))
        self.assertEqual(trace['repair_moves'],1)
        partial = app.keys_of(self.items)
        self.assertEqual(len(partial),213)
        self.writes.clear()
        status, trace = self.run_update(partial,keys)
        self.assertEqual((status,trace['submitted'],trace['removed'],trace['moved']),('UPDATED',0,0,1))
        self.assertEqual(app.keys_of(self.items),keys)
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM sync_recovery').fetchone()[0],1)

    def test_correct_single_acknowledged_noop_after_mixed_update(self):
        before = [str(i%101) for i in range(231)]
        keys = before[15:][::-1]+['777','888','777']
        skipped = []
        def once(url,token,accept,method,write):
            if urlsplit(url).path.endswith('/move') and not skipped:
                skipped.append(url)
                return b'<MediaContainer/>'
            return self.read(url,token,accept,method,write)
        status, trace = self.run_update(before,keys,once)
        self.assertEqual(status,'UPDATED')
        self.assertEqual((trace['submitted'],trace['removed']),(3,15))
        self.assertGreater(trace['repair_moves'],0)
        self.assertEqual(app.keys_of(self.items),keys)

    def test_changed_identity_blocks_repair(self):
        def replace(url,token,accept,method,write):
            if method=='PUT':
                self.items[0].set('playlistItemID','999999')
                return b''
            return self.read(url,token,accept,method,write)
        status, trace = self.run_update(['1','2'],['2','1'],replace)
        self.assertEqual(status,'CHECK REQUIRED')
        self.assertEqual(sum(m=='PUT' for m,u in self.writes),1)
        self.assertEqual(trace['repair_moves'],0)

    def test_mixed_plans_with_interleaved_surplus(self):
        rng = random.Random(741)
        for n in [12, 201, 224, 401]:
            for _ in range(5):
                before = [str(rng.randrange(n//2)) for i in range(n)]
                keys = rng.sample(before, n-5)+['9001','9001']
                rng.shuffle(keys)
                status, trace = self.run_update(before,keys)
                self.assertEqual((status,trace['repair_moves']),('UPDATED',0))
                self.assertEqual(app.keys_of(self.items),keys)

    def test_transient_stale_read_does_not_trigger_move(self):
        def stale(url,token,accept,method,write):
            if method=='GET' and len(self.writes)==3:
                self.items.reverse()
                try:
                    return self.read(url,token,accept,method,write)
                finally:
                    self.items.reverse()
            return self.read(url,token,accept,method,write)
        status, trace = self.run_update(['1','2'],['2','1'],stale)
        self.assertEqual((status,trace['initial_mismatch'],trace['repair_moves']),('UPDATED',1,0))
