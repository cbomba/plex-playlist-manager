import ast
import io
import json
import os
import pathlib
import tempfile
import types
import unittest
from unittest.mock import patch

source=(pathlib.Path(__file__).resolve().parents[1]/'plex.wsgi').read_text()
ast.parse(source,feature_version=(3,9))
app=types.ModuleType('community')
exec(compile(source,'plex.wsgi','exec'),app.__dict__)

class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        for name,value in [('STATE_DIR',self.temp.name),('MACHINE','server-1'),('PUBLIC_URL','https://example.test/plex-playlists/'),('ENABLE_SYNC',True)]:
            mock=patch.object(app,name,value);mock.start();self.addCleanup(mock.stop)
        self.store=app.Store();self.addCleanup(self.store.db.close)
        self.raw,self.user=self.store.new_session('account-a',{'id':'1','name':'Alice'})
        self.raw2,self.other=self.store.new_session('account-b',{'id':'2','name':'Bob'})
        app.remember_member(self.store,{'id':'1','name':'Alice'})
        app.remember_member(self.store,{'id':'2','name':'Bob'})
        self.store.db.execute('INSERT INTO share_recipients VALUES (?,?)',('shared-1','2'));self.store.db.commit()
        self.playlists=[dict(ratingKey='100',title='Concert',smart=False,tracks=3)]
        self.keys=['10','20','10']
        self.target=None;self.items=[];self.writes=[];self.next=1000
        self.fail_delete=False;self.corrupt=False;self.hidden=False
        self.share_id='shared-1'
        with self.store.db:
            self.store.db.execute('INSERT INTO shares VALUES (?,?,?,?,?,?,?,?)',
                (self.share_id,'1','Alice','100','Concert',json.dumps(self.keys),'revision-1',int(app.time.time())))
    def tracks(self,keys):
        rows=[]
        for key in keys:
            self.next+=1
            rows.append(app.ET.Element('Track',ratingKey=key,playlistItemID=str(self.next)))
        return rows
    def catalogue(self,token):
        if token=='recipient':
            return [] if self.target is None else [dict(ratingKey=self.target,title='Concert',smart=False)]
        return self.playlists
    def collection(self,path,token,expected=None):
        self.assertEqual(token,'recipient')
        if path=='/playlists?type=15':
            return [app.ET.Element('Playlist',title=i['title'],ratingKey=i['ratingKey'],
                    smart=str(int(i['smart'])),playlistType='audio',leafCount=str(len(self.items)),
                    owned='1',ownerID='2') for i in self.catalogue(token)]
        if path.startswith('/library/metadata/'):
            return [] if self.hidden else self.tracks(path.rsplit('/',1)[-1].split(','))
        return list(self.items)
    def request(self,url,token=None,accept=None,method='GET',write=False):
        self.assertEqual(token,'recipient');self.assertTrue(write)
        self.writes.append((method,url,token))
        parsed=app.urllib.parse.urlsplit(url)
        if method=='DELETE':
            self.assertEqual(parsed.path,'/playlists/'+self.target)
            if self.fail_delete:raise app.PlexError('HTTP 503')
            self.target=None
            self.items=[]
            self.deleted=True
            return b''
        else:
            keys=app.urllib.parse.parse_qs(parsed.query)['uri'][0].rsplit('/',1)[-1].split(',')
            if self.corrupt:keys=keys[:-1]
            if method=='POST':
                self.assertIsNone(self.target)
                self.target='201' if getattr(self,'deleted',False) else '200'
            self.items.extend(self.tracks(keys))
        return ('<MediaContainer><Playlist ratingKey="%s"/></MediaContainer>'%self.target).encode()
    def transport(self):
        stack=app.contextlib.ExitStack()
        stack.enter_context(patch.object(app,'get_playlists',side_effect=self.catalogue))
        stack.enter_context(patch.object(app,'collection',side_effect=self.collection))
        stack.enter_context(patch.object(app,'request',side_effect=self.request))
        return stack
    def preview(self):
        return app.preview_pull(self.store,self.other,'recipient',self.share_id)
    def call(self,data=None,cookie=None,origin='https://example.test',method='POST',query=''):
        body=json.dumps(data or {}).encode()
        env={'REQUEST_METHOD':method,'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(body)),
             'wsgi.input':io.BytesIO(body),'HTTP_ORIGIN':origin,'REMOTE_ADDR':'127.0.0.1','QUERY_STRING':query}
        if cookie:env['HTTP_COOKIE']=app.COOKIE+'='+cookie
        captured=[]
        payload=b''.join(app.application(env,lambda s,h:captured.append((s,dict(h)))))
        return captured[0][0],captured[0][1],payload
    def test_anonymous_get_has_only_login(self):
        status,headers,body=self.call(method='GET')
        self.assertEqual(status,'200 OK');self.assertIn(b'Sign in with Plex',body)
        for value in [b'Concert',b'Alice',b'account-a']:self.assertNotIn(value,body)
        for flag in ['Secure','HttpOnly','SameSite=Lax','Path=/plex-playlists/']:self.assertIn(flag,headers['Set-Cookie'])
    def test_anonymous_actions_blocked(self):
        for action in ['catalogue','share','unshare','preview','sync']:
            status,_,body=self.call({'action':action})
            self.assertEqual(status,'403 Forbidden');self.assertNotIn(b'Concert',body)
    def test_csrf_and_origin(self):
        for csrf,origin in [('bad','https://example.test'),(self.user['csrf'],'https://evil.test')]:
            status,_,_=self.call({'action':'catalogue','csrf':csrf},self.raw,origin)
            self.assertEqual(status,'403 Forbidden')
    def test_revoked_account_blocks_all_data(self):
        with patch.object(app,'identity',side_effect=app.AppError('Access revoked',403)):
            status,_,body=self.call({'action':'catalogue','csrf':self.user['csrf']},self.raw)
        self.assertEqual(status,'403 Forbidden');self.assertNotIn(b'Concert',body)
    def test_user_mismatch_blocked(self):
        with patch.object(app,'identity',return_value=({'id':'9'},'recipient')):
            with self.assertRaises(app.AppError):app.member(self.user)
    def test_catalogue_only_own_and_published(self):
        with patch.object(app,'member',return_value=({'id':'2'},'recipient')),patch.object(app,'get_playlists',return_value=[]):
            status,_,body=self.call({'action':'catalogue','csrf':self.other['csrf']},self.raw2)
        self.assertEqual(status,'200 OK');data=json.loads(body)
        self.assertEqual(data['mine'],[]);self.assertEqual(data['shared'][0]['title'],'Concert')
        for value in [b'account-a',b'account-b',b'recipient']:self.assertNotIn(value,body)
    def test_legacy_action_blocked(self):
        with patch.object(app,'member',return_value=({'id':'2'},'recipient')):
            status,_,_=self.call({'action':'admin-sync','csrf':self.other['csrf'],'users':['1']},self.raw2)
        self.assertEqual(status,'404 Not Found')
    def test_logout_deletes_session(self):
        status,headers,_=self.call({'action':'logout','csrf':self.user['csrf']},self.raw)
        self.assertEqual(status,'200 OK');self.assertIsNone(self.store.session(self.raw));self.assertIn('Max-Age=0',headers['Set-Cookie'])
    def test_session_expiry(self):
        with self.store.db:self.store.db.execute('UPDATE sessions SET expires=0 WHERE id=?',(self.user['id'],))
        self.assertIsNone(self.store.session(self.raw))
    def test_publish_requires_ownership(self):
        with patch.object(app,'get_playlists',return_value=[]):
            with self.assertRaises(app.AppError):app.publish(self.store,self.other,'recipient','100',['1'])
    def test_share_snapshot_refresh_and_no_token(self):
        with patch.object(app,'get_playlists',return_value=self.playlists),patch.object(app,'playlist_keys',return_value=['30','40']):
            app.publish(self.store,self.user,'publisher','100',['2'])
        row=app.share_row(self.store,self.share_id)
        self.assertEqual(json.loads(row['tracks']),['30','40']);self.assertNotEqual(row['revision'],'revision-1')
        self.assertNotIn('publisher',json.dumps(row))
    def test_cannot_unshare_other_user(self):
        with self.assertRaises(app.AppError):app.unpublish(self.store,self.other,self.share_id)
        app.share_row(self.store,self.share_id)
    def test_unshare_invalidates_ticket(self):
        with self.transport():
            ticket=self.preview()['ticket'];app.unpublish(self.store,self.user,self.share_id)
            with self.assertRaises(app.AppError):app.sync_pull(self.store,self.other,'recipient',ticket)
        self.assertEqual(self.writes,[])
    def test_create_preserves_order_duplicates(self):
        with self.transport():
            result=app.sync_pull(self.store,self.other,'recipient',self.preview()['ticket'],confirm_delete=True)
        self.assertEqual(result['status'],'CREATED');self.assertEqual(app.keys_of(self.items),self.keys)
        self.assertEqual([w[0] for w in self.writes],['POST'])
    def test_update_recreates_destination(self):
        self.target='200';self.items=self.tracks(['40','30'])
        with self.transport():
            result=app.sync_pull(self.store,self.other,'recipient',self.preview()['ticket'],confirm_delete=True)
        self.assertEqual(result['status'],'UPDATED');self.assertEqual(app.keys_of(self.items),self.keys);self.assertEqual(self.target,'201')
    def test_noop_replay(self):
        with self.transport():
            ticket=self.preview()['ticket'];app.sync_pull(self.store,self.other,'recipient',ticket)
            count=len(self.writes);result=app.sync_pull(self.store,self.other,'recipient',ticket)
        self.assertEqual(result['status'],'UP TO DATE');self.assertEqual(len(self.writes),count)
    def test_stale_destination(self):
        with self.transport():
            ticket=self.preview()['ticket'];self.target='200';self.items=self.tracks(['40'])
            with self.assertRaises(app.AppError):app.sync_pull(self.store,self.other,'recipient',ticket)
        self.assertEqual(self.writes,[])
    def test_stale_share(self):
        with self.transport():
            ticket=self.preview()['ticket']
            with self.store.db:self.store.db.execute('UPDATE shares SET revision=?',('changed',))
            with self.assertRaises(app.AppError):app.sync_pull(self.store,self.other,'recipient',ticket)
        self.assertEqual(self.writes,[])
    def test_ticket_session_binding_tamper_expiry(self):
        with self.transport():ticket=self.preview()['ticket']
        for session,value in [(self.user,ticket),(self.other,ticket+'bad')]:
            with self.assertRaises(app.AppError):app.verify_ticket(self.store,session,value)
        with patch.object(app.time,'time',return_value=app.time.time()+601):
            with self.assertRaises(app.AppError):app.verify_ticket(self.store,self.other,ticket)
    def test_inaccessible_tracks(self):
        self.hidden=True
        with self.transport():
            with self.assertRaises(app.AppError):self.preview()
        self.assertEqual(self.writes,[])
    def test_incomplete_recreation_is_reported(self):
        self.target='200';self.items=self.tracks(['40']);self.corrupt=True
        with self.transport():result=app.sync_pull(self.store,self.other,'recipient',self.preview()['ticket'],confirm_delete=True)
        self.assertEqual(result['status'],'CHECK REQUIRED');self.assertIn('Original deleted',result['detail'])
        self.assertEqual([w[0] for w in self.writes],['DELETE','POST'])
    def test_delete_failure_partial(self):
        self.target='200';self.items=self.tracks(['40']);self.fail_delete=True
        with self.transport():result=app.sync_pull(self.store,self.other,'recipient',self.preview()['ticket'],confirm_delete=True)
        self.assertEqual(result['status'],'CHECK REQUIRED')
    def test_preview_only_mode(self):
        with self.transport(),patch.object(app,'ENABLE_SYNC',False):
            self.assertNotIn('ticket',self.preview())
            with self.assertRaises(app.AppError):app.sync_pull(self.store,self.other,'recipient','bad')
    def test_smart_destination_blocked(self):
        with patch.object(app,'destination_list',return_value=[app.ET.Element('Playlist',title='Concert',ratingKey='200',playlistType='audio',smart='1')]):
            with self.assertRaises(app.AppError):self.preview()
    def test_own_share_cannot_pull(self):
        with self.assertRaises(app.AppError):app.preview_pull(self.store,self.user,'publisher',self.share_id)
    def test_publisher_id_cannot_be_destination(self):
        self.target='100'
        with self.transport():
            with self.assertRaises(app.AppError):self.preview()
    def test_login_state_and_rotation(self):
        raw,pre=self.store.new_session()
        with patch.object(app,'request',return_value=b'{"id":42,"code":"pin-code"}'):
            url=app.start_login(self.store,pre,{'REMOTE_ADDR':'ip'})
        self.assertTrue(url.startswith('https://app.plex.tv/auth#?'))
        pre=self.store.session(raw)
        with self.assertRaises(app.AppError):app.finish_login(self.store,pre,'wrong-state')
        with patch.object(app,'request',return_value=b'{"authToken":"private-account-token"}'),patch.object(app,'identity',return_value=({'id':'3','name':'Charlie'},'server-token')):
            new,session=app.finish_login(self.store,pre,pre['state'])
            self.assertNotEqual(raw,new);self.assertIsNone(self.store.session(raw));self.assertEqual(session['user_id'],'3')
            with self.assertRaises(app.AppError):app.finish_login(self.store,pre,pre['state'])
    def test_private_store_permissions(self):
        self.assertEqual(os.stat(self.temp.name).st_mode&0o777,0o700)
        self.assertEqual(os.stat(os.path.join(self.temp.name,'community.sqlite3')).st_mode&0o777,0o600)
    def test_login_page_escape(self):
        user=dict(self.user,name='<img src=x onerror=alert(1)>')
        page=app.page(user,'nonce')
        self.assertIn('&lt;img',page);self.assertNotIn('<img',page);self.assertNotIn('account-a',page)
    def test_writes_default_denied(self):
        with patch.object(app.urllib.request,'build_opener') as opener:
            for method in ['POST','PUT','DELETE']:
                with self.assertRaises(app.PlexError):app.request(app.PLEX_URL+'/playlists','token',method=method)
            opener.assert_not_called()
    def test_resource_membership_required(self):
        with patch.object(app,'request',side_effect=[b'{"id":2,"username":"Bob"}',b'<MediaContainer/>']):
            with self.assertRaises(app.AppError):app.identity('account-b')
    def test_sync_api_ignores_foreign_destination_fields(self):
        with self.transport(),patch.object(app,'member',return_value=({'id':'2'},'recipient')):
            ticket=self.preview()['ticket']
            status,_,body=self.call({'action':'sync','csrf':self.other['csrf'],'ticket':ticket,
                                    'user':'1','users':['1'],'token':'publisher-token'},self.raw2)
        self.assertEqual(status,'200 OK');self.assertEqual(json.loads(body)['status'],'CREATED')
        self.assertTrue(all(w[2]=='recipient' for w in self.writes))
    def test_full_membership_validation(self):
        replies=[b'{"id":2,"username":"Bob"}',
            b'<MediaContainer><Device provides="server" clientIdentifier="server-1" accessToken="recipient"/></MediaContainer>',
            b'<MediaContainer machineIdentifier="server-1"/>',
            b'<MediaContainer><Directory type="artist"/></MediaContainer>']
        with patch.object(app,'request',side_effect=replies):
            user,token=app.identity('account-b')
        self.assertEqual(user['id'],'2');self.assertEqual(token,'recipient')
    def test_wrong_server_rejected(self):
        replies=[b'{"id":2}',b'<MediaContainer><Device provides="server" clientIdentifier="server-1" accessToken="recipient"/></MediaContainer>',b'<MediaContainer machineIdentifier="different"/>']
        with patch.object(app,'request',side_effect=replies):
            with self.assertRaises(app.AppError):app.identity('account-b')
    def test_missing_music_rejected(self):
        replies=[b'{"id":2}',b'<MediaContainer><Device provides="server" clientIdentifier="server-1" accessToken="recipient"/></MediaContainer>',b'<MediaContainer machineIdentifier="server-1"/>',b'<MediaContainer><Directory type="movie"/></MediaContainer>']
        with patch.object(app,'request',side_effect=replies):
            with self.assertRaises(app.AppError):app.identity('account-b')
    def test_callback_requires_bound_cookie(self):
        status,_,body=self.call(method='GET',query='auth=return&state=attacker')
        self.assertEqual(status,'403 Forbidden');self.assertNotIn(b'account-a',body)
    def test_pin_post_guard_allowed_only_on_plex(self):
        with patch.object(app.urllib.request,'build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{}'
            self.assertEqual(app.request('https://plex.tv/api/v2/pins?strong=true',method='POST'),b'{}')
            with self.assertRaises(app.PlexError):app.request('https://evil.test/api/v2/pins',method='POST')
    def test_rate_limit(self):
        self.store.rate_limit('test',1)
        with self.assertRaises(app.AppError):self.store.rate_limit('test',1)
    def test_share_lock_prevents_concurrent_change(self):
        with self.store.locked():
            with self.assertRaises(app.AppError):
                with self.store.locked():pass
    def test_login_returns_json_without_redirect(self):
        raw,pre=self.store.new_session()
        with patch.object(app,'request',return_value=b'{"id":42,"code":"test-pin"}'):
            status,headers,body=self.call({'action':'login','csrf':pre['csrf']},raw)
        self.assertEqual(status,'200 OK');self.assertNotIn('Location',headers)
        self.assertTrue(json.loads(body)['auth_url'].startswith('https://app.plex.tv/auth#?'))
        self.assertIn("form-action 'self';",headers['Content-Security-Policy'])
    def test_login_no_form_submission(self):
        raw,pre=self.store.new_session()
        page=app.page(pre,'nonce')
        self.assertNotIn('<form',page)
        self.assertIn("redirect:'error'",page)
        self.assertIn('location.assign(auth.href)',page)
        self.assertIn('location.origin !== new URL(base).origin',page)
    def test_unselected_user_cannot_browse_or_pull(self):
        raw,charlie=self.store.new_session('account-c',{'id':'3','name':'Charlie'})
        with patch.object(app,'get_playlists',return_value=[]):
            self.assertEqual(app.catalogue(self.store,charlie,'charlie')['shared'],[])
            with self.assertRaises(app.AppError):app.preview_pull(self.store,charlie,'charlie',self.share_id)
    def test_removing_recipient_invalidates_existing_ticket(self):
        with self.transport():ticket=self.preview()['ticket']
        self.store.db.execute('DELETE FROM share_recipients WHERE user_id=?',('2',));self.store.db.commit()
        with self.transport():
            with self.assertRaises(app.AppError):app.sync_pull(self.store,self.other,'recipient',ticket)
        self.assertEqual(self.writes,[])
    def test_old_broadcast_shares_become_owner_only(self):
        self.store.db.execute('DELETE FROM share_recipients');self.store.db.commit()
        with patch.object(app,'get_playlists',return_value=[]):
            self.assertEqual(app.catalogue(self.store,self.other,'recipient')['shared'],[])
            mine=app.catalogue(self.store,self.user,'publisher')['shared']
            self.assertEqual(len(mine),1);self.assertEqual(mine[0]['recipients'],[])
    def test_share_requires_valid_selected_recipients(self):
        for recipients in [None,[],['1'],['999'],'2']:
            with self.assertRaises(app.AppError):app.publish(self.store,self.user,'publisher','100',recipients)
    def test_saved_recipients_replace_previous_selection(self):
        app.remember_member(self.store,{'id':'3','name':'Charlie'})
        with patch.object(app,'get_playlists',return_value=self.playlists),patch.object(app,'playlist_keys',return_value=self.keys):
            app.publish(self.store,self.user,'publisher','100',['3','3'])
        self.assertEqual(app.recipients_for(self.store,self.share_id),[{'id':'3','name':'Charlie'}])
    def test_nonowner_directory_does_not_request_owner_api(self):
        with patch.object(app,'request') as request:
            people,warning=app.discover_people(self.store,self.other,{'id':'2','name':'Bob','server_owner':False})
            request.assert_not_called()
        self.assertEqual(people,[{'id':'1','name':'Alice'}])
    def test_owner_directory_keeps_names_not_credentials(self):
        responses=[b'<MediaContainer><SharedServer userID="3" username="Charlie" accessToken="SECRET"><Section type="artist" shared="1"/></SharedServer><SharedServer id="99" username="Wrong"><Section type="artist" shared="1"/></SharedServer></MediaContainer>',b'{"users":[{"id":4,"username":"Dana"},{"id":5,"title":"Managed"}]}']
        with patch.object(app,'request',side_effect=responses):
            people,warning=app.discover_people(self.store,self.user,{'id':'1','server_owner':True})
        self.assertEqual({p['id'] for p in people},{'2','3','4'})
        self.assertNotIn('SECRET',json.dumps(people));self.assertEqual(warning,'')
    def test_pagination_order(self):
        pages=[b'<MediaContainer totalSize="3" offset="0"><Track ratingKey="10" playlistItemID="20758"/><Track ratingKey="10" playlistItemID="20759"/></MediaContainer>',b'<MediaContainer totalSize="3" offset="2"><Track ratingKey="20" playlistItemID="20760"/></MediaContainer>']
        with patch.object(app,'request',side_effect=pages):self.assertEqual(app.playlist_keys('100','token'),['10','10','20'])

if __name__=='__main__':unittest.main()
