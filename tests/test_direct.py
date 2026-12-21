import unittest
from unittest.mock import patch
import test_community as tc
app = tc.app


class Direct(unittest.TestCase):
    setUp = tc.CommunityTests.setUp
    tracks = tc.CommunityTests.tracks
    request = tc.CommunityTests.request
    collection = tc.CommunityTests.collection
    transport = tc.CommunityTests.transport
    catalogue = tc.CommunityTests.catalogue

    def run_copy(self, ticket=None, owner=True, confirm_delete=True):
        data = dict(action='copy_preview', playlist='100', recipient='2')
        if ticket:
            data.update(action='copy_apply', ticket=ticket, confirmed=True, confirm_delete=confirm_delete)
        with self.transport(), patch.object(app, 'recipient_token', return_value='recipient'), \
                patch.object(app, 'playlist_keys', side_effect=lambda k,t,expected=None:
                    self.keys[:] if t=='owner' else app.keys_of(self.items)):
            return app.direct_copy(self.store,self.user,dict(id='1',server_owner=owner),'owner',data)

    def test_create_repeat_reorder(self):
        plan = self.run_copy()
        self.assertEqual(plan['status'],'Not Copied')
        self.assertFalse(self.writes)
        self.assertEqual(self.run_copy(plan['ticket'])['status'],'Copied')
        self.assertEqual(self.run_copy()['status'],'Synchronized')
        self.keys[:] = ['10','10','20']
        plan = self.run_copy()
        self.assertEqual(plan['status'],'Out of Sync')
        self.assertEqual(self.run_copy(plan['ticket'])['status'],'Synchronized')
        self.assertEqual(app.keys_of(self.items),self.keys)
        self.assertEqual([m for m,u,t in self.writes].count('POST'),2)
        self.assertTrue(all(t=='recipient' and '/100/' not in u for m,u,t in self.writes))

    def test_missing_after_post(self):
        self.catalogue=lambda token:self.playlists if token=='owner' else []
        self.assertEqual(self.run_copy(self.run_copy()['ticket'])['status'],'Verification Failed')

    def test_stale_order_and_unauthorized(self):
        ticket=self.run_copy()['ticket']
        self.keys[:]=['20','10','10']
        with self.assertRaises(app.AppError):self.run_copy(ticket)
        with self.assertRaises(app.AppError):self.run_copy(owner=False)
        self.assertFalse(self.writes)

    def test_shared_server(self):
        xml=b'<MediaContainer><SharedServer userID="2" accessToken="recipient"><Section type="artist" shared="1"/></SharedServer></MediaContainer>'
        with patch.object(app,'request',return_value=xml):
            self.assertEqual(app.recipient_token(self.user,'owner','2'),'recipient')
            with self.assertRaises(app.AppError):app.recipient_token(self.user,'recipient','2')

    def test_home(self):
        for uid in ['2','9']:
            with patch.object(app,'request',side_effect=[b'<MediaContainer/>',b'{"users":[{"id":2}]}',b'<user authenticationToken="home"/>']) as req, patch.object(app,'identity',return_value=({'id':uid},'recipient')):
                if uid=='2':
                    self.assertEqual(app.recipient_token(self.user,'owner','2'),'recipient')
                else:
                    with self.assertRaises(app.AppError):app.recipient_token(self.user,'owner','2')
                self.assertEqual(req.call_args.args[0],'https://plex.tv/api/home/users/2/switch')
                self.assertEqual(req.call_args.kwargs['method'],'POST')

    def test_native_share(self):
        xml=b'<MediaContainer><Playlist playlistType="audio" ratingKey="100" shared="1"/><Playlist playlistType="audio" ratingKey="200" owned="0"/></MediaContainer>'
        with patch.object(app,'request',return_value=xml):
            self.assertEqual(app.get_playlists('recipient'),[])
