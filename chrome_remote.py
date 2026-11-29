# chrome_remote.py - control a Chrome tab on the PC by hand from your phone (e.g. to pass a "not a robot" check).
# Chrome must run with --remote-debugging-port (default 9222). Sessions are created ONLY by the owner via Telegram /chrome,
# stored outside the folders Muse can read, and expire after 15 minutes.
import json, os, secrets, tempfile, time, threading, urllib.request, base64
from pathlib import Path
from websockets.sync.client import connect

from common import CFG, BASE
CDP = 'http://127.0.0.1:%d' % int(CFG.get('chrome_cdp_port', 9222))
SDIR = Path(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()) / 'muse_pc_bridge_remote'
SFILE = SDIR / 'session.json'
LOGF = BASE / 'remote.log'
TTL = 900
_lock = threading.Lock()
_c = {'ws': None, 'id': 0, 'vp': None, 'vpt': 0, 'pressed': False}

def log(*a):
    try:
        with open(LOGF, 'a', encoding='utf-8') as f: f.write(time.strftime('%d/%m %H:%M:%S ') + ' '.join(map(str, a)) + '\n')
    except Exception: pass

def new_session(match=''):
    SDIR.mkdir(parents=True, exist_ok=True)
    s = {'tok': secrets.token_urlsafe(24), 'exp': time.time() + TTL, 'match': match}
    SFILE.write_text(json.dumps(s), 'utf-8'); log('NEW SESSION, tab:', match or '(first)'); return s

def _load():
    try: s = json.loads(SFILE.read_text('utf-8'))
    except Exception: return None
    return s if s.get('exp', 0) > time.time() else None

def check(tok):
    s = _load()
    return s if (s and tok and secrets.compare_digest(str(tok), s['tok'])) else None

def end():
    try: SFILE.unlink()
    except Exception: pass
    with _lock: _close()
    log('SESSION CLOSED')

def _close():
    try:
        if _c['ws']: _c['ws'].close()
    except Exception: pass
    _c['ws'] = None; _c['vp'] = None

def _pick(match):
    ts = json.loads(urllib.request.urlopen(CDP + '/json/list', timeout=5).read())
    pages = [t for t in ts if t.get('type') == 'page' and not t.get('url', '').startswith(('devtools:', 'chrome-extension:'))]
    if match:
        m = [t for t in pages if match.lower() in (t.get('url', '') + ' ' + t.get('title', '')).lower()]
        if m: return m[0]
    if not pages: raise RuntimeError('Chrome has no open tab (CDP port)')
    return pages[0]

class CdpError(Exception): pass

def _call(method, params=None, match=''):
    with _lock:
        for attempt in (0, 1):
            try:
                if not _c['ws']:
                    t = _pick(match)
                    _c['ws'] = connect(t['webSocketDebuggerUrl'], max_size=None, open_timeout=5)
                    _c['id'] += 1; _c['ws'].send(json.dumps({'id': _c['id'], 'method': 'Page.bringToFront', 'params': {}}))
                _c['id'] += 1; i = _c['id']
                _c['ws'].send(json.dumps({'id': i, 'method': method, 'params': params or {}}))
                dl = time.time() + 15
                while True:
                    m = json.loads(_c['ws'].recv(timeout=max(0.1, dl - time.time())))
                    if m.get('id') == i:
                        if 'error' in m: raise CdpError(str(m['error']))
                        return m.get('result', {})
            except CdpError: raise
            except Exception:
                _close()
                if attempt: raise

def viewport(match):
    if _c['vp'] and time.time() - _c['vpt'] < 3: return _c['vp']
    r = _call('Page.getLayoutMetrics', match=match)
    v = r.get('cssVisualViewport') or r.get('visualViewport') or r['layoutViewport']
    _c['vp'] = (v['clientWidth'], v['clientHeight']); _c['vpt'] = time.time(); return _c['vp']

def shot(match):
    return base64.b64decode(_call('Page.captureScreenshot', {'format': 'jpeg', 'quality': 55}, match)['data'])

def mouse(kind, x, y, match):
    w, h = viewport(match); X = max(0.0, min(1.0, x)) * w; Y = max(0.0, min(1.0, y)) * h
    if kind == 'down': _c['pressed'] = True
    p = {'type': {'down': 'mousePressed', 'move': 'mouseMoved', 'up': 'mouseReleased'}[kind], 'x': X, 'y': Y,
         'button': 'left' if (kind != 'move' or _c['pressed']) else 'none', 'buttons': 1 if (_c['pressed'] and kind != 'up') else 0}
    if kind != 'move': p['clickCount'] = 1
    if kind == 'up': _c['pressed'] = False
    _call('Input.dispatchMouseEvent', p, match)

KEYS = {'Enter': (13, '\r'), 'Backspace': (8, ''), 'Tab': (9, ''), 'Escape': (27, '')}

