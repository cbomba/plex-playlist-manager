#!/usr/bin/env python3
"""Install the community WSGI app on the NAS; run with sudo, not on a Mac."""
import argparse
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-dir',required=True)
    parser.add_argument('--private-dir',required=True)
    parser.add_argument('--public-url',required=True)
    parser.add_argument('--service-user',required=True,help='Actual Web Station WSGI worker account (often http).')
    parser.add_argument('--plex-url',default='http://127.0.0.1:32400')
    parser.add_argument('--enable-sync',action='store_true')
    args=parser.parse_args()
    if os.geteuid()!=0:parser.error('Run this installer using sudo on the Synology NAS.')
    if sys.version_info<(3,9):parser.error('Python 3.9 or newer is required.')
    public=urllib.parse.urlsplit(args.public_url)
    if public.scheme!='https' or not public.netloc or not public.path.endswith('/') or public.query or public.fragment or public.username:
        parser.error('--public-url must be the full HTTPS app URL ending in /.')
    appdir=Path(args.app_dir).resolve(); private=Path(args.private_dir).resolve()
    if not appdir.is_dir():parser.error('The existing Web Station app directory was not found.')
    if appdir==private or appdir in private.parents or private in appdir.parents:
        parser.error('Use a separate private directory outside the served application directory.')
    account=pwd.getpwnam(args.service_user)
    with urllib.request.urlopen(args.plex_url.rstrip('/')+'/identity',timeout=15) as response:
        machine=ET.fromstring(response.read()).get('machineIdentifier')
    if not machine:parser.error('Plex did not return a server identity.')
    source=Path(__file__).with_name('plex.wsgi').read_text()
    target=appdir/'plex.wsgi'
    old_stat=target.stat() if target.exists() else None
    private.mkdir(mode=0o750,parents=True,exist_ok=True)
    os.chown(private,0,account.pw_gid);os.chmod(private,0o750)
    state=private/'state';state.mkdir(mode=0o700,exist_ok=True)
    os.chown(state,account.pw_uid,account.pw_gid);os.chmod(state,0o700)
    backups=private/'backups';backups.mkdir(mode=0o700,exist_ok=True);os.chmod(backups,0o700)
    stamp=time.strftime('%Y%m%d-%H%M%S')
    config=private/'config.json'
    if config.exists():shutil.copyfile(config,backups/('config-'+stamp+'.json'))
    settings=dict(plex_url=args.plex_url.rstrip('/'),server_name='Plex Media Server',machine_identifier=machine,
                  public_url=args.public_url,state_dir=str(state),enable_sync=args.enable_sync)
    config.write_text(json.dumps(settings,indent=2)+'\n');os.chown(config,0,account.pw_gid);os.chmod(config,0o640)
    source=source.replace('"/etc/plex-playlist-manager/config.json"',json.dumps(str(config)))
    compile(source,str(target),'exec')
    fd,staged=tempfile.mkstemp(prefix='.community-',suffix='.wsgi',dir=str(private))
    os.close(fd)
    try:
        Path(staged).write_text(source);os.chown(staged,0,account.pw_gid);os.chmod(staged,0o640)
        check="""import runpy
app=runpy.run_path(%r)
result=[]
body=b''.join(app['application']({'REQUEST_METHOD':'GET','REMOTE_ADDR':'installer'},lambda s,h: result.append(s)))
assert result==['200 OK'] and b'Sign in with Plex' in body, (result,body)
print('Sign-in page and private database verified under the service account.')
""" % staged
        def become_service():
            os.initgroups(account.pw_name,account.pw_gid)
            os.setgid(account.pw_gid);os.setuid(account.pw_uid)
        subprocess.run([sys.executable,'-c',check],check=True,preexec_fn=become_service)
        if target.exists():
            backup=backups/('plex-'+stamp+'.wsgi');shutil.copyfile(target,backup);os.chmod(backup,0o600)
            print('Previous app backup:',backup)
        # Old WSGI files must not offer an alternate unprotected administrator endpoint.
        for old in appdir.glob('*.wsgi'):
            if old!=target:
                shutil.move(str(old),str(backups/(stamp+'-'+old.name)))
        fd,new=tempfile.mkstemp(prefix='.community-',suffix='.tmp',dir=str(appdir));os.close(fd)
        try:
            Path(new).write_text(source)
            os.chmod(new,0o644)
            if old_stat:os.chown(new,old_stat.st_uid,old_stat.st_gid)
            os.replace(new,target)
        finally:
            if os.path.exists(new):os.unlink(new)
        print('Installed:',target)
        print('Configuration:',config)
        print('Reload the Web Station WSGI application, then open:',args.public_url)
        print('Sync is', 'enabled.' if args.enable_sync else 'disabled until enable_sync is set to true.')
    finally:
        os.unlink(staged)

if __name__=='__main__':main()
