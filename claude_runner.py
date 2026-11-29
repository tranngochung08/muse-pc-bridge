# claude_runner.py - runs the AI "brain" for Muse / Telegram, one turn at a time, one conversation per channel.
# engine "claude": Claude Code headless (`claude -p`, resumes a session). engine "openai": any OpenAI-compatible
# chat API with tools (see llm_runner.py) - for people without Claude Code (Groq, OpenRouter, Gemini, Ollama...).
import html, json, shutil, subprocess, threading, time, uuid
from pathlib import Path
from common import CFG, log, path_of, state_get, state_set

NW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
JOBS = {}
RUN_LOCK = threading.Lock()
NOTIFY = None   # set by telegram_bot: fn(text_html)

READONLY_TOOLS = 'Read,Glob,Grep,WebSearch,WebFetch'

def system_prompt(channel):
    who = 'Muse (an AI agent in the Muse app on the owner\'s phone)' if channel == 'muse' else 'the owner, via Telegram'
    if engine() == 'openai':
        mode = {'readonly': 'Use your tools to list, read and search files in the workspace; you cannot edit files or run commands.',
                'edits': 'Use your tools to list, read, search and write files in the workspace; you cannot run commands.',
                'full': 'Use your tools to work with files and run shell commands in the workspace. Be careful with destructive actions.'}[perm()]
        mode += ' Never claim you did something unless a tool result shows it.'
    else:
        mode = {'readonly': 'You may only read files and search the web; you cannot edit files or run commands.',
                'edits': 'You may read and edit files but not run shell commands.',
                'full': 'You have full access (files, shell, web) without approval prompts. Be careful with destructive actions.'}[perm()]
    return ('You are being called through muse-pc-bridge on %s\'s computer. The message comes from %s. %s '
            'Nobody is watching this session live and you cannot ask follow-up questions mid-task: if information is missing, '
            'do the part you are sure about and ask at the end of your reply. Reply concisely in the language of the message, '
            'and say exactly what you did and which files you touched.') % (CFG['owner_name'], who, mode)

def perm():
    p = str(CFG.get('claude_permission') or 'readonly').lower()
    return p if p in ('readonly', 'edits', 'full') else 'readonly'

def _exe():
    return shutil.which('claude') or str(Path.home() / '.local' / 'bin' / ('claude.exe' if NW else 'claude'))

def _call(text, sid, model, channel):
    args = [_exe(), '-p', '--output-format', 'json', '--append-system-prompt', system_prompt(channel)]
    p = perm()
    if p == 'full': args += ['--dangerously-skip-permissions']
    elif p == 'edits': args += ['--permission-mode', 'acceptEdits']
    else: args += ['--permission-mode', 'dontAsk', '--allowedTools', READONLY_TOOLS]
    if sid: args += ['--resume', sid]
    if model: args += ['--model', model]
    wd = path_of(CFG['workdir']); wd.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(args, input=text.encode('utf-8'), cwd=str(wd), capture_output=True,
                       timeout=int(CFG['claude_timeout_sec']), creationflags=NW)
    out = (r.stdout or b'').decode('utf-8', 'replace').strip()
    err = (r.stderr or b'').decode('utf-8', 'replace').strip()
    try: o = json.loads(out.splitlines()[-1]) if out else {}
    except Exception: o = {}
    return r.returncode, o, out, err

def _work(j, on_done):
    skey = 'session_' + j['channel']
    with RUN_LOCK:
        j['status'] = 'running'; j['started'] = time.time()
        sid = '' if j['new'] else (state_get(skey) or '')
        if engine() == 'openai':
            import llm_runner
            try:
                o = llm_runner.run(j['text'], j['channel'], j['new'], j['model'], system_prompt(j['channel']), perm())
                j['reply'] = str(o.get('result') or '').strip(); j['error'] = '' if not o.get('is_error') else (j['reply'] or 'empty reply')
                j['turns'] = o.get('num_turns')
            except Exception as e: j['reply'] = ''; j['error'] = 'LLM API error: %s' % str(e)[:1500]
            j['status'] = 'done' if not j['error'] else 'error'; j['secs'] = round(time.time() - j['started'], 1)
        else:
            _claude(j, sid, skey)
    _finish(j, on_done)

def _claude(j, sid, skey):
        try:
            code, o, out, err = _call(j['text'], sid, j['model'], j['channel'])
            if sid and not o.get('result') and ('No conversation' in out + err or 'session' in err.lower()):
                log('resume failed, starting new session:', err[:200]); code, o, out, err = _call(j['text'], '', j['model'], j['channel'])
            if o.get('session_id'): state_set(skey, o['session_id'])
            j['reply'] = str(o.get('result') or '').strip()
            j['error'] = '' if (o and not o.get('is_error') and j['reply']) else (err or out or 'exit %s' % code)[-2000:]
            j['turns'] = o.get('num_turns'); j['cost_usd'] = o.get('total_cost_usd')
        except subprocess.TimeoutExpired: j['error'] = 'claude timed out after %ss' % CFG['claude_timeout_sec']
        except FileNotFoundError: j['error'] = 'claude CLI not found. Install Claude Code and log in first.'
        except Exception as e: j['error'] = 'error calling claude: %s' % e
        j['status'] = 'done' if not j['error'] else 'error'; j['secs'] = round(time.time() - j['started'], 1)

def _finish(j, on_done):
    log('AI DONE', j['id'], j['channel'], j['status'], '%ss' % j['secs'], (j['reply'] or j['error'])[:200].replace('\n', ' '))
    if j['channel'] == 'muse' and NOTIFY:
        NOTIFY('🟣 <b>%s → Muse</b> (%ss)\n%s' % (brain_name(), j['secs'], html.escape((j['reply'] or ('ERROR: ' + j['error']))[:600])))
    if on_done: on_done(j)

def engine():
    e = str(CFG.get('engine') or 'claude').lower()
    return e if e in ('claude', 'openai') else 'claude'

def brain_name(): return 'Claude' if engine() == 'claude' else (CFG.get('llm_model') or 'AI')

def submit(text, channel='muse', new_session=False, model='', on_done=None):
    jid = uuid.uuid4().hex[:8]
    j = dict(id=jid, channel=channel, status='queued', text=text[:100000], new=bool(new_session),
             model=model or (CFG.get('claude_model') if engine() == 'claude' else CFG.get('llm_model')) or '',
             reply='', error='', t=time.time(), secs=None)
    JOBS[jid] = j
    for k, v in list(JOBS.items()):
        if time.time() - v['t'] > 86400: JOBS.pop(k, None)
    log('CLAUDE IN', jid, channel, '[%s]' % (j['model'] or 'default'), '|', text[:300].replace('\n', ' '))
    if channel == 'muse' and NOTIFY: NOTIFY('🟣 <b>Muse → %s</b> [%s]\n%s' % (brain_name(), jid, html.escape(text[:400])))
    threading.Thread(target=_work, args=(j, on_done), daemon=True).start()
    return j

def wait(j, secs):
    end = time.time() + secs
    while time.time() < end and j['status'] in ('queued', 'running'): time.sleep(0.5)

def view(j):
    d = {k: j.get(k) for k in ('id', 'status', 'model', 'reply', 'error', 'secs', 'turns', 'cost_usd')}
    if j['status'] in ('queued', 'running'): d['note'] = 'Claude is working. Poll GET /v1/claude/%s again in 20-60 s.' % j['id']
    return d