def act(j, s):
    a = j.get('a'); m = s.get('match', '')
    if a == 'end': end(); return
    if a in ('down', 'up', 'move'): mouse(a, float(j['x']), float(j['y']), m)
    elif a == 'path':
        for x, y, dt in (j.get('pts') or [])[:400]:
            time.sleep(min(max(float(dt), 0.0), 120.0) / 1000.0); mouse('move', float(x), float(y), m)
    elif a == 'text': _call('Input.insertText', {'text': str(j.get('s', ''))[:2000]}, m)
    elif a == 'key':
        k = str(j.get('k')); code, txt = KEYS[k]
        d = {'type': 'keyDown' if txt else 'rawKeyDown', 'key': k, 'code': k, 'windowsVirtualKeyCode': code}
        if txt: d['text'] = txt
        _call('Input.dispatchKeyEvent', d, m)
        _call('Input.dispatchKeyEvent', {'type': 'keyUp', 'key': k, 'code': k, 'windowsVirtualKeyCode': code}, m)
    elif a == 'wheel':
        w, h = viewport(m)
        _call('Input.dispatchMouseEvent', {'type': 'mouseWheel', 'x': w / 2, 'y': h / 2, 'deltaX': 0, 'deltaY': float(j.get('dy', 300))}, m)
    else: raise ValueError('unknown action: %s' % a)

def _raw(h, code, b, ctype):
    if isinstance(b, str): b = b.encode('utf-8')
    h.send_response(code); h.send_header('Content-Type', ctype); h.send_header('Content-Length', str(len(b)))
    h.send_header('Cache-Control', 'no-store'); h.send_header('X-Robots-Tag', 'noindex'); h.end_headers(); h.wfile.write(b)

def handle_get(h, p, q):
    s = check(q.get('t'))
    if not s: _raw(h, 403, 'Link expired or invalid. Send /chrome to the Telegram bot for a new one.', 'text/plain; charset=utf-8'); return
    if p == '/remote': log('PAGE OPENED'); _raw(h, 200, PAGE.replace('%TOKEN%', s['tok']), 'text/html; charset=utf-8'); return
    if p == '/remote/shot':
        try: _raw(h, 200, shot(s.get('match', '')), 'image/jpeg')
        except Exception as e: _raw(h, 503, 'screenshot error: %s' % e, 'text/plain; charset=utf-8')
        return
    _raw(h, 404, 'not found', 'text/plain')

def handle_post(h, p, q, raw):
    s = check(q.get('t'))
    if not s: _raw(h, 403, json.dumps({'error': 'link expired'}), 'application/json'); return
    try:
        j = json.loads(raw or '{}'); act(j, s)
        if j.get('a') in ('down', 'text', 'key', 'end'): log('ACTION', j.get('a'))
        _raw(h, 200, json.dumps({'ok': True}), 'application/json')
    except Exception as e: _raw(h, 500, json.dumps({'error': str(e)[:200]}), 'application/json')

PAGE = r'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no"><meta name="robots" content="noindex">
<title>Remote Chrome</title><style>
body{margin:0;background:#111;color:#eee;font-family:sans-serif}
#bar{display:flex;flex-wrap:wrap;gap:6px;padding:6px;position:sticky;top:0;background:#222;z-index:2}
button,input{font-size:16px;padding:8px 10px;border-radius:8px;border:0}
input{flex:1;min-width:120px}
#scr{width:100%;display:block;touch-action:none;user-select:none;-webkit-user-select:none}
#st{font-size:13px;padding:4px 8px;color:#9c9}
</style></head><body>
<div id="bar"><input id="tx" placeholder="Type text, then Send">
<button onclick="send({a:'text',s:tx.value});tx.value=''">Send</button>
<button onclick="send({a:'key',k:'Enter'})">Enter</button>
<button onclick="send({a:'key',k:'Backspace'})">⌫</button>
<button onclick="send({a:'wheel',dy:-400})">▲</button>
<button onclick="send({a:'wheel',dy:400})">▼</button>
<button style="background:#a33;color:#fff" onclick="if(confirm('Done - close this link?')){send({a:'end'});stop=1;st.textContent='Link closed.'}">Done</button></div>
<div id="st">Loading screen…</div><img id="scr" draggable="false" alt="">
<script>
const T="%TOKEN%",H={'Content-Type':'application/json','ngrok-skip-browser-warning':'1'};
let q=Promise.resolve(),stop=0,down=0,buf=[],lt=0;
function send(o){q=q.then(()=>fetch('/remote/act?t='+T,{method:'POST',headers:H,body:JSON.stringify(o)}).then(r=>r.json()).then(j=>{if(j.error)st.textContent='Error: '+j.error}).catch(()=>{st.textContent='Connection lost'}));return q}
function pos(e){const r=scr.getBoundingClientRect();return [Math.min(1,Math.max(0,(e.clientX-r.left)/r.width)),Math.min(1,Math.max(0,(e.clientY-r.top)/r.height))]}
function flush(){if(buf.length){const b=buf;buf=[];send({a:'path',pts:b})}}
scr.addEventListener('pointerdown',e=>{e.preventDefault();scr.setPointerCapture(e.pointerId);down=1;buf=[];lt=performance.now();const p=pos(e);send({a:'down',x:p[0],y:p[1]})});
scr.addEventListener('pointermove',e=>{if(!down)return;const n=performance.now(),p=pos(e);buf.push([p[0],p[1],Math.round(n-lt)]);lt=n});
function up(e){if(!down)return;down=0;flush();const p=pos(e);send({a:'up',x:p[0],y:p[1]})}
scr.addEventListener('pointerup',up);scr.addEventListener('pointercancel',up);scr.addEventListener('contextmenu',e=>e.preventDefault());
setInterval(flush,80);
function loop(){if(stop)return;const im=new Image();im.onload=()=>{scr.src=im.src;st.textContent='Live · tap to click, hold and drag to slide';setTimeout(loop,down?150:400)};im.onerror=()=>{st.textContent='Link expired or connection lost';setTimeout(loop,2500)};im.src='/remote/shot?t='+T+'&n='+Date.now()}
loop();
</script></body></html>'''
