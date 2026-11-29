# llm_runner.py - alternative "brain" for people without Claude Code: any OpenAI-compatible chat API
# (Groq, OpenRouter, Google Gemini, Cerebras, Ollama, LM Studio, OpenAI...). Many have free tiers.
# The model gets a few tools depending on claude_permission:
#   readonly -> list_dir, read_file, search_files     edits -> + write_file     full -> + run_command
# File tools are limited to the workdir (and read_dirs for reading). Conversation history is kept per channel.
import json, re, subprocess, urllib.request, urllib.error
from pathlib import Path
from common import CFG, log, path_of, redact, state_get, state_set

NW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
MAX_HISTORY = 30

def _roots(write=False):
    wd = path_of(CFG['workdir']); wd.mkdir(parents=True, exist_ok=True)
    return [wd] if write else [wd] + [path_of(p) for p in CFG['read_dirs']]

def _path(p, write=False):
    q = Path(str(p or '.')).expanduser()
    if not q.is_absolute(): q = _roots()[0] / q
    q = q.resolve()
    if not any(q == r or r in q.parents for r in _roots(write)):
        raise ValueError('path outside allowed folders: %s' % ', '.join(map(str, _roots(write))))
    if re.search(r'(token|secret|passw|\.env$|\.pem$|\.key$|^config\.json$|^state\.json$)', q.name, re.I):
        raise ValueError('this file is blocked')
    return q

def t_list_dir(path='.'):
    q = _path(path)
    return '\n'.join(('[dir] ' if c.is_dir() else '') + c.name + ('' if c.is_dir() else '  (%d bytes)' % c.stat().st_size)
                     for c in sorted(q.iterdir())[:300]) or '(empty)'

def t_read_file(path):
    q = _path(path)
    if q.stat().st_size > 200000: return 'file too large (> 200 KB)'
    return redact(q.read_text(encoding='utf-8', errors='replace'))[:60000]

def t_search_files(pattern, path='.'):
    q = _path(path); rx = re.compile(pattern, re.I); out = []
    for f in q.rglob('*'):
        if len(out) >= 100: break
        if not f.is_file() or f.stat().st_size > 500000: continue
        try:
            for i, ln in enumerate(f.read_text(encoding='utf-8', errors='ignore').splitlines(), 1):
                if rx.search(ln): out.append('%s:%d: %s' % (f.relative_to(q), i, ln.strip()[:200]))
        except Exception: pass
    return redact('\n'.join(out)) or 'no matches'

def t_write_file(path, content):
    q = _path(path, write=True); q.parent.mkdir(parents=True, exist_ok=True); q.write_text(content, encoding='utf-8')
    return 'written %d chars to %s' % (len(content), q)

def t_run_command(command):
    args = (['powershell', '-NoProfile', '-NonInteractive', '-Command', '[Console]::OutputEncoding=[Text.Encoding]::UTF8;' + command]
            if NW else ['bash', '-lc', command])
    try:
        r = subprocess.run(args, cwd=str(_roots()[0]), capture_output=True, timeout=180, creationflags=NW)
        return redact(((r.stdout or b'') + (r.stderr or b'')).decode('utf-8', 'replace'))[-12000:] + '\n[exit %d]' % r.returncode
    except subprocess.TimeoutExpired: return 'timeout 180s'

def _fn(name, desc, props, req):
    return {'type': 'function', 'function': {'name': name, 'description': desc,
            'parameters': {'type': 'object', 'properties': {k: {'type': 'string', 'description': v} for k, v in props.items()}, 'required': req}}}

def tools(perm):
    t = [_fn('list_dir', 'List a folder (relative to the workspace).', {'path': 'folder path'}, []),
         _fn('read_file', 'Read a text file.', {'path': 'file path'}, ['path']),
         _fn('search_files', 'Search text (regex) in files under a folder.', {'pattern': 'regex', 'path': 'folder'}, ['pattern'])]
    if perm in ('edits', 'full'): t.append(_fn('write_file', 'Create or overwrite a text file in the workspace.', {'path': 'file path', 'content': 'full file content'}, ['path', 'content']))
    if perm == 'full': t.append(_fn('run_command', 'Run a shell command (PowerShell on Windows, bash elsewhere) in the workspace.', {'command': 'command'}, ['command']))
    return t

IMPL = {'list_dir': t_list_dir, 'read_file': t_read_file, 'search_files': t_search_files, 'write_file': t_write_file, 'run_command': t_run_command}

def _chat(messages, tl, model):
    base = str(CFG.get('llm_base_url') or '').rstrip('/')
    if not base: raise RuntimeError('engine "openai" needs llm_base_url in config.json')
    body = {'model': model, 'messages': messages}
    if tl: body['tools'] = tl
    req = urllib.request.Request(base + '/chat/completions', data=json.dumps(body).encode('utf-8'), method='POST',
                                 headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + str(CFG.get('llm_api_key') or ''),
                                          'User-Agent': 'muse-pc-bridge'})
    try:
        with urllib.request.urlopen(req, timeout=180) as r: return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        raise RuntimeError('HTTP %s: %s' % (e.code, e.read().decode('utf-8', 'replace')[:500]))

def run(text, channel, new_session, model, system_prompt, perm):
    """Returns dict like Claude's JSON output: result, is_error, num_turns."""
    model = model or CFG.get('llm_model') or ''
    hkey = 'history_' + channel
    hist = [] if new_session else (state_get(hkey) or [])
    msgs = [{'role': 'system', 'content': system_prompt}] + hist + [{'role': 'user', 'content': text}]
    tl = tools(perm); steps = int(CFG.get('llm_max_steps') or 10); turns = 0
    for _ in range(steps):
        turns += 1
        try: r = _chat(msgs, tl, model)
        except RuntimeError as e:
            if tl and re.search(r'tool|function', str(e), re.I):   # model without tool support -> plain chat
                log('llm: model rejected tools, retrying without tools'); tl = []; r = _chat(msgs, tl, model)
            else: raise
        m = (r.get('choices') or [{}])[0].get('message') or {}
        calls = m.get('tool_calls') or []
        if not calls:
            reply = (m.get('content') or '').strip()
            hist = (hist + [{'role': 'user', 'content': text}, {'role': 'assistant', 'content': reply}])[-MAX_HISTORY:]
            state_set(hkey, hist)
            return {'result': reply, 'is_error': not reply, 'num_turns': turns}
        msgs.append({'role': 'assistant', 'content': m.get('content') or '', 'tool_calls': calls})
        for c in calls:
            fn = c.get('function', {}); name = fn.get('name')
            try:
                args = json.loads(fn.get('arguments') or '{}')
                if name not in IMPL or name not in [t['function']['name'] for t in tools(perm)]: raise ValueError('tool not allowed: %s' % name)
                out = str(IMPL[name](**args))
            except Exception as e: out = 'ERROR: %s' % e
            log('llm tool', name, '->', out[:120].replace('\n', ' '))
            msgs.append({'role': 'tool', 'tool_call_id': c.get('id', ''), 'content': out[:20000]})
    return {'result': 'Stopped after %d tool steps without a final answer.' % steps, 'is_error': True, 'num_turns': turns}
