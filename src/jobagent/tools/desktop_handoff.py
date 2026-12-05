"""User-approved connection to an ordinary, dedicated Chrome without restarting it."""
import json
import os
import re
import stat
import subprocess
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit


def endpoint(raw):
    """Parse only a valid loopback debugging port and browser WebSocket path."""
    lines=raw.splitlines()
    if (len(lines)!=2 or not lines[0].isdigit() or not 1024<=int(lines[0])<=65535 or
            not re.fullmatch(r'/devtools/browser/[A-Za-z0-9-]+',lines[1])):
        raise RuntimeError('Invalid dedicated Chrome endpoint')
    return int(lines[0]),lines[1]


def validate_identity(root, manifest, proxy_port):
    """Verify the dedicated ordinary Chrome process, profile lock and public-only proxy."""
    from . import desktop_browser as D
    profile=root/'profile'
    if (manifest.get('protocol')!=D.PROTOCOL or manifest.get('kind')!='consented' or
            profile.is_symlink() or manifest.get('profile')!=str(profile.resolve()) or
            profile.resolve().parent!=root.resolve() or manifest.get('proxy_port')!=proxy_port or
            type(manifest.get('pid')) is not int or type(manifest.get('started_ns')) is not int):
        raise RuntimeError('Dedicated handoff profile identity mismatch')
    proc=Path('/proc')/str(manifest['pid'])
    try:
        args=D.process_arguments((proc/'cmdline').read_bytes())
        valid=(D.process_alive(manifest['pid']) and
               (proc/'exe').resolve().name in {'chrome','chromium','chromium-browser'} and
               f'--user-data-dir={profile.resolve()}' in args and
               not any('remote-debugging' in arg for arg in args) and
               D.proxy_arguments_ok(args,proxy_port) and
               os.readlink(profile/'SingletonLock').rsplit('-',1)[-1]==str(manifest['pid']))
    except (OSError,ValueError):valid=False
    if not valid:raise RuntimeError('The ordinary agent-owned Chrome process or network guard changed')
    return proc,profile


def owned_loopback_listener(proc, port):
    """Check that the exact browser process owns the loopback listening socket."""
    inodes=set()
    try:fds=list((proc/'fd').iterdir())
    except OSError:return False
    for fd in fds:
        try:target=os.readlink(fd)
        except FileNotFoundError:continue
        if target.startswith('socket:['):inodes.add(target[8:-1])
    for name in ('tcp','tcp6'):
        for row in (Path('/proc/net')/name).read_text().splitlines()[1:]:
            bits=row.split();address,raw_port=bits[1].split(':')
            if (int(raw_port,16)==port and bits[3]=='0A' and bits[9] in inodes and
                    address in ('0100007F','00000000000000000000000001000000')):return True
    return False


def connection_reply(root, manifest, proxy_port):
    """Host-side checks happen before exporting a short-lived endpoint over the private socket."""
    proc,profile=validate_identity(root,manifest,proxy_port)
    active=profile/'DevToolsActivePort'
    try:
        info=active.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mtime_ns<manifest['started_ns']:
            raise RuntimeError('Stale or unowned Chrome endpoint')
        port,path=endpoint(active.read_text())
    except FileNotFoundError:
        raise RuntimeError('Enable remote debugging in this Chrome at chrome://inspect/#remote-debugging, '
                           'close the inspect tab, then retry apply') from None
    if not owned_loopback_listener(proc,port):
        raise RuntimeError('The loopback debugging listener is not owned by this Chrome process')
    return {'ok':True,'protocol':manifest['protocol'],'url':manifest['url'],'guarded':True,
            'fresh':False,'handoff':True,'port':port,'websocket_path':path,'expires_at':time.time()+300,
            'entry_url':manifest.get('entry_url'),
            'view_url':manifest.get('view_url','')}


def prepare(root, url, proxy_port, *, entry_url=None):
    """Open only an agent-owned profile, with no automation/debugging startup flags."""
    from . import desktop_browser as D
    if not D.public_destination(url):raise ValueError('Handoff requires a public HTTPS posting URL')
    if entry_url is not None and (not valid_entry(entry_url) or conflicting_job(url,entry_url)):
        raise ValueError('The declared application entry must be a complete public HTTPS page URL, not just an origin')
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    store=root/'session.json';old=json.loads(store.read_text()) if store.exists() else None
    if old and old.get('url')!=url:raise RuntimeError('Another task owns this browser profile')
    if old and D.process_alive(old['pid']):
        validate_identity(root,old,proxy_port)
        if entry_url is not None and old.get('entry_url')!=entry_url:
            old['entry_url']=entry_url
            store.write_text(json.dumps(old,indent=2));os.chmod(store,0o600)
            (root/'approved.json').unlink(missing_ok=True)
        return old
    profile=root/'profile'
    if profile.exists() and old is None:raise RuntimeError('Unrecognized profile; refusing to attach')
    if profile.is_symlink():raise RuntimeError('Refusing a redirected browser profile')
    chrome=D.shutil.which('google-chrome') or D.shutil.which('google-chrome-stable') or D.shutil.which('chromium')
    if not chrome:raise RuntimeError('Install desktop Chrome on the host')
    profile.mkdir(exist_ok=True,mode=0o700)
    lock=profile/'SingletonLock'
    if lock.is_symlink():
        owner=int(os.readlink(lock).rsplit('-',1)[-1])
        if D.process_alive(owner) or not old or owner!=old['pid']:
            raise RuntimeError('Another live browser owns this profile; close it before preparing a handoff')
        for name in ('SingletonLock','SingletonSocket','SingletonCookie'):(profile/name).unlink(missing_ok=True)
    (profile/'DevToolsActivePort').unlink(missing_ok=True)
    started=time.time_ns()
    command=[chrome,f'--user-data-dir={profile.resolve()}','--no-first-run','--no-default-browser-check',
             f'--proxy-server=http://127.0.0.1:{proxy_port}','--proxy-bypass-list=<-loopback>',*D.managed_display_args(),url]
    with (root/'chrome.log').open('ab') as log:
        process=subprocess.Popen(command,stdout=log,stderr=log,start_new_session=True)
    manifest={'protocol':D.PROTOCOL,'kind':'consented','url':url,'pid':process.pid,
              'profile':str(profile.resolve()),'proxy_port':proxy_port,'started_ns':started,
              'view_url':os.environ.get('JOBAGENT_DESKTOP_VIEW_URL','')}
    if entry_url is not None:manifest['entry_url']=entry_url
    store.write_text(json.dumps(manifest,indent=2));os.chmod(store,0o600)
    # A new process must not inherit the old process's tab approval. Site storage stays intact.
    (root/'approved.json').unlink(missing_ok=True)
    return manifest


