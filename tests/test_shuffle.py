import unittest, random, itertools
from unittest.mock import patch
import test_community as tc
app=tc.app

class Shuffle(unittest.TestCase):
    setUp=tc.CommunityTests.setUp
    tracks=tc.CommunityTests.tracks

    def test_balancing(self):
        for counts in [[],[1],[100],[30,5,2],[10,10,10],[5000,3000,2000]]:
            items=self.tracks(['1']*sum(counts))
            for i,a in zip(items,itertools.chain.from_iterable([str(n)]*c for n,c in enumerate(counts))):
                i.set('grandparentTitle',a)
                i.set('parentTitle','one')
            result=app.balanced(items,random.Random(3))
            self.assertCountEqual(items,result)
            self.assertEqual(sum(a.get('grandparentTitle')==b.get('grandparentTitle') for a,b in zip(result,result[1:])),max(0,2*max(counts or [0])-sum(counts)-1))
        for i in items[:100]:
            i.set('grandparentTitle','solo')
            i.set('parentTitle',str(int(i.get('playlistItemID'))%2))
        out=app.balanced(items[:100],random.Random(2))
        self.assertTrue(all(a.get('parentTitle')!=b.get('parentTitle') for a,b in zip(out,out[1:])))

    def test_minimum_moves(self):
        for target in itertools.permutations('123456'):
            current=list('123456')
            steps=app.moves(current,target)
            for k,a in steps:
                current.remove(k)
                current.insert(current.index(a)+1 if a else 0,k)
            self.assertEqual(tuple(current),target)
            longest=max(n for n in range(7) if any(sorted(c)==list(c) for c in itertools.combinations(target,n)))
            self.assertEqual(len(steps),6-longest)

    def exercise(self,fail=False):
        items=self.tracks(['1','1','2']*100)
        original=items[:]
        calls=[]
        def move(url,token,*args,**kw):
            self.assertEqual(kw,dict(method='PUT',write=True))
            calls.append(url)
            if fail and len(calls)==3:raise app.PlexError('unsupported')
            path,_,anchor=url.partition('?after=')
            ids=[i.get('playlistItemID') for i in items]
            item=items.pop(ids.index(path.split('/')[-2]))
            ids.remove(item.get('playlistItemID'))
            items.insert(ids.index(anchor)+1 if anchor else 0,item)
        def run(action,**fields):
            return app.shuffle_action(self.store,self.user,'mine',dict(action='shuffle_'+action,playlist='100',**fields))
        with patch.object(app,'get_playlists',return_value=[dict(self.playlists[0],tracks=len(items))]),patch.object(app,'collection',side_effect=lambda *a:items[:]),patch.object(app,'request',side_effect=move):
            plan=run('preview',method='random')
            self.assertEqual(len(plan['current']),25)
            self.assertFalse(calls)
            with self.assertRaises(app.AppError):run('apply',ticket=plan['ticket'])
            items.reverse()
            with self.assertRaises(app.AppError):run('apply',ticket=plan['ticket'],confirmed=True)
            items.reverse()
            self.assertFalse(calls)
            for method in ['balanced','undo']:
                plan=run('preview',method=method)
                if fail and method=='balanced':
                    with self.assertRaisesRegex(app.AppError,'partial'):run('apply',ticket=plan['ticket'],confirmed=True)
                    continue
                result=run('apply',ticket=plan['ticket'],confirmed=True)
                while not result['done']:result=run('continue',ticket=plan['ticket'])
                self.assertCountEqual(original,items)
            self.assertEqual(items,original)

    def test_undo(self):self.exercise()
    def test_recover(self):self.exercise(True)

    def test_exclusions(self):
        for n,smart in [(0,False),(1,False),(2,True)]:
            with patch.object(app,'get_playlists',return_value=[dict(self.playlists[0],tracks=n,smart=smart)]),patch.object(app,'collection',return_value=self.tracks(['1']*n)),self.assertRaises(app.AppError):
                app.shuffle_action(self.store,self.user,'mine',dict(action='shuffle_preview',playlist='100',method='balanced'))

    def test_late_tail_change_and_confirmed_repair(self):
        items=self.tracks([str(i%75) for i in range(213)])
        original=items[:]
        def move(url,*args,**kw):
            path,_,anchor=url.partition('?after=')
            ids=lambda:[i.get('playlistItemID') for i in items]
            item=items.pop(ids().index(path.split('/')[-2]))
            items.insert(ids().index(anchor)+1 if anchor else 0,item)
        def run(action,**kw):
            return app.shuffle_action(self.store,self.user,'mine',
                dict(playlist='100',action='shuffle_'+action,**kw))
        def apply(plan):
            fields=dict(ticket=plan['ticket'],confirmed=True)
            result=run('apply',**fields)
            while not result['done']:
                result=run('continue',**fields)
            self.assertEqual(result['verified'],213)
        with patch.object(app,'owned_playlist',return_value={'tracks':213}), \
             patch.object(app,'collection',side_effect=lambda *a:items[:]), \
             patch.object(app,'request',side_effect=move) as writes, \
             patch.object(app.secrets,'SystemRandom',return_value=random.Random(42)):
            apply(run('preview',method='balanced'))
            target=items[:]
            items[-52:]=items[-52:][::-1]
            writes.reset_mock()
            plan=run('preview',method='check')
            writes.assert_not_called()
            self.assertEqual(plan['first_difference'],162)
            self.assertEqual(plan['tail_start'],189)
            self.assertEqual(len(plan['proposed_tail']),25)
            apply(plan)
            self.assertEqual(items,target)
            self.assertEqual(run('preview',method='check')['moves'],0)
            apply(run('preview',method='undo'))
            self.assertEqual(items,original)
            with self.assertRaises(app.AppError):
                run('preview',method='check')

    def test_second_read_rejects_tail_change(self):
        items=self.tracks(['1']*213)
        def move(url,*args,**kw):
            path,_,anchor=url.partition('?after=')
            ids=lambda:[i.get('playlistItemID') for i in items]
            item=items.pop(ids().index(path.split('/')[-2]))
            items.insert(ids().index(anchor)+1 if anchor else 0,item)
        def revert_tail(seconds):
            items[-2:]=items[-2:][::-1]
        def run(action,**kw):
            return app.shuffle_action(self.store,self.user,'mine',
                dict(playlist='100',action='shuffle_'+action,**kw))
        with patch.object(app,'owned_playlist',return_value={'tracks':213}), \
             patch.object(app,'collection',side_effect=lambda *a:items[:]), \
             patch.object(app,'request',side_effect=move), \
             patch.object(app.time,'sleep',side_effect=revert_tail):
            plan=run('preview',method='random')
            fields=dict(ticket=plan['ticket'],confirmed=True)
            with self.assertRaisesRegex(app.AppError,'track 212'):
                result=run('apply',**fields)
                while not result['done']:
                    result=run('continue',**fields)
            self.assertEqual(run('preview',method='check')['first_difference'],212)
