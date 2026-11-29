# bridge.py - muse-pc-bridge: lets the Muse app on your phone (or any AI agent that can call an HTTP API)
# talk to Claude Code on your computer, with Telegram notifications and approvals.
# Run: python bridge.py   (needs config.json - see config.example.json and README.md)
import json, os, re, secrets, shutil, subprocess, threading, time, urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit, parse_qs
import approvals, claude_runner, telegram_bot
from common import BASE, CFG, LOG_FILE, api_key, enabled, log, public_url, redact, state_set

PORT = int(CFG['port'])
FAILS = {'n': 0, 'until': 0.0}
CALLS = []
LOCK = threading.Lock()
S = {'type': 'string'}

def body(props, req): return {'required': True, 'content': {'application/json': {'schema': {'type': 'object', 'required': req, 'properties': props}}}}
def ok(desc='ok'): return {'200': {'description': desc}}

OPENAPI = {
  'openapi': '3.0.3',
  'info': {'title': 'PC Assistant Bridge (muse-pc-bridge)', 'version': '1.0',
           'description': 'Talk to Claude Code running on the owner\'s computer. Send "Authorization: Bearer <API_KEY>" on every /v1 request.'},
  'components': {'securitySchemes': {'bearer': {'type': 'http', 'scheme': 'bearer'}}},
  'security': [{'bearer': []}],
  'paths': {
    '/v1/status': {'get': {'operationId': 'status', 'summary': 'Is the bridge online, and what can Claude do', 'responses': ok()}},
    '/v1/claude': {
      'post': {'operationId': 'claude', 'summary': 'Send a message/task to Claude Code on the PC. Remembers the conversation. Waits up to "wait" seconds (max 110); if not finished returns 202 with an id - poll GET /v1/claude/{id}.',
               'requestBody': body({'text': S, 'new_session': {'type': 'boolean'}, 'wait': {'type': 'integer'}, 'model': S}, ['text']), 'responses': ok('{id, status, reply, error}')},
      'get': {'operationId': 'claude_recent', 'summary': 'Last 20 Claude turns', 'responses': ok()}},
    '/v1/claude/{id}': {'get': {'operationId': 'claude_job', 'summary': 'Status/reply of a Claude turn',
      'parameters': [{'name': 'id', 'in': 'path', 'required': True, 'schema': S}], 'responses': ok('{status, reply}')}},
    '/v1/files': {'get': {'operationId': 'files', 'summary': 'List a folder or read a text file inside the allowed folders (secrets hidden)',
      'parameters': [{'name': 'path', 'in': 'query', 'schema': S}], 'responses': ok()}},
    '/v1/logs': {'get': {'operationId': 'logs', 'summary': 'Recent bridge log lines (secrets hidden)',
      'parameters': [{'name': 'lines', 'in': 'query', 'schema': {'type': 'integer'}}], 'responses': ok()}},
    '/v1/exec': {'post': {'operationId': 'exec', 'summary': 'Ask to run a shell command. Runs ONLY after the owner approves in Telegram (15 min). Returns a job id; poll /v1/jobs/{id}.',
      'requestBody': body({'command': S, 'why': S}, ['command', 'why']), 'responses': {'202': {'description': '{id, status}'}}}},
    '/v1/write': {'post': {'operationId': 'write', 'summary': 'Ask to write a text file. Inside the inbox folder it runs at once; elsewhere only after Telegram approval.',
      'requestBody': body({'path': S, 'content': S, 'why': S}, ['path', 'content', 'why']), 'responses': {'202': {'description': '{id, status}'}}}},
    '/v1/jobs/{id}': {'get': {'operationId': 'job', 'summary': 'Status/result of an exec or write job',
      'parameters': [{'name': 'id', 'in': 'path', 'required': True, 'schema': S}], 'responses': ok('{status, result}')}},
  }}