def valid_entry(url):
    """An explicit application page grant never authorizes an entire origin."""
    from . import desktop_browser as D
    return isinstance(url,str) and len(url)<=2048 and D.public_destination(url) and bool(urlsplit(url).path.strip('/'))


def conflicting_job(source, entry):
    """Reject explicit entries known to name another job on the same origin."""
    from . import desktop_browser as D
    if D.origin(source)!=D.origin(entry):return False
    a=re.match(r'^/jobs/(\d+)(?:/|$)',unquote(urlsplit(source).path))
    b=re.match(r'^/jobs/(\d+)(?:/|$)',unquote(urlsplit(entry).path))
    return bool(a and b and a[1]!=b[1])


def same_entry(expected, actual):
    """Require the declared destination's origin, full path, query and fragment."""
    from . import desktop_browser as D
    a,b=urlsplit(expected),urlsplit(actual)
    return (D.origin(expected),a.path.rstrip('/'),a.query,a.fragment)==(D.origin(actual),b.path.rstrip('/'),b.query,b.fragment)


def same_posting(requested, current):
    """Bind iCIMS job namespaces across /job, /login and /candidate routes."""
    from . import desktop_browser as D
    if D.origin(requested)!=D.origin(current):return False
    wanted=re.match(r'^/jobs/(\d+)(?:/|$)',unquote(urlsplit(requested).path))
    actual=re.match(r'^/jobs/(\d+)(?:/|$)',unquote(urlsplit(current).path))
    if wanted:return bool(actual and actual[1]==wanted[1])
    # Other URL schemes require an identical path and query for the first attachment.
    a,b=urlsplit(requested),urlsplit(current)
    return unquote(a.path).rstrip('/')==unquote(b.path).rstrip('/') and a.query==b.query


# SmartRecruiters' hosted application keeps one publication page and moves the same tab on to child routes. Only routes seen in an
# accepted native run are listed, and each is matched literally (never by prefix) below a declared, canonical publication entry.
SMARTRECRUITERS_HOST='jobs.smartrecruiters.com'
SR_PUBLICATION=re.compile(r'/oneclick-ui/company/[A-Za-z0-9._-]{1,80}/publication/[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}')
SR_FLOW_STEPS=('screening',)
SESSION_EXPIRED_MESSAGE=('The application session has expired. In the dedicated Chrome click Open application form '
                         '(the agent does not navigate), then retry apply.')


def _smartrecruiters(url):
    """Split a plain public HTTPS SmartRecruiters address, or None (other host, scheme, userinfo, port or an unreadable URL)."""
    try:
        parts=urlsplit(url)
        if (parts.scheme!='https' or parts.hostname!=SMARTRECRUITERS_HOST or parts.username or parts.password or
                parts.port not in (None,443)):return None
        return parts
    except (ValueError,TypeError,AttributeError):return None      # urlsplit raises these for an unusable port or a non-string


def flow_route(entry, current):
    """Whether `current` is a known later page of the SAME declared SmartRecruiters publication.

    The entry must be the canonical publication page (tenant + publication UUID). `current` must be that exact path plus one
    literal child step from SR_FLOW_STEPS, with the query and fragment unchanged. It authorizes no other route and no other
    publication; the caller still requires the original task, tab and origin lease."""
    a,b=_smartrecruiters(entry),_smartrecruiters(current)
    if not a or not b or unquote(a.path)!=a.path or unquote(b.path)!=b.path:return False
    if (a.query,a.fragment)!=(b.query,b.fragment):return False
    base=a.path[:-1] if a.path.endswith('/') else a.path
    if not SR_PUBLICATION.fullmatch(base):return False
    return any(b.path in (f'{base}/{step}',f'{base}/{step}/') for step in SR_FLOW_STEPS)


def session_expired(url):
    """True only for SmartRecruiters' own expired-session page. The redirect query is never read, returned or followed."""
    parts=_smartrecruiters(url)
    return bool(parts and parts.path in ('/oneclick-ui/session/expired','/oneclick-ui/session/expired/'))
