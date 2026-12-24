import json
import random
import unittest
from unittest.mock import patch
from test_pages import Pages as _Pages
from test_community import app


class Resume(unittest.TestCase):
    setUpBase = _Pages.setUp
    tracks = _Pages.tracks
    read = _Pages.read
    ids = _Pages.ids

    def setUp(self):
        self.setUpBase()
        self.totals = True
        self.items = self.tracks([str(i % 70) for i in range(213)])
        self.original = self.ids()
        self.now = 1000
        self.calls = 0
        self.fail_at = None
        self.expected = self.original[:]
        random.Random(22).shuffle(self.expected)
        for mock in [patch.object(app, 'request', side_effect=self.send),
                     patch.object(app, 'owned_playlist', return_value={'tracks':213}),
                     patch.object(app.secrets, 'SystemRandom',return_value=random.Random(22)),
                     patch.object(app.time,'time',side_effect=lambda:self.now),
                     patch.object(app.time,'sleep')]:
            mock.start()
            self.addCleanup(mock.stop)

    def send(self,url,token,accept=None,method='GET',write=False):
        if method=='PUT':
            self.calls += 1
            if self.calls == self.fail_at:
                app.trace_response(method,'/private',503)
                raise app.PlexError('HTTP 503')
        return self.read(url,token,accept,method,write)

    def action(self,action,**kw):
        return app.shuffle_action(self.store,self.user,'secret-token',
            dict(action='shuffle_'+action, playlist='100', **kw))

    def apply(self,plan):
        return self.action('apply',ticket=plan['ticket'],confirmed=True)

    def test_expired_first_batch_and_legacy_resume(self):
        with self.assertLogs('playlist.shuffle') as logs:
            first=self.action('preview',method='random')
            self.assertEqual(self.apply(first)['remaining'],89)
            with self.assertRaises(app.AppError):
                self.action('preview',method='resume')
            self.now+=121
            with self.assertRaises(app.AppError):
                self.action('continue',ticket=first['ticket'])
            row=self.store.db.execute('SELECT body FROM shuffle_state').fetchone()
            state=json.loads(row[0])
            for field in ('operation','batch'):
                del state['job'][field]
            with self.store.db:
                self.store.db.execute('UPDATE shuffle_state SET body=?',(json.dumps(state),))
            preview=self.action('preview',method='resume')
            self.assertTrue(preview['checkpoint'])
            self.assertIn('expired',preview['interruption'])
            self.assertEqual(preview['moves'],89)
            with self.assertRaises(app.AppError):
                self.action('apply',ticket=preview['ticket'])
            self.assertEqual(self.calls,100)
            self.assertTrue(self.apply(preview)['done'])
            self.assertEqual(self.ids(),self.expected)
            undo=self.action('preview',method='undo')
            result=self.apply(undo)
            while not result['done']:
                result=self.action('continue',ticket=undo['ticket'])
            self.assertEqual(self.ids(),self.original)
        output=str(logs.output)
        for term in ('awaiting_continue','expired','complete','"batch": 2'):
            self.assertIn(term,output)
        for term in ('secret-token',first['ticket'],self.user['id']):
            self.assertNotIn(term,output)

    def test_partial_batch_and_stale_preview(self):
        self.fail_at=12
        with self.assertLogs('playlist.shuffle') as logs, self.assertRaises(app.AppError):
            self.apply(self.action('preview',method='random'))
        event=json.loads(logs.records[-1].getMessage()[8:])
        self.assertEqual((event['stage'],event['acknowledged'],event['http']),('move',11,503))
        preview=self.action('preview',method='resume')
        self.assertFalse(preview['checkpoint'])
        self.assertIn('error',preview['interruption'])
        self.items.reverse()
        with self.assertRaises(app.AppError):
            self.apply(preview)
        self.assertEqual(self.calls,12)
        self.items[-1].set('ratingKey','99999')
        with self.assertRaises(app.AppError):
            self.action('preview',method='resume')

    def test_missing_job(self):
        with self.assertRaises(app.AppError):
            self.action('preview',method='resume')
        self.assertFalse(self.calls)

del _Pages
