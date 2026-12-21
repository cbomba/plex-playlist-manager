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
            result=app.write_copy(share,keys,'100',old,'UPDATE','recipient')
            self.assertEqual(result['status'],'UPDATED')
            self.assertEqual(app.keys_of(self.items),keys)

    def test_incomplete_or_inconsistent_pages(self):
        item='<Track ratingKey="7" playlistItemID="1"/>'
        for attrs in ['size="2"', 'offset="1"', 'totalSize="1"', 'leafCount="1"','']:
            first=('<MediaContainer '+attrs+'>'+item+'</MediaContainer>').encode()
            for last in [b'<MediaContainer/>',first]:
                with patch.object(app,'request',side_effect=[first,last]),self.assertRaises(app.PlexError):
                    app.read_target_items('100','recipient',2)