def guide():
    return '''PC Assistant Bridge - guide for AI agents
Header on every /v1 call: Authorization: Bearer <API_KEY>   (or X-Api-Key: <API_KEY>)
GET  /v1/status
POST /v1/claude {"text": "...", "new_session": false, "wait": 100}
     -> finished within "wait" s (max 110): {status: done, reply}; otherwise 202 {id, status: running}
GET  /v1/claude/<id>        -> queued | running | done | error, with reply
GET  /v1/claude             -> last 20 turns
GET  /v1/files?path=<path>  -> list folder / read text file (allowed: %s)
GET  /v1/logs?lines=100
POST /v1/exec  {"command": "...", "why": "..."}           -> needs owner approval in Telegram
POST /v1/write {"path": "...", "content": "...", "why": "..."} -> auto inside %s, otherwise approval
GET  /v1/jobs/<id>          -> pending | running | done | denied | expired
Claude permission on this PC: %s. Always explain "why"; never pressure the owner to approve.
''' % (', '.join(map(str, approvals.read_roots())), ', '.join(CFG['auto_write_dirs']), claude_runner.perm())

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj, ctype='application/json; charset=utf-8'):
        b = obj.encode('utf-8') if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store'); self.end_headers(); self.wfile.write(b)
    def _auth(self):
        if not enabled(): self._send(403, {'error': 'access is locked by the owner'}); return False
        if time.time() < FAILS['until']: self._send(429, {'error': 'locked, try later'}); return False
        h = self.headers.get('Authorization', '')
        tok = h[7:].strip() if h.lower().startswith('bearer ') else self.headers.get('X-Api-Key', '')
        if tok and secrets.compare_digest(tok, api_key()): FAILS['n'] = 0; return True
        FAILS['n'] += 1
        if FAILS['n'] >= 10: FAILS['until'] = time.time() + 600; FAILS['n'] = 0; log('10 BAD KEYS -> locked 10 min')
        self._send(401, {'error': 'bad api key'}); return False
    def _rate(self):
        now = time.time(); lim = int(CFG['rate_limit_per_10min'])
        with LOCK:
            CALLS[:] = [t for t in CALLS if now - t < 600]
            if len(CALLS) >= lim: self._send(429, {'error': 'too many calls (%d per 10 min)' % lim}); return False
            CALLS.append(now); return True
    def _q(self): return {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}

    def do_GET(self):
        p = self.path.split('?')[0]; q = self._q(); approvals.expire()
        if p in ('/', '/guide'): self._send(200, guide(), 'text/plain; charset=utf-8'); return
        if p == '/openapi.json':
            o = dict(OPENAPI); u = public_url()
            if u: o['servers'] = [{'url': u}]
            self._send(200, o); return
        if CFG.get('chrome_remote') and (p == '/remote' or p.startswith('/remote/')):
            import chrome_remote as CR; CR.handle_get(self, p, q); return
        if not p.startswith('/v1/'): self._send(404, {'error': 'not found'}); return
        if not self._auth(): return
        if p == '/v1/status':
            self._send(200, {'ok': True, 'engine': claude_runner.engine(), 'brain': claude_runner.brain_name(),
                             'claude_permission': claude_runner.perm(), 'claude_busy': claude_runner.RUN_LOCK.locked(),
                             'telegram': bool(telegram_bot.TOKEN and telegram_bot.OWNER)}); return
        if p == '/v1/claude':
            self._send(200, {'jobs': [claude_runner.view(j) | {'text': j['text'][:200]} for j in sorted(
                claude_runner.JOBS.values(), key=lambda x: -x['t']) if j['channel'] == 'muse'][:20]}); return
        if p.startswith('/v1/claude/'):
            j = claude_runner.JOBS.get(p[11:])
            if not j or j['channel'] != 'muse': log('POLL unknown id', p[11:40]); self._send(404, {'error': 'no such claude job'}); return
            j['polls'] = j.get('polls', 0) + 1
            if j['status'] in ('done', 'error') and not j.get('delivered'): j['delivered'] = True; log('DELIVERED', j['id'], 'after %d polls' % j['polls'])
            self._send(200, claude_runner.view(j)); return
        if p == '/v1/logs':
            try: n = max(1, min(500, int(q.get('lines', '100'))))
            except Exception: n = 100
            try: lines = LOG_FILE.read_text(encoding='utf-8', errors='replace').splitlines()[-n:]
            except Exception: lines = []
            self._send(200, {'lines': [redact(x) for x in lines]}); return
        if p == '/v1/files':
            fp = approvals.safe_path(q.get('path') or str(approvals.read_roots()[0]))
            if not fp or not fp.exists(): self._send(403, {'error': 'path not allowed or missing. Allowed: ' + ', '.join(map(str, approvals.read_roots()))}); return
            if fp.is_dir():
                items = [{'name': c.name, 'dir': c.is_dir(), 'size': (c.stat().st_size if c.is_file() else None)}
                         for c in sorted(fp.iterdir()) if not approvals.BLOCK_NAMES.search(c.name)][:500]
                self._send(200, {'path': str(fp), 'items': items}); return
            if fp.stat().st_size > 300000: self._send(413, {'error': 'file > 300 KB'}); return
            self._send(200, {'path': str(fp), 'content': redact(fp.read_text(encoding='utf-8', errors='replace'))}); return
        if p.startswith('/v1/jobs/'):
            j = approvals.PENDING.get(p[9:])
            if not j: self._send(404, {'error': 'no such job'}); return
            self._send(200, {'id': p[9:], 'status': j['status'], 'result': j['out']}); return
        self._send(404, {'error': 'not found'})

    def do_POST(self):
        p = self.path.split('?')[0]; approvals.expire()
        try:
            n = int(self.headers.get('Content-Length', '0') or 0)
            if n > 300000: self._send(413, {'error': 'body too large'}); return
            raw = self.rfile.read(n).decode('utf-8')
        except Exception: self._send(400, {'error': 'bad body'}); return
        if CFG.get('chrome_remote') and p.startswith('/remote/'):
            import chrome_remote as CR; CR.handle_post(self, p, self._q(), raw); return
        if p not in ('/v1/claude', '/v1/chat', '/v1/exec', '/v1/write'): self._send(404, {'error': 'not found'}); return
        if not self._auth() or not self._rate(): return
        try: j = json.loads(raw or '{}'); assert isinstance(j, dict)
        except Exception: self._send(400, {'error': 'body must be a JSON object'}); return
        if p in ('/v1/claude', '/v1/chat'):
            text = str(j.get('text') or '').strip()
            if not text: self._send(400, {'error': 'empty text'}); return
            job = claude_runner.submit(text, 'muse', j.get('new_session'), str(j.get('model') or ''))
            try: w = max(0, min(110, int(j.get('wait', 100))))
            except Exception: w = 100
            claude_runner.wait(job, w)
            if job['status'] in ('done', 'error'): job['delivered'] = True; log('DELIVERED', job['id'], 'in POST')
            self._send(200 if job['status'] in ('done', 'error') else 202, claude_runner.view(job)); return
        if sum(1 for x in approvals.PENDING.values() if x['status'] == 'pending') >= 5:
            self._send(429, {'error': 'already 5 jobs waiting for approval'}); return
        why = str(j.get('why') or '')
        if p == '/v1/exec':
            cmd = str(j.get('command') or '').strip()
            if not cmd or len(cmd) > 8000: self._send(400, {'error': 'command empty or > 8000 chars'}); return
            jid, sent = approvals.new_job('exec', why, cmd=cmd)
        else:
            content = j.get('content'); q = approvals.safe_path(j.get('path') or '')
            if not isinstance(content, str) or not q: self._send(403, {'error': 'path not allowed or content not a string'}); return
            if approvals.auto_write_ok(q):
                import uuid
                jid = uuid.uuid4().hex[:8]; res = approvals.write_file(q, content)
                approvals.PENDING[jid] = dict(kind='write', why=why[:300], status='done', out=res, t=time.time(), path=str(q), content='')
                log('AUTO WRITE', jid, q, len(content))
                if telegram_bot.OWNER: telegram_bot.notify('📬 Muse wrote %s (%d chars)' % (q, len(content)))
                self._send(200, {'id': jid, 'status': 'done', 'result': res}); return
            jid, sent = approvals.new_job('write', why, path=str(q), content=content)
        if not sent:
            self._send(503, {'id': jid, 'status': 'telegram_failed', 'note': 'Could not reach the owner on Telegram, so this cannot be approved. It will not run.'}); return
        self._send(202, {'id': jid, 'status': 'pending', 'note': 'Waiting for owner approval in Telegram (max 15 min). Poll GET /v1/jobs/' + jid}); return

