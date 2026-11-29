# telegram_bot.py - Telegram side of the bridge (long polling, no webhook, no extra libraries):
#  * notifies the owner about Muse <-> Claude traffic
#  * approve / deny buttons for Muse shell commands and file writes
#  * the owner can chat with Claude Code directly from Telegram
import html, json, threading, time, urllib.request
import approvals, claude_runner
from common import CFG, api_key, enabled, log, public_url, state_set

TOKEN = (CFG.get('telegram_bot_token') or '').strip()
OWNER = CFG.get('telegram_owner_id') or ''
API = 'https://api.telegram.org/bot%s/' % TOKEN

def call(method, data, timeout=40):
    req = urllib.request.Request(API + method, data=json.dumps(data).encode('utf-8'), method='POST',
                                 headers={'Content-Type': 'application/json'})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode('utf-8'))

def send(chat, text, html_mode=False, buttons=None):
    if not TOKEN or not chat: return False
    ok = True
    for i in range(0, max(1, len(text)), 4000):
        d = {'chat_id': int(chat), 'text': text[i:i + 4000] or '(empty)', 'disable_web_page_preview': True}
        if html_mode: d['parse_mode'] = 'HTML'
        if buttons and i + 4000 >= len(text): d['reply_markup'] = {'inline_keyboard': buttons}
        try: ok = call('sendMessage', d).get('ok') and ok
        except Exception as e: log('telegram send error:', e); ok = False
    return ok

def notify(text_html): return send(OWNER, text_html, html_mode=True)

def ask(jid, text_html):
    return send(OWNER, text_html, html_mode=True, buttons=[[
        {'text': '✅ Run', 'callback_data': 'ok:' + jid}, {'text': '❌ Deny', 'callback_data': 'no:' + jid}],
        [{'text': '🔒 Deny + LOCK Muse', 'callback_data': 'lock:' + jid}]])

HELP = ('Commands:\n/status - bridge status\n/new - start a new Claude conversation (Telegram)\n/newmuse - reset Muse\'s Claude conversation\n'
        '/lock - block Muse from the bridge\n/unlock - allow Muse again\n/key - show the Muse API key and URL\n'
        '/chrome [tab text] - 15-min link to control Chrome from your phone (if enabled)\nAny other text goes to Claude Code.')

def on_message(m):
    chat = str(m['chat']['id']); text = (m.get('text') or '').strip()
    if not OWNER:
        send(chat, 'Your Telegram chat id is %s.\nPut it in config.json as "telegram_owner_id" and restart the bridge.' % chat); return
    if chat != OWNER: log('ignored message from non-owner chat', chat); return
    if not text: return
    cmd = text.split()[0].lower().split('@')[0]
    if cmd in ('/start', '/help'): send(chat, HELP); return
    if cmd == '/status':
        send(chat, 'Bridge: %s\nAI engine: %s (%s)\nMuse access: %s\nPermission: %s\nPublic URL: %s' % (
            'running', claude_runner.engine(), claude_runner.brain_name(), 'ON' if enabled() else 'LOCKED',
            claude_runner.perm(), public_url() or '(not set)')); return
    if cmd == '/new':
        state_set('session_telegram', None); state_set('history_telegram', None); send(chat, 'New conversation started.'); return
    if cmd == '/newmuse':
        state_set('session_muse', None); state_set('history_muse', None); send(chat, 'Muse conversation reset.'); return
    if cmd == '/lock': state_set('enabled', False); approvals.deny_all(); send(chat, '🔒 Muse is locked out. /unlock to allow again.'); return
    if cmd == '/unlock': state_set('enabled', True); send(chat, '🔓 Muse can use the bridge again.'); return
    if cmd == '/key':
        u = public_url() or '(no public URL yet)'
        send(chat, 'Muse setup:\nOpenAPI: %s/openapi.json\nGuide: %s/guide\nAPI key (Bearer): %s\n\nDelete this message after copying.' % (u, u, api_key())); return
    if cmd == '/chrome':
        if not CFG.get('chrome_remote'): send(chat, 'chrome_remote is disabled in config.json.'); return
        import chrome_remote as CR
        s = CR.new_session(text[len('/chrome'):].strip())
        send(chat, '🖐 Control Chrome (expires in 15 min):\n%s/remote?t=%s' % (public_url() or 'http://127.0.0.1:%s' % CFG['port'], s['tok'])); return
    send(chat, '⏳ %s is working…' % claude_runner.brain_name())
    claude_runner.submit(text, channel='telegram',
                         on_done=lambda j: send(chat, j['reply'] or ('Error: ' + j['error'])))

def on_callback(cq):
    chat = str(cq.get('message', {}).get('chat', {}).get('id', ''))
    try: call('answerCallbackQuery', {'callback_query_id': cq['id']})
    except Exception: pass
    if chat != OWNER: return
    action, _, jid = (cq.get('data') or '').partition(':')
    if action == 'lock':
        approvals.decide(jid, 'no'); state_set('enabled', False); approvals.deny_all(); res = 'denied + Muse LOCKED (/unlock to undo)'
    else: res = approvals.decide(jid, action, notify=lambda t: send(OWNER, t))
    send(chat, 'Job %s: %s' % (jid, res))

def loop():
    if not TOKEN: log('telegram: no bot token, Telegram features disabled'); return
    offset = 0
    log('telegram: polling started', '(owner not set: send any message to the bot to get your chat id)' if not OWNER else '')
    while True:
        try:
            r = call('getUpdates', {'offset': offset, 'timeout': 30, 'allowed_updates': ['message', 'callback_query']}, timeout=40)
            for u in r.get('result', []):
                offset = u['update_id'] + 1
                try:
                    if 'message' in u: on_message(u['message'])
                    elif 'callback_query' in u: on_callback(u['callback_query'])
                except Exception as e: log('telegram handler error:', e)
        except Exception as e:
            log('telegram poll error:', str(e)[:200]); time.sleep(5)

def start():
    claude_runner.NOTIFY = notify if (TOKEN and OWNER) else None
    approvals.ASK = ask if (TOKEN and OWNER) else None
    threading.Thread(target=loop, daemon=True).start()
