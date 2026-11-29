# common.py - config, state, log, redaction shared by all modules.
import json, os, re, secrets, threading, time
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_FILE = BASE / 'config.json'
STATE_FILE = BASE / 'state.json'
LOG_FILE = BASE / 'bridge.log'
_state_lock = threading.Lock()

DEFAULTS = {
    'port': 8770,
    'owner_name': 'the owner',
    'telegram_bot_token': '',
    'telegram_owner_id': '',
    'workdir': './workspace',
    'read_dirs': ['./workspace'],
    'auto_write_dirs': ['./workspace/inbox'],
    'engine': 'claude',                   # claude | openai (any OpenAI-compatible API, e.g. free Groq/Gemini/OpenRouter/Ollama)
    'llm_base_url': '',
    'llm_api_key': '',
    'llm_model': '',
    'llm_max_steps': 10,
    'claude_model': '',
    'claude_permission': 'readonly',      # readonly | edits | full
    'claude_timeout_sec': 1800,
    'tunnel': 'none',                     # none | ngrok | cloudflared
    'ngrok_domain': '',
    'public_url': '',
    'chrome_remote': False,
    'chrome_cdp_port': 9222,
    'rate_limit_per_10min': 30,
}

def load_config():
    if not CONFIG_FILE.exists():
        raise SystemExit('config.json not found. Copy config.example.json to config.json and fill it in.')
    c = dict(DEFAULTS); c.update(json.loads(CONFIG_FILE.read_text(encoding='utf-8')))
    c['telegram_owner_id'] = str(c.get('telegram_owner_id') or '').strip()
    return c

CFG = load_config()

def path_of(p):
    q = Path(os.path.expandvars(os.path.expanduser(str(p))))
    return (q if q.is_absolute() else BASE / q).resolve()

def state_get(k, default=None):
    with _state_lock:
        try: return json.loads(STATE_FILE.read_text(encoding='utf-8')).get(k, default)
        except Exception: return default

def state_set(k, v):
    with _state_lock:
        try: s = json.loads(STATE_FILE.read_text(encoding='utf-8'))
        except Exception: s = {}
        if v is None: s.pop(k, None)
        else: s[k] = v
        STATE_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding='utf-8')

def api_key():
    k = state_get('api_key')
    if not k: k = 'mpb_' + secrets.token_urlsafe(32); state_set('api_key', k)
    return k

def enabled(): return state_get('enabled', True) is not False
def public_url(): return CFG.get('public_url') or state_get('public_url') or ''

def log(*a):
    s = time.strftime('%Y-%m-%d %H:%M:%S ') + ' '.join(str(x) for x in a)
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 2_000_000: os.replace(LOG_FILE, str(LOG_FILE) + '.old')
        with open(LOG_FILE, 'a', encoding='utf-8') as f: f.write(s + '\n')
    except Exception: pass
    try: print(s, flush=True)
    except Exception: pass

_PATS = [r'mpb_[A-Za-z0-9_\-]{20,}', r'sk-[A-Za-z0-9_\-]{16,}', r'\b\d{8,10}:[A-Za-z0-9_\-]{30,}\b', r'AIza[0-9A-Za-z_\-]{30,}',
         r'(?i)(authtoken|api[_-]?key|token|secret|password|passwd)(["\'\s:=]+)[^\s"\',]{6,}']
def redact(s):
    s = str(s)
    for k in (state_get('api_key'), CFG.get('telegram_bot_token'), CFG.get('llm_api_key')):
        if k: s = s.replace(k, '[hidden]')
    for p in _PATS:
        s = re.sub(p, lambda m: (m.group(1) + m.group(2) + '[hidden]') if m.lastindex and m.lastindex >= 2 else '[hidden]', s)
    return s
