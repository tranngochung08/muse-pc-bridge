# approvals.py - shell commands and file writes requested by Muse run ONLY after the owner taps "Run" in Telegram.
import html, re, secrets, shutil, subprocess, time, uuid
from pathlib import Path
from common import CFG, log, path_of, redact

NW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
PENDING = {}          # id -> dict(kind, why, status, out, t, cmd | path+content)
EXPIRE_SEC = 900
ASK = None            # set by telegram_bot: fn(job_id, text_html) -> bool

BLOCK_NAMES = re.compile(r'(token|secret|passw|api_key|apikey|\.db$|\.sqlite|\.env$|\.pem$|\.key$|cookie|login data|^config\.json$|^state\.json$)', re.I)

def read_roots(): return [path_of(p) for p in CFG['read_dirs']]

def safe_path(p):
    try: q = Path(str(p)).expanduser()
    except Exception: return None
    roots = read_roots()
    if not roots: return None
    if not q.is_absolute(): q = roots[0] / q
    q = q.resolve()
    if not any(q == d or d in q.parents for d in roots): return None
    if BLOCK_NAMES.search(q.name): return None
    return q

AUTO_EXT = {'.md', '.txt', '.json', '.csv', '.ts', '.js', '.mjs', '.py'}
def auto_write_ok(q):
    if not q or q.suffix.lower() not in AUTO_EXT: return False
    return any(q == d or d in q.parents for d in (path_of(x) for x in CFG['auto_write_dirs']))

def run_ps(cmd):
    if NW:  # Windows -> PowerShell
        args = ['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command',
                '[Console]::OutputEncoding=[Text.Encoding]::UTF8;' + cmd]
    else: args = ['bash', '-lc', cmd]
    try:
        wd = path_of(CFG['workdir']); wd.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(args, cwd=str(wd), capture_output=True, timeout=180, creationflags=NW)
        out = (r.stdout or b'').decode('utf-8', 'replace') + ('\n[stderr]\n' + r.stderr.decode('utf-8', 'replace') if r.stderr else '')
        return {'exit': r.returncode, 'output': redact(out)[-15000:]}
    except subprocess.TimeoutExpired: return {'exit': -1, 'output': 'timeout 180s'}
    except Exception as e: return {'exit': -1, 'output': str(e)[:500]}

def write_file(q, content):
    existed = q.exists()
    if existed: shutil.copy2(q, str(q) + time.strftime('.bak_%Y%m%d_%H%M%S'))
    q.parent.mkdir(parents=True, exist_ok=True); q.write_text(content, encoding='utf-8')
    return {'exit': 0, 'output': 'written %d chars to %s%s' % (len(content), q, ' (old file backed up)' if existed else '')}

def do_job(j):
    if j['kind'] == 'exec': return run_ps(j['cmd'])
    q = safe_path(j['path'])
    return write_file(q, j['content']) if q else {'exit': -1, 'output': 'path not allowed'}

def expire():
    now = time.time()
    for jid, j in list(PENDING.items()):
        if j['status'] == 'pending' and now - j['t'] > EXPIRE_SEC: j['status'] = 'expired'
        if now - j['t'] > 86400: PENDING.pop(jid, None)

def new_job(kind, why, **kw):
    jid = uuid.uuid4().hex[:8]
    j = dict(kind=kind, why=why[:300], status='pending', out=None, t=time.time(), **kw); PENDING[jid] = j
    body = j['cmd'] if kind == 'exec' else 'FILE: %s\n%d chars\n---\n%s' % (j['path'], len(j['content']), j['content'][:1500])
    text = ('🤖 <b>Muse asks to %s</b>\n📌 %s\n<pre>%s</pre>\n(Expires in %d min if not approved)'
            % ('run a command' if kind == 'exec' else 'write a file', html.escape(why[:300]), html.escape(body[:3000]), EXPIRE_SEC // 60))
    ok = bool(ASK and ASK(jid, text))
    if not ok: j['status'] = 'telegram_failed'   # nobody can approve it -> never runs
    log('APPROVAL ASKED', jid, kind, '|', why[:150], '| telegram=%s' % ok)
    return jid, ok

def decide(jid, action, notify=None):
    """action: ok | no. Returns a short status text."""
    import threading
    expire(); j = PENDING.get(jid)
    if not j: return 'not found'
    if j['status'] != 'pending': return 'already ' + j['status']
    if action != 'ok':
        j['status'] = 'denied'; log('DENIED', jid); return 'denied'
    j['status'] = 'running'; log('APPROVED', jid)
    def work():
        j['out'] = do_job(j); j['status'] = 'done'; log('JOB DONE', jid, 'exit=%s' % j['out'].get('exit'))
        if notify: notify('✅ Muse job %s finished (exit %s)' % (jid, j['out'].get('exit')))
    threading.Thread(target=work, daemon=True).start()
    return 'approved, running'

def deny_all():
    for j in PENDING.values():
        if j['status'] == 'pending': j['status'] = 'denied'
