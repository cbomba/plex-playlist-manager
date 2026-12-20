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