# ------------------------------------------------------------------ tunnel (optional)
NW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
def _announce(url):
    state_set('public_url', url); log('PUBLIC URL:', url)
    if telegram_bot.OWNER: telegram_bot.notify('🌐 Bridge online: %s\nMuse OpenAPI: %s/openapi.json' % (url, url))

def tunnel():
    kind = str(CFG.get('tunnel') or 'none').lower()
    if kind == 'cloudflared':
        exe = shutil.which('cloudflared')
        if not exe: log('cloudflared not found in PATH'); return
        while True:
            pr = subprocess.Popen([exe, 'tunnel', '--no-autoupdate', '--url', 'http://127.0.0.1:%d' % PORT], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='ignore', creationflags=NW)
            for line in pr.stdout:
                m = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com', line)
                if m: _announce(m.group(0))
            log('cloudflared exited', pr.wait()); time.sleep(15)
    if kind == 'ngrok':
        exe = shutil.which('ngrok') or str(BASE / ('ngrok.exe' if NW else 'ngrok'))
        if not os.path.exists(exe): log('ngrok not found (PATH or next to bridge.py)'); return
        args = [exe, 'http', str(PORT), '--log', 'stdout']
        if CFG.get('ngrok_domain'): args[2:2] = ['--url=' + CFG['ngrok_domain']]
        while True:
            pr = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='ignore', creationflags=NW)
            for line in pr.stdout:
                m = re.search(r'url=(https://\S+)', line)
                if m and 'started tunnel' in line: _announce(m.group(1))
            log('ngrok exited', pr.wait()); time.sleep(15)

if __name__ == '__main__':
    log('muse-pc-bridge starting on 127.0.0.1:%d | engine: %s (%s) | permission: %s' % (
        PORT, claude_runner.engine(), claude_runner.brain_name(), claude_runner.perm()))
    if claude_runner.engine() == 'claude' and not shutil.which('claude'):
        log('WARNING: `claude` (Claude Code CLI) not found. Install it, or set "engine": "openai" to use a free model API instead.')
    if claude_runner.engine() == 'openai' and not CFG.get('llm_base_url'):
        log('WARNING: engine "openai" needs llm_base_url / llm_api_key / llm_model in config.json')
    api_key()
    telegram_bot.start()
    if str(CFG.get('tunnel')).lower() in ('ngrok', 'cloudflared'): threading.Thread(target=tunnel, daemon=True).start()
    elif CFG.get('public_url'): log('public_url from config:', CFG['public_url'])
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
