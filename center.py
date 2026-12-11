#!/usr/bin/python3
"""Activity Dashboard data: prints ONE JSON snapshot (pages, agents, usage) for the menu-bar app.
Local files, `ps` and `lsof` only. It never calls a model and never uses the network: a link is only handed to Chrome."""
import calendar, datetime, html, json, os, re, subprocess, sys, tempfile, threading, time
from pathlib import Path
sys.dont_write_bytecode = True   # no __pycache__ beside the app for the import below
from tasks import key, sift   # tasks.py, beside this file: the ledger's own check of a row
import checklist as todo      # checklist.py, beside this file: the same for the AI's own checklist

HOME = Path.home()
PAGES = HOME / 'hushredact-review/pages'
ROOTS = (PAGES, HOME / 'Desktop')
OPEN_ONCE = HOME / '.local/bin/open-once'
CLAUDE, CODEX = HOME / '.claude', HOME / '.codex'
STATE = HOME / '.claude.json'   # only cachedUsageUtilization is used, and the account id, to see whose reading it is
CACHE = HOME / 'Library/Caches/TrackingCenter/usage.json'
# The four buttons. Each opens its page ONLINE, always (the owner's word of 8 Dec 2026): no button opens a local file.
# `source` is the name pattern of the local file an online page is published from; a copy with a new date is picked up by
# itself. That file gives "Decisions" its number (its line "Needs you (N)"), stays out of "Other pages", and a tab still
# showing it becomes the online page's tab.
# The security status lives online only, so it has no source. Edit here: the app runs this file on every refresh, no rebuild.
PRIMARY = (
    dict(key='app', title='App status', url='https://claude.ai/artifact/K3vHZGEDgUtZGHTdqppkKF', source='HushSuite-Status-*.html', what='Whole-app status'),
    dict(key='security', title='Security', url='https://claude.ai/artifact/8etQDsz6DNRKD55kga8fjH', source='', what='Security status'),
    dict(key='needs', title='Decisions', url='https://claude.ai/artifact/JkKxMeKPgH5AZn8gjB8p5E', source='Needs-You-Status-*.html', what='Decisions that wait for you'),
    dict(key='qa', title='QA', url='https://claude.ai/artifact/ShdFc8akvEMJBNmf7kWPr3', source='QA-Status-*.html', what='QA report with screenshots'),
)
LINKS = {b['url'] for b in PRIMARY}   # the only links this program ever opens
TASKS = Path(__file__).resolve().with_name('tasks.json')   # the ledger tasks.py keeps: which item of the status page was sent to whom
CHECKLIST = Path(__file__).resolve().with_name('checklist.json')   # the ledger checklist.py keeps: the AI's current tasks
CHECK_SAYS = dict(waiting='Waiting for you', doing='Doing now', todo='Not started', later='Later', done='Done')   # in the order they are listed
TASK_SAYS = dict(reopened='New issues after test', open='Not done', done='Done')   # in the order they are listed; the words stand in for the dot's colour
DONE_STAYS = 14 * 86400   # a done task is listed for this long; it stays in the file
# Limits come per model for Claude, and as ONE Codex plan that Astra and GPT-6 share.
MODELS = (('fable', 'Fable'), ('opus', 'Opus'), ('astra', 'Astra'), ('gpt-6', 'GPT-6'))
SHARED = 'Shared by ' + ' and '.join(name for _, name in MODELS[2:])   # the line beneath the Codex row
KEEP_DAYS = 7            # Codex runs older than this are not looked at
OLD_READING = 3 * 3600   # a limit reading older than this is shown in grey, as the last number on record, with when it was read
QUIET = 600              # a helper or a run that wrote nothing for this long is not called working


# ---------- small helpers ----------

def safe(path):
    def allowed(p):
        parts = p.parts
        return not any(s.lower().startswith(('private', '.env', '.phala-secrets'))
                       for i, s in enumerate(parts) if not (i == 1 and parts[:3] == ('/', 'private', 'tmp')))
    return allowed(Path(path)) and allowed(Path(path).resolve())

def read_json(path):
    try:
        value = json.loads(Path(path).read_text()) if safe(path) else {}
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}

def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
        f.write(text)
    os.replace(f.name, path)

def ago(seconds):
    m = max(0, int(seconds // 60))
    return f'{m} min' if m < 100 else f'{m // 60} h' if m < 2880 else f'{m // 1440} d'

def back(seconds):
    return 'just now' if seconds < 60 else ago(seconds) + ' ago'

def clock(epoch, now):
    t, hm = time.localtime(epoch), time.strftime('%H:%M', time.localtime(epoch))
    for shift, word in ((0, ''), (-86400, 'yesterday '), (86400, 'tomorrow ')):
        if t[:3] == time.localtime(now + shift)[:3]: return word + hm
    return f"{time.strftime('%a', t)} {t.tm_mday} {time.strftime('%b', t)} {hm}"

def soon(epoch, now):
    """A coming time in few words: "22:30", "tomorrow 07:29", "Mon 07:29" within the week, else with its date."""
    days = (datetime.date.fromtimestamp(epoch) - datetime.date.fromtimestamp(now)).days
    return time.strftime('%a %H:%M', time.localtime(epoch)) if 2 <= days <= 6 else clock(epoch, now)

def label(model):
    m = str(model or '').lower()
    names = dict(MODELS, sonnet='Sonnet', haiku='Haiku')
    return next((names[k] for k in ('fable', 'opus', 'sonnet', 'haiku', 'astra', 'gpt-6') if k in m), str(model or '') or 'Agent')


# ---------- pages ----------

def decisions(path):
    """How many decisions a page holds for Ali: the number in its "Needs you (N)" heading. A page that fills that heading by
    script keeps its rows in a data block, and the rows with a decision are counted; any other page says the number in its text."""
    try:
        text = Path(path).read_text(errors='replace')
        m = re.search(r'<script id="data" type="application/json">(.*?)</script>', text, re.S)
        rows = json.loads(m.group(1)) if m else None
    except (OSError, ValueError):
        return 0
    if isinstance(rows, list): return sum(1 for r in rows if isinstance(r, dict) and r.get('decision'))
    said = re.search(r'Needs you \((\d+)\)', text)
    return int(said.group(1)) if said else 0

def page_title(path):
    try:
        with open(path, 'rb') as h: head = h.read(16384).decode('utf-8', 'replace')
    except OSError:
        head = ''
    m = re.search(r'<title[^>]*>(.*?)</title>', head, re.S | re.I)
    return (' '.join(html.unescape(m.group(1)).split()) if m else '') or Path(path).stem.replace('-', ' ')

def is_page(p):
    return p.suffix.lower() in ('.html', '.htm') and safe(p) and p.is_file()

def newest(copies):
    """The live copy of a page: the one changed last; within the same second the first (the pages folder comes first)."""
    return max(copies, key=lambda p: int(p.stat().st_mtime), default=None)

def answering(roots, errors, wait=2.0, look=os.listdir):
    """The folders that answer in time. macOS holds the first read of the Desktop until its permission question is answered
    (it asks again after a rebuild of the app), and a folder that waits must not hold up the agents and the usage rows."""
    live = []
    for root in roots:
        def tried(root=root):
            try: look(root)
            except OSError: pass   # a folder that cannot be read has answered; pages() names it
        probe = threading.Thread(target=tried, daemon=True); probe.start(); probe.join(wait)
        if probe.is_alive(): errors.append(f'{root} does not answer. macOS may be asking whether Activity Dashboard may read it: answer "Allow". Its pages are left out until then.')
        else: live.append(root)
    return live

def source(b, roots):
    """The local file a button's online page is published from: the one with the latest date in its name, or None."""
    found = [c for root in roots for c in root.glob(b['source']) if is_page(c)] if b['source'] else []
    return max(found, key=lambda c: (c.name, int(c.stat().st_mtime)), default=None)

def pages(now, errors):
    primary = []; shown = set(); roots = answering(ROOTS, errors)
    for b in PRIMARY:   # a button opens its link; its number is counted in the local source, since nothing is fetched
        try: local = source(b, roots)
        except OSError: local = None   # it went away while it was looked at
        n = decisions(local) if local and b['key'] == 'needs' else 0
        if local: shown.add(local.name)
        tip = (f"{n} decision{'' if n == 1 else 's'} wait for you" if n else b['what']) + ' · online page'
        if b['key'] == 'needs' and not local: tip += ' · no number, because its local page was not found'
        primary.append(dict(key=b['key'], title=b['title'], path=b['url'], badge=n, tip=tip))
    groups = {}
    for root in roots:
        try: entries = sorted(root.iterdir())
        except OSError as e:
            errors.append(f'Cannot read {root}: {e.strerror}'); continue
        for p in entries:
            if p.name not in shown and is_page(p): groups.setdefault(p.name, []).append(p)
    others = []
    for name, copies in groups.items():
        try: p = newest(copies); st = p.stat()
        except OSError: continue
        title = page_title(p)
        others.append((st.st_birthtime, dict(title=title if len(title) <= 60 else title[:59].rstrip() + '…', path=str(p),   # a menu row stays short
                       tip=f'{title}\n{name}\ncreated {clock(st.st_birthtime, now)} · updated {clock(st.st_mtime, now)}')))
    others.sort(key=lambda x: (x[0], x[1]['path']), reverse=True)   # newest created on top
    return dict(primary=primary, others=[row for _, row in others])

def task_rows(ledger, now):
    """The "Tasks" part from the ledger's good rows: those with new issues first, then not done, then done; in each group the newest change first.
    label heads the part and says what is left."""
    rows = []
    for t in ledger:
        n, status = t['n'], t['status']; sent, changed = (datetime.datetime.fromisoformat(t[k]).timestamp() for k in ('sent', 'changed'))
        if status == 'done' and now - changed > DONE_STAYS: continue   # out of the list, still in the file
        rows.append(((list(TASK_SAYS).index(status), -changed), dict(
            id=json.dumps(key(t)), title=brief(t['title'], 90), scope=t['scope'], to=t['to'], status=status, says=TASK_SAYS[status],
            path=PRIMARY[0]['url'], anchor=f'item-{n}',   # a click opens the status page at this item
            tip=f"{t['title']}\n{TASK_SAYS[status]} · item {n} · {t['to']}\nsent {clock(sent, now)} · changed {clock(changed, now)}\nA click opens the status page at this item")))
    rows = [row for _, row in sorted(rows, key=lambda x: x[0])]
    count = {status: sum(r['status'] == status for r in rows) for status in TASK_SAYS}
    parts = [f'{count[status]} {words}' for status, words in (('reopened', 'with new issues'), ('open', 'not done')) if count[status]] or ['all done']
    return dict(label=' · '.join(['Sent to people'] + parts), rows=rows,
                tip=' · '.join(f'{words}: {count[status]}' for status, words in TASK_SAYS.items()) + f'\nA done task is listed for {DONE_STAYS // 86400} days')

def good_rows(path, check, name, errors):
    """A row the ledger's own check refuses is left out, and one line says so: neither it nor a broken file may blank the popover."""
    try: ledger = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError: ledger = []   # nothing in it yet: the app shows no such part
    except (OSError, ValueError, RecursionError): ledger = None
    listed = isinstance(ledger, list); good, bad = check(ledger) if listed else ([], True)
    if bad: errors.append(f"The {name} {'has a damaged row' if listed else 'cannot be read'} (menubar/center/{path.name})")
    return good

def tasks(now, errors): return task_rows(good_rows(TASKS, sift, 'task list', errors), now)

def check_rows(ledger, now):
    """The "Current tasks" part: what waits for him, what is being done, what is not done, then what was done lately."""
    when = lambda r, k: datetime.datetime.fromisoformat(r[k]).timestamp()
    kept = sorted((r for r in ledger if r['status'] != 'done' or now - when(r, 'changed') <= DONE_STAYS), key=todo.order)
    done = sum(r['status'] == 'done' for r in kept); active = sum(r['status'] != 'later' for r in kept)   # a later task is neither done nor undone
    return dict(label='Current tasks' + (f' · {done} of {active} done' if active else ''), rows=[
        dict(id=r['id'], words=r['words'], result=r.get('result', ''), writer=r.get('result_by', ''), by=r.get('by', []), title=r['title'], status=r['status'], until=r.get('until', ''), says=CHECK_SAYS[r['status']],
             tip=f"{CHECK_SAYS[r['status']]} · added {clock(when(r, 'added'), now)} · changed {clock(when(r, 'changed'), now)}\nA click shows the result") for r in kept])

def checks(now, errors): return check_rows(good_rows(CHECKLIST, todo.sift, 'checklist', errors), now)

def open_page(target, anchor=''):
    if target in LINKS:   # one of the configured links, never a link from anywhere else
        local = next((source(b, answering(ROOTS, [])) for b in PRIMARY if b['url'] == target), None)   # open-once turns a tab showing this local copy into the link's tab
        place = f'#{anchor}' if re.fullmatch(r'item-\d+', anchor or '') else ''   # a task: the status page at its item
        subprocess.run([str(OPEN_ONCE), target + place] + ([str(local)] if local else []), check=True, timeout=15); return
    p = Path(target)
    if p.parent not in ROOTS or not is_page(p):
        raise ValueError('not a page from the pages folder or the Desktop')
    subprocess.run([str(OPEN_ONCE), str(p)], check=True, timeout=15)


# ---------- agents ----------

def processes():
    env = {**os.environ, 'TZ': 'UTC', 'LC_ALL': 'C'}
    run = lambda args: subprocess.run(args, capture_output=True, text=True, timeout=5, env=env).stdout
    found = {}
    for line in run(['/bin/ps', '-axo', 'pid=,stat=,lstart=,comm=']).splitlines():
        p = line.split(None, 7)
        if len(p) == 8 and Path(p[7]).name in ('codex', 'claude') and 'Z' not in p[1]:
            found[int(p[0])] = {'family': Path(p[7]).name, 'start': ' '.join(p[2:7]), 'stopped': 'T' in p[1], 'files': []}
    codex = [str(pid) for pid, proc in found.items() if proc['family'] == 'codex']
    if codex:
        pid = None
        try: listed = run(['/usr/sbin/lsof', '-nP', '-a', '-p', ','.join(codex), '-Fpn'])
        except (OSError, subprocess.SubprocessError): listed = ''   # slow: this time without the Codex runs
        for line in listed.splitlines():
            if line.startswith('p'): pid = int(line[1:])
            if pid in found and line.startswith('n') and line.endswith('.jsonl') and safe(line[1:]):
                found[pid]['files'].append(Path(line[1:]))
    return found

def records(path):
    # Bounded read: the first records plus the latest ones; half-written lines are skipped.
    try:
        with open(path, 'rb') as h:
            data = h.read(262144)
            if h.seek(0, 2) > len(data):
                h.seek(max(len(data), h.tell() - 1048576)); data += b'\n' + h.read()
    except OSError:
        return
    for line in data.splitlines():
        try: obj = json.loads(line)
        except (ValueError, UnicodeError): continue
        if isinstance(obj, dict): yield obj

def rollout_state(path):
    job = {'cwd': '', 'model': '', 'ended': False, 'active': False, 'task': ''}
    for o in records(path):
        p = o.get('payload') or {}; typ = o.get('type')
        if not isinstance(p, dict): continue
        if typ == 'session_meta': job['cwd'] = str(p.get('cwd') or '')
        if typ == 'turn_context': job['model'] = str(p.get('model') or job['model'])
        if typ == 'event_msg' and p.get('type') in ('task_started', 'task_complete', 'task_completed', 'turn_aborted'):
            job['ended'] = p['type'] != 'task_started'; job['active'] = True
        if typ == 'response_item' and (p.get('role') == 'assistant' or p.get('type') in ('function_call', 'custom_tool_call')):
            job['active'] = True
            if p.get('role') == 'assistant' and p.get('phase') == 'final': job['ended'] = True
        if typ == 'response_item' and p.get('role') == 'user':
            job['ended'] = False; job['active'] = True
            said = ' '.join(b.get('text') or '' for b in p.get('content') or [] if isinstance(b, dict)) if isinstance(p.get('content'), list) else ''
            if not said.lstrip().startswith('<'): job['task'] = job['task'] or own_words(said)   # the first request; Codex's own blocks start with a tag
    return job

def tail_model(path):
    try:
        with open(path, 'rb') as h:
            h.seek(max(0, os.path.getsize(path) - 1048576)); tail = h.read()
    except OSError:
        return ''
    found = re.findall(rb'"model":"((?:claude|gpt)[^"]{1,60})"', tail)
    return found[-1].decode('utf-8', 'replace') if found else ''

def helper_live(meta, written, parent_start, now):
    """A background helper counts as running while Claude Code has not marked it finished or stopped."""
    if written < parent_start - 5 or meta.get('finished'): return False
    if meta.get('stoppedByUser') or meta.get('sweptByStop'):
        return bool(meta.get('revivedAt')) and now - written < QUIET   # stopped, then sent on again
    return True

def last_reply(path):
    """The words of a chat's last own message, from the end of its record file. Text only: never what a tool put out."""
    # shortcut: only the last 256 KB are read, so a message with more than that written after it gives no line; read further back if a chat shows none
    try:
        with open(path, 'rb') as h:
            h.seek(max(0, os.path.getsize(path) - 262144)); tail = h.read()
    except OSError:
        return ''
    for line in reversed(tail.splitlines()):
        if b'"assistant"' not in line: continue   # cheap filter before parsing: tool output can be very long
        try: o = json.loads(line)
        except (ValueError, UnicodeError): continue
        if not isinstance(o, dict) or o.get('type') != 'assistant' or o.get('isSidechain') or not isinstance(o.get('message'), dict): continue
        content = o['message'].get('content')
        text = '\n'.join(b['text'] for b in content if isinstance(b, dict) and b.get('type') == 'text' and isinstance(b.get('text'), str)) if isinstance(content, list) else ''
        if text.strip(): return text
    return ''

def own_words(text):
    """A request as one line of the words that were typed: pasted or injected blocks, links, e-mails and key-like words are left out."""
    text = re.sub(r'<([\w-]+)[^>]*>.*?</\1>', ' ', str(text), flags=re.S)
    text = ' '.join(re.sub(r'\S+@\S+|\w+://\S+|\S{24,}', ' ', text).split()).strip('"\'“” ')
    return text[:1].upper() + text[1:]

def topic(path):
    """What a chat is on now, read locally from the end of its record file: the owner's newest request that says something (20 characters
    or more of his own words, shown in quotes), else the title Claude Code gave the chat, else nothing. A chat's name can be days old and mislead."""
    # shortcut: only the last 1 MB is read, and "says something" is a length; with neither in reach the row falls back to the chat's name
    try:
        with open(path, 'rb') as h:
            h.seek(max(0, os.path.getsize(path) - 1048576)); tail = h.read()
    except OSError:
        return ''
    title = ''
    for line in reversed(tail.splitlines()):
        if b'"kind":"human"' not in line and b'"type":"ai-title"' not in line: continue   # cheap filter before parsing
        try: o = json.loads(line)
        except (ValueError, UnicodeError): continue
        if not isinstance(o, dict) or o.get('isSidechain'): continue
        if o.get('type') == 'ai-title': title = title or brief(own_words(o.get('aiTitle') or ''))
        if o.get('type') == 'user' and (o.get('origin') or {}).get('kind') == 'human' and isinstance(o.get('message'), dict):
            said = o['message'].get('content')
            if isinstance(said, list): said = ' '.join(b['text'] for b in said if isinstance(b, dict) and isinstance(b.get('text'), str))
            said = own_words(said or '')
            if len(said) >= 20: return '“' + brief(said, 50) + '”'   # in quotes: his words, not a title
    return title

def sentences(text):
    """A chat message as plain sentences: code blocks left out, markdown marks removed; a heading or a list item is one of its own."""
    out = []
    for line in re.sub(r'```.*?(?:```|\Z)', ' ', text, flags=re.S).splitlines():
        heading = line.lstrip().startswith('#')
        line = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', line)             # a link keeps its words
        line = re.sub(r'^\s*(?:#+|>+|[-*+]|\d+[.)])\s+', '', line)         # heading, quote and list marks
        line = ' '.join(re.sub(r'\*\*|__|`|(?<!\w)[*_]|[*_](?!\w)', '', line).replace('|', ' ').split())
        if not re.search(r'\w', line): continue
        out += re.split(r'(?<=[.!?])\s+', line + (':' if heading and line[-1] not in '.!?:' else ''))
    return out

def brief(text, limit=60):
    """A text in about `limit` characters: its whole sentences where they fill half of that or more, else cut at a word."""
    if len(text) <= limit: return text
    end = max((m.end() for m in re.finditer(r'[.!?](?=\s)', text[:limit + 1])), default=0)
    return text[:end] if end >= limit // 2 else text[:limit].rsplit(' ', 1)[0].rstrip(' ,;:') + '…'

def waits(status, waiting_for, reply, since, now):
    """A chat that is not busy: where it is listed and one short line on it. Returns (group, stopped at a prompt, short line,
    line for the tooltip). It waits for Ali when it is stopped at a prompt in mid-task, or when its last message asks
    something (a sentence that ends in a question mark): the line is that prompt or question, which heads its row, so it
    may fill two lines. A turn that ended with no question leaves the chat idle: the line is how its last message begins."""
    # shortcut: a question is known only by its question mark, so one asked without it is listed as idle; widen the rule if real questions get missed
    if status == 'waiting':
        reason = ' '.join(str(waiting_for or '').split()) or 'stopped at a prompt'
        return 'waiting', True, brief(reason[:1].upper() + reason[1:], 110), f'Stopped at a prompt since {clock(since, now)}: {reason}.'
    said = sentences(reply); asked = [s for s in said if re.search(r'\?["\')\]]*$', s)]
    if asked: return 'waiting', False, brief(asked[-1], 110), f'Its turn ended {clock(since, now)}. It asks: {asked[-1][:300]}'
    return 'idle', False, brief(' '.join(said)), f'Its turn ended {clock(since, now)} and it asked nothing.'

def tagged(row):
    """A row: the model that the app can show as a coloured tag leaves the words ("Opus helper · started ..." becomes "Started ...")."""
    m = re.match(f"({'|'.join(todo.MODELS)}) (?:chat|helper|run) · (.)(.*)", row['meta'], re.I | re.S)
    return dict(row, by=[m[1].lower()], meta=m[2].upper() + m[3]) if m else row

def agents(now):
    """Every row: `what` heads it, `meta` is the dimmer line beneath; `name` is a chat's session name, shown small beside what it is on;
    `sub` marks a row that belongs to the chat above it. A time always says what it counts from."""
    procs = processes()
    chats, codex, paused = [], [], []
    def chat(reg_path):
        reg = read_json(reg_path); proc = procs.get(reg.get('pid'))
        if not proc or proc['family'] != 'claude': return
        if ' '.join(str(reg.get('procStart') or '').split()) != proc['start']: return   # same pid, other process
        sid = str(reg.get('sessionId') or '')
        if not re.fullmatch(r'[\w-]+', sid): return
        started = (reg.get('startedAt') or 0) / 1000 or now
        logs = sorted((CLAUDE / 'projects').glob(f'*/{sid}.jsonl'), key=lambda p: p.stat().st_mtime)
        who = label(tail_model(logs[-1])) if logs else 'Claude'
        name = str(reg.get('name') or Path(str(reg.get('cwd') or '')).name or 'Claude chat')
        since = (reg.get('statusUpdatedAt') or 0) / 1000 or started
        on = topic(logs[-1]) if logs else ''
        c = dict(started=started, name=name, busy=[], quiet=[], ask=None, state='paused', says='frozen',
                 head=dict(id='chat-' + sid, what=on or name, name=name if on else '', by=[who.lower()] if who.lower() in todo.MODELS else [],
                           tip=f"{name}\n{who} chat in {reg.get('cwd') or '?'} · started {clock(started, now)}"))
        chats.append(c)
        if proc['stopped']: c['head']['tip'] += '\nThe process is frozen (stopped).'; return
        if reg.get('status') == 'busy':
            c.update(state='busy', says=f'this turn: {ago(now - since)}')
        else:
            reply = last_reply(logs[-1]) if logs and reg.get('status') != 'waiting' else ''   # a prompt names its own reason
            group, hot, note, line = waits(reg.get('status'), reg.get('waitingFor'), reply, since, now)
            c['head']['tip'] += '\n' + line + (f'\nIts last reply begins: {note}' if group == 'idle' and note else '')
            c.update(state=group, since=since, says='waits for you' if group == 'waiting' else f'last reply {back(now - since)}')
            if group == 'waiting':   # prompts first, then the longest wait; what it asks heads the row
                c['ask'] = dict(c['head'], what=note, name='', hot=hot, order=(not hot, since))
        # the parent link: Claude Code keeps a helper's record in the folder of the chat that started it, <chat>/subagents/ (its meta file's
        # toolUseId is the Agent call in that chat's record; seen on the real session of 10 Dec 2026). A helper's own helpers lie there too.
        for log in logs:
            for meta_path in (log.parent / sid / 'subagents').glob('*.meta.json'):
                helper = meta_path.with_name(meta_path.name[:-len('.meta.json')] + '.jsonl')
                try: st = helper.stat()
                except OSError: continue
                if st.st_mtime < started - 5: continue      # cheap filter before reading the meta file
                meta = read_json(meta_path)
                if not helper_live(meta, st.st_mtime, started, now): continue
                model = label(meta.get('model') or tail_model(helper))
                what = ' '.join(str(meta.get('description') or 'Helper').split())
                what = re.sub(rf'^{re.escape(model)}\s*:\s*', '', what, flags=re.I) or what
                what = what[:1].upper() + what[1:]
                quiet = now - st.st_mtime
                busy = quiet < QUIET
                c['busy' if busy else 'quiet'].append(tagged(dict(id='helper-' + helper.stem, what=what, sub=True, born=st.st_birthtime, model=model,
                    meta=f'{model} helper · ' + (f'started {back(now - st.st_birthtime)}' if busy else f'no recent activity, {ago(quiet)}'),
                    tip=f"{what}\n{model}" + (f" · effort {meta['effort']}" if meta.get('effort') else '') +
                        f" · helper of {name} · started {clock(st.st_birthtime, now)}\nLast activity {ago(quiet)} ago")))
    def skipping(look, *args):   # one chat or run that went away or is damaged must not take the others with it
        try: look(*args)
        except Exception as e: print(f'left out: {args}: {type(e).__name__}: {e}', file=sys.stderr)
    for reg_path in sorted((CLAUDE / 'sessions').glob('*.json')): skipping(chat, reg_path)
    def run(path, proc):
        job = rollout_state(path); st = path.stat(); busy = now - st.st_mtime < QUIET
        if job['ended'] or not job['active'] or 'auto-review' in job['model'].lower(): return
        born = st.st_birthtime; who = label(job['model']); place = Path(job['cwd']).name
        state = 'frozen' if proc['stopped'] else f'started {back(now - born)}' if busy else f'no recent activity, {ago(now - st.st_mtime)}'
        (paused if proc['stopped'] else codex).append(tagged(dict(id='codex-' + path.stem[-12:], what=brief(job['task']) or place or 'Codex run', born=born,
            meta=f'{who} run · {state}' + (f' · in {place}' if job['task'] and place else ''),
            tip=f"Codex run in {job['cwd'] or '?'}\n{job['model'] or 'Codex'} · started {clock(born, now)}")))
    for proc in procs.values():
        for path in proc['files']:
            if proc['family'] == 'codex' and '/sessions/' in str(path): skipping(run, path, proc)
    # who is in charge: the chat that started most of the helpers still listed is the main one
    helpers = lambda c: len(c['busy']) + len(c['quiet'])
    main = max(chats, key=helpers, default=None)
    if main and not helpers(main): main = None
    working, idle, waiting, frozen = [], [], [], []
    for c in sorted(chats, key=lambda c: (c is not main, c['started'])):
        role = 'Main chat' if c is main else 'Other chat' if main else 'Chat'
        head = dict(c['head'], meta=f"{role} · {c['says']}")
        if c['ask']: waiting.append(dict(c['ask'], meta=f"{role} · {c['name']} · waiting {ago(now - c['since'])}"))
        if c['state'] == 'paused': frozen.append(head); continue
        rows = sorted(c['busy'], key=lambda r: r['born'])
        if c['quiet']:   # folded: one calm row, the names in the hover text
            quiet = sorted(c['quiet'], key=lambda r: r['born'])
            rows.append(dict(id='fold-' + head['id'], what=f"{len(quiet)} idle helper{'s' * (len(quiet) > 1)}", sub=True, meta=brief(', '.join(r['what'] for r in quiet), 55),
                             tip='Idle does not mean finished.\n' + '\n'.join(f"{r['what']} · {r['model']} · {r['meta'][:1].lower()}{r['meta'][1:]}" for r in quiet)))
        if c['ask']: rows = [dict(r, meta=f"{r['meta']} · {c['name']}") for r in rows]   # its own row is under "Needs you", so its helpers name it
        (working if c['state'] == 'busy' or c['busy'] else idle).extend([head] * (not c['ask']) + rows)
    waiting.sort(key=lambda r: r['order']); codex.sort(key=lambda r: r['born']); paused.sort(key=lambda r: r['born'])
    bare = lambda rows: [{k: v for k, v in r.items() if k not in ('order', 'born', 'model')} for r in rows]
    return dict(working=bare(working), waiting=bare(waiting), idle=bare(idle), paused=bare(frozen + paused), codex=bare(codex))


# ---------- usage: what Codex recorded ----------

def stamp(ts): return calendar.timegm(time.strptime(ts[:19], '%Y-%m-%dT%H:%M:%S'))   # records are written in UTC

def codex_line(line, entry):
    if b'"token_count"' not in line[:240]: return
    try:
        o = json.loads(line); p = o['payload']; rl = p.get('rate_limits'); e = stamp(o['timestamp'])
        if o['type'] != 'event_msg' or p['type'] != 'token_count' or not isinstance(rl, dict): return
    except (ValueError, TypeError, KeyError, AttributeError): return
    if rl.get('primary') or rl.get('secondary'):
        entry['plan'] = dict(at=e, primary=rl.get('primary'), secondary=rl.get('secondary'))
    if rl.get('rate_limit_reached_type'):
        entry['refused'] = dict(at=e, type=str(rl['rate_limit_reached_type']))
    if isinstance(rl.get('credits'), dict):
        entry['credits'] = dict(at=e, has=rl['credits'].get('has_credits'), unlimited=rl['credits'].get('unlimited'), balance=rl['credits'].get('balance'))

def scan(path, entry):
    """Read only the bytes added since the last run; a half-written last line waits for the next run."""
    size = os.path.getsize(path)
    if entry.get('off', 0) > size: entry.clear()   # the file was replaced: read it again from the start
    off = entry.get('off', 0)
    if off == size: return
    with open(path, 'rb') as h:
        h.seek(off)
        for line in h:
            if not line.endswith(b'\n'): break
            off += len(line)
            codex_line(line, entry)
    entry['off'] = off

def gather(roots, known, since):
    files = {}
    for root in roots:
        for folder, _, names in os.walk(root):
            for path in (os.path.join(folder, name) for name in names if name.endswith('.jsonl')):
                try:
                    if os.path.getmtime(path) < since or not safe(path): continue
                    entry = known.get(path) if isinstance(known.get(path), dict) else {}
                    scan(path, entry)
                except OSError:
                    continue
                files[path] = entry
    return files


# ---------- usage: limit readings ----------

def iso_epoch(text):
    try: return datetime.datetime.fromisoformat(re.sub(r'\.\d+', '', str(text)).replace('Z', '+00:00')).timestamp()
    except ValueError: return None

def own_run(path, signed):
    """Is this Codex run surely of the account that is signed in now? Only a `codex exec` run that began after the sign-in is: it is one
    process and one account. The desktop app runs on through a sign-in, and a copied file says nothing by its own date, so the run's own first record is read."""
    try:
        with open(path, 'rb') as h: first = json.loads(h.readline(4 << 20))
        return first['type'] == 'session_meta' and first['payload'].get('originator') == 'codex_exec' and stamp(first['payload']['timestamp']) >= signed
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError): return False

def claude_rows(state):
    """The Claude limit rows, each with the time it was read (`at`): what Claude Code last fetched and stored. Claude Code writes into the
    reading whose account it is; one that is not the signed-in account's, or does not say, gives no row."""
    cached = state.get('cachedUsageUtilization'); who = state.get('oauthAccount')
    cached = cached if isinstance(cached, dict) else {}; mine = who.get('accountUuid') if isinstance(who, dict) else None
    util = cached.get('utilization') if mine and cached.get('accountUuid') == mine else None
    rows = []; read_at = (cached.get('fetchedAtMs') or 0) / 1000
    if isinstance(util, dict):
        for r in util.get('limits') or []:
            if not isinstance(r, dict) or not isinstance(r.get('percent'), (int, float)) or r.get('kind') == 'spend': continue
            scope = r.get('scope') or {}
            if scope.get('surface'): continue    # a limit of another product surface, not of a model
            rows.append(dict(kind=str(r.get('kind')), used=float(r['percent']), resets=iso_epoch(r.get('resets_at')),
                             model=str((scope.get('model') or {}).get('display_name') or ''), at=read_at))
        if not rows:   # older shape: one object per window
            for key, kind, model in (('five_hour', 'session', ''), ('seven_day', 'weekly_all', ''), ('seven_day_opus', 'weekly_scoped', 'Opus')):
                w = util.get(key)
                if isinstance(w, dict) and isinstance(w.get('utilization'), (int, float)):
                    rows.append(dict(kind=kind, used=float(w['utilization']), resets=iso_epoch(w.get('resets_at')), model=model, at=read_at))
    return rows

def window_name(row):
    return {'weekly_all': 'week, all Claude models', 'session': '5-hour window'}.get(row['kind']) or \
        (f"week, {row['model']} only" if row['kind'] == 'weekly_scoped' else row['kind'].replace('_', ' '))

def reading(left, week, resets, at, now):
    """One limit in the words and the colour of its row.
    level: 'ok' above 30% left, 'low' from 10 to 30, 'critical' below 10 or full. old: read more than OLD_READING ago
    (a full limit is never old: it stays full until its reset). under: the notes for the dimmer line beneath the row:
    when an old number was read, and the reset wherever the sentence does not name it."""
    until = soon(resets, now) if resets else ''
    if left <= 0:
        return dict(left=0.0, text='Limit reached' + (f' · resets {until}' if until else ''), level='critical', old=False, under=[], at=at)
    percent = round(left * 100); level = 'critical' if percent < 10 else 'low' if percent <= 30 else 'ok'
    if now - at > OLD_READING:   # said as what it is: the last number on record
        return dict(left=left, text=f'Last recorded: {percent}% left', level=level, old=True, under=[f'Read {clock(at, now)}'] + ([f'Resets {until}'] if until else []), at=at)
    return dict(left=left, text=f'{percent}% left' + (' this week' if week else f' until {until}' if until else ''), level=level, old=False,
                under=[f'Resets {until}'] if week and until else [], at=at)

def claude_limit(fam, rows, now):
    """The tightest limit that applies to this model. Returns (reading or None, tooltip lines)."""
    if not rows: return None, ['Limit: Claude Code has stored no reading on this Mac.']
    live = [r for r in rows if (not r['model'] or r['model'].lower().startswith(fam)) and (r['resets'] is None or now < r['resets'])]
    if not live: return None, [f"Limit: a new window began after the last reading ({clock(max(r['at'] for r in rows), now)}); not read yet."]
    top = max(live, key=lambda r: r['used'])
    got = reading(max(0.0, 1 - top['used'] / 100), top['kind'].startswith('weekly'), top['resets'], top['at'], now)
    lines = [f"Limit ({window_name(r)}): {r['used']:g}% used" + (f", resets {clock(r['resets'], now)}" if r['resets'] else '') for r in live]
    lines.append(f"Read {clock(top['at'], now)}" + ('; more has been used since, so at most this much is left.' if got['old'] else '.'))
    return got, lines

def codex_windows(plan):
    out = []
    for key in ('primary', 'secondary'):
        w = (plan or {}).get(key)
        if not isinstance(w, dict) or not isinstance(w.get('used_percent'), (int, float)): continue
        resets = w.get('resets_at')
        if resets is None and isinstance(w.get('resets_in_seconds'), (int, float)): resets = plan['at'] + w['resets_in_seconds']
        minutes = w.get('window_minutes') or 0
        name = '5-hour window' if minutes == 300 else 'week' if minutes == 10080 else f'{minutes // 60}-hour window' if minutes else 'window'
        out.append(dict(name=name, used=float(w['used_percent']), resets=resets))
    return out

def codex_limit(plan, refused, credits, now):
    """What the last Codex runs on this Mac recorded: one plan for all Codex models. Returns (reading or None, tooltip lines)."""
    wins = codex_windows(plan)
    live = [w for w in wins if w['resets'] is None or now < w['resets']]
    lines = [f"Limit ({w['name']}): {w['used']:g}% used" + (f", resets {clock(w['resets'], now)}" if w['resets'] else '') for w in live]
    lines += [f"The {w['name']} reset {clock(w['resets'], now)} (it was {w['used']:g}% used)." for w in wins if w not in live]
    if plan: lines.append(f"Read from the last Codex run on this Mac, {clock(plan['at'], now)}.")
    if credits and credits.get('has') is False and not credits.get('unlimited'): lines.append('No extra credits.')
    elif credits and credits.get('balance') not in (None, ''): lines.append(f"Credits: {credits['balance']}.")
    block = [w for w in live if w['used'] >= 100]     # a full window that has not reset yet
    if refused and (not plan or refused['at'] >= plan['at']):
        lines.append(f"Refused {clock(refused['at'], now)}: {refused['type'].replace('_', ' ')}.")
        then = [w for w in wins if w['resets'] is None or refused['at'] < w['resets']]
        if not then:    # refused with no plan window to wait for
            return dict(left=0.0, text='out of credits', level='critical', old=False, under=[]), lines
        full = max(then, key=lambda w: w['used'])   # credits are only asked for once a plan window is full
        if full in live and full not in block: block.append(full)
    if block:
        return reading(0.0, False, max(w['resets'] or 0 for w in block) or None, plan['at'], now), lines
    if not live: return None, lines or ['No Codex run recorded on this Mac in the last week.']
    top = max(live, key=lambda w: w['used'])
    return reading(max(0.0, 1 - top['used'] / 100), top['name'] == 'week', top['resets'], plan['at'], now), lines

def codex_plan(known, now):
    """The state of the Codex plan, and what was read of each run's file, for the next time."""
    codex = gather([CODEX / 'sessions', CODEX / 'archived_sessions'], known, now - KEEP_DAYS * 86400)
    # The last sign-in: when Codex's sign-in file was last put there (the change time, which a copied file cannot bring along). The file is never
    # opened, it holds the tokens. Codex also writes it to renew a token, which hides a good reading until the next run: better than another account's.
    try: signed = (CODEX / 'auth.json').stat().st_ctime
    except OSError: signed = float('inf')   # signed out
    def newest(key):
        for path, e in sorted(((p, e) for p, e in codex.items() if isinstance(e.get(key), dict)), key=lambda x: -x[1][key]['at']):
            if e[key]['at'] < signed: return None
            if own_run(path, signed): return e[key]
    return codex, codex_limit(newest('plan'), newest('refused'), newest('credits'), now)

def usage_row(key, name, got, tip, about='', hint=''):
    """One row: a name, a bar for what is left, one short sentence, and a dimmer line beneath (sub), which starts with `about`.
    got: a reading, or None when there is none; hint: what would give one."""
    got = got or dict(left=None, text='no reading yet', level='', old=False, under=[hint])
    under = [part for part in [about] + got['under'] if part]
    return dict(key=key, name=name, read=got.get('at', 0), left=got['left'], text=got['text'], level=got['level'], stale=got['old'], tip='\n'.join(tip),
                sub=' · '.join(under[:1] + [part[:1].lower() + part[1:] for part in under[1:]]))

def usage_rows(fable, opus, codex):
    """The rows from three (reading or None, tooltip lines). Fable and Opus are one row while they would say the same.
    read: when the newest reading was taken, so that Refresh can tell whether it brought one."""
    rows = [usage_row(name.lower(), name, got, [name] + lines, hint='Type /usage in a Claude Code chat to get one') for name, (got, lines) in (('Fable', fable), ('Opus', opus))]
    if all(rows[0][k] == rows[1][k] for k in ('left', 'text', 'sub')): rows = [dict(rows[0], key='claude', name='Claude', tip=rows[0]['tip'] + '\n' + rows[1]['tip'])]
    rows.append(usage_row('codex', 'Codex', codex[0], ['Codex, as it recorded its plan on this Mac'] + codex[1], SHARED, 'start a Codex run to get one'))
    return dict(rows=rows, read=max(r['read'] for r in rows))

def usage(now):
    cache = read_json(CACHE); known = cache.get('codex') if cache.get('v') == 2 and isinstance(cache.get('codex'), dict) else {}
    was = json.dumps(cache, sort_keys=True)   # taken first: reading changes the cache's entries in place
    try: files, codex = codex_plan(known, now)
    except Exception:
        if not known: raise                    # nothing was cached, so the cache is not the cause
        files, codex = codex_plan({}, now)     # a damaged cache: read the records again, which replaces it
    if json.dumps(dict(v=2, codex=files), sort_keys=True) != was: atomic(CACHE, json.dumps(dict(v=2, codex=files)))
    limits = claude_rows(read_json(STATE))
    return usage_rows(claude_limit('fable', limits, now), claude_limit('opus', limits, now), codex)


# ---------- output ----------

def snapshot(now):
    errors = []
    def part(make, name, fallback=None):   # None: the app keeps what it had. The limits never stay: they may be another account's by now
        try: return make()
        except Exception as e:   # one broken source must not blank the whole popover
            errors.append(f'The {name} could not be read ({type(e).__name__}: {e})'); return fallback
    return dict(pages=part(lambda: pages(now, errors), 'pages'), tasks=part(lambda: tasks(now, errors), 'tasks'), checks=part(lambda: checks(now, errors), 'checklist'),
                agents=part(lambda: agents(now), 'agents'), usage=part(lambda: usage(now), 'usage', dict(rows=[], read=0)), errors=errors, demo=False,
                at=time.strftime('%H:%M', time.localtime(now)))

def printed(data):   # half an emoji, as a cut-off text can hold, would make the whole snapshot unreadable for the app
    return json.dumps(data, ensure_ascii=False).encode('utf-8', 'replace')

def demo(kind):
    """Made-up sample data for the pictures in shots/. Never shown by the running app."""
    prim = [dict(key=b['key'], title=b['title'], path='/sample', badge=n, tip='sample') for b, n in zip(PRIMARY, (0, 0, 12, 0))]
    others = [dict(title=t, path=f'/sample/{i}', tip=t) for i, t in enumerate((
        'Run evidence, 4 December', 'Questions', 'Why the editor stays in JavaScript', 'Architecture and decisions',
        'Wordmark studies', 'Sentence highlights', 'Three questions about Jev', 'Talk and slash commands'))]
    now = time.mktime((2026, 12, 8, 11, 34, 0, 0, 0, -1)); week = time.mktime((2026, 12, 14, 7, 29, 0, 0, 0, -1)); yesterday = 18 * 3600 + 660
    def bars(*three):   # per row: the share left, is the weekly limit the tight one, when it resets, how long ago it was read
        return usage_rows(*((reading(left, weekly, resets, now - read, now) if left is not None else None, ['sample']) for left, weekly, resets, read in three))   # the same words as the real rows
    task = lambda n, title, scope, to, status, days: dict(n=n, title=title, scope=scope, to=to, status=status, **{
        k: datetime.datetime.fromtimestamp(now - d * 86400).astimezone().isoformat(timespec='seconds') for k, d in (('sent', days + 3), ('changed', days))})
    sent = [task(48, 'Export gate: partial pages are held back', 'Word files with tables', 'Aman', 'reopened', 0),
            task(131, 'Windows installer starts on a clean PC', '', 'Bharat', 'open', 1), task(96, 'Price page: three worked examples', '', 'Ali', 'done', 2)]
    if kind == 'many':
        sent += [task(60 + i, f'Scanned pages: check lane {i + 1}', 'second pass' if i % 4 == 0 else '', ('Bharat', 'Aman', 'Ali')[i % 3], 'open', 2 + i) for i in range(9)]
    long = 'The internet sign is in the menu bar now. It shows what comes in and what goes out, and turns into a red crossed-out sign when nothing gets through.\n\nWhat was checked:\n' + ''.join(f'{i}. Step {i} was tried in light and in dark, and it looked right both times.\n' for i in range(1, 25)) + '\nThe page with all pictures: https://claude.ai/artifact/sample-page and, not a link, http://example.com or <b>bold</b>.'
    listed = check_rows([dict(id=i, title=t, words='Can we add very small icon for the internet speed?\nAnd it should become red when internet disconnected.', result=long if i == 0 else '', **(dict(result_by='sonnet') if i == 0 else {}),
        by=[['opus', 'sonnet'], ['opus'], [], ['astra', 'opus', 'fable'], ['fable'], ['astra'], [], ['astra']][i], status=s, **(dict(until='Astra has credits') if s == 'later' else {}), added='2026-12-08T09:00:00', changed='2026-12-08T10:00:00') for i, (t, s) in enumerate((
        ('Internet sign in the menu bar', 'done'), ('New name for the dashboard', 'doing'), ('End or keep the rented graphics card', 'waiting'), ('Look for tools that keep long chats on track', 'todo'),
        ('Review the export gate', 'todo'), ('Test the Windows installer on a clean PC and write down every question it asks', 'todo'), ('Price page', 'done'), ('Second opinion on the export gate', 'later')))], now)
    row = lambda i, what, who, role, started, more='': dict(id=str(i), what=what, tip=what, meta=f'{who} {role} · started {started} ago' + (f' · {more}' if more else ''))
    if kind == 'none':
        return dict(pages=dict(primary=prim, others=others), tasks=task_rows([], now), checks=check_rows([], now), agents=dict(working=[], waiting=[], idle=[], paused=[], codex=[]),
                    usage=bars((None, True, week, 60), (None, True, week, 60), (0.22, False, now + 10 * 3600 + 360, 60)), errors=[], demo=True, at='')
    helper = lambda *a: dict(tagged(row(*a)), sub=True)
    work = [dict(id='0', what='“Get the trial build ready for the testers”', name='hushredact-migration', by=['opus'], meta='Main chat · this turn: 2 min', tip='hushredact-migration'),
            helper(1, 'Build the sealed PDF online experiment', 'Fable', 'helper', '41 min'),
            helper(2, 'Investigate what still blocks removing Docling from the packaged app on Windows', 'Fable', 'helper', '38 min'),
            helper(3, 'Review of the export gate fragment rule', 'Opus', 'helper', '22 min')]
    if kind == 'many':
        work += [helper(10 + i, f'Lane {i + 1}: check the edge cases of the scanned pages', 'Fable' if i % 3 else 'Opus', 'helper', f'{i + 2} min') for i in range(14)]
    work += [dict(id='fold-0', what='2 idle helpers', sub=True, meta='Phala test preparation, Price page examples', tip='Idle does not mean finished.'),
             dict(id='5', what='Yoga videos handoff page', name='ali-5c', by=['opus'], meta='Other chat · this turn: 6 min', tip='ali-5c')]
    return dict(pages=dict(primary=prim, others=others), tasks=task_rows(sent, now), checks=listed,
                agents=dict(working=work, codex=[tagged(dict(row(4, 'Second opinion on the export gate rule', 'Astra', 'run', '6 min', 'in wt-sec-48')))],
                            waiting=[dict(id='7', what='Approve Bash: run the export tests', meta='Other chat · pdf-craft-review · waiting 12 min', by=['fable'], tip='pdf-craft-review', hot=True),
                                     dict(id='8', what='Should the price table stay on the first page, or move below the three examples once the new pictures are in?',
                                          meta='Other chat · site-copy · waiting 2 h', by=['opus'], tip='site-copy', hot=False)],
                            idle=[dict(id='6', what='Three wordmark studies', name='wordmark-studies', by=['fable'], meta='Other chat · last reply 40 min ago', tip='wordmark-studies')],
                            paused=[dict(id='9', what='night-main', meta='Astra run · frozen', tip='night-main')]),
                usage=bars((0.42, True, week, yesterday), (0.71, True, week, yesterday), (0.0, False, now + 4 * 3600, 60)),   # two numbers read yesterday at 17:23
                errors=[], demo=True, at='')


def selftest():
    import shutil
    now = time.mktime((2026, 12, 8, 17, 30, 0, 0, 0, -1))
    assert [ago(s) for s in (59, 60 * 14, 60 * 99, 60 * 100, 86400 * 3)] == ['0 min', '14 min', '99 min', '1 h', '3 d'] and back(59) == 'just now' and back(61) == '1 min ago'
    assert clock(now - 600, now) == '17:20' and clock(now - 86400, now) == 'yesterday 17:30' and clock(now + 6 * 86400, now) == 'Mon 14 Dec 17:30'
    assert label('claude-sonnet-5-5') == 'Sonnet' and label('opus') == 'Opus' and label('') == 'Agent'
    # helpers: finished, stopped, sent on again, left over from an earlier run of the chat
    assert helper_live({}, now - 30, now - 3600, now) and helper_live({}, now - 5000, now - 9000, now)
    assert not helper_live({'finished': True}, now - 30, now - 3600, now) and not helper_live({}, now - 7200, now - 3600, now)
    assert not helper_live({'stoppedByUser': True}, now - 30, now - 3600, now) and helper_live({'stoppedByUser': True, 'revivedAt': 1}, now - 30, now - 3600, now)
    # a chat that is not busy: stopped at a prompt; a turn that ended with a question; a turn that ended with none (idle)
    assert waits('waiting', 'approve Bash: run the tests', 'x?', now - 420, now)[:3] == ('waiting', True, 'Approve Bash: run the tests') and waits('waiting', None, '', now, now)[2] == 'Stopped at a prompt'
    reply = '## Done\n\nThe **build** passes and `center.py` has its test.\n\n```sh\nls ?\n```\n- See [the page](https://x.y/z?a=1) for more.\n\nShould I restart the app now? I can also wait.'
    assert sentences(reply) == ['Done:', 'The build passes and center.py has its test.', 'See the page for more.', 'Should I restart the app now?', 'I can also wait.']
    assert waits('idle', None, reply, now - 600, now)[:3] == ('waiting', False, 'Should I restart the app now?')
    assert waits('idle', None, reply.split('Should')[0], now, now)[:3] == ('idle', False, 'Done: The build passes and center.py has its test.')
    assert waits('idle', None, '', now, now)[:3] == ('idle', False, '') and waits('idle', None, 'See https://x.y/z?a=1 for it.', now, now)[0] == 'idle'
    long = 'The export of the scanned pages now keeps every table cell in its place, and the red boxes sit on the words.'
    assert brief(long) == 'The export of the scanned pages now keeps every table cell…' and brief('Done. ' + long) == 'Done. The export of the scanned pages now keeps every table…'
    assert brief('It works on all eleven pages now. ' + long) == 'It works on all eleven pages now.'
    # a question heads its row and may fill two lines (about 110 characters); the start of an idle chat's reply stays one line
    assert waits('idle', None, long[:-1] + '?', now, now)[2] == long[:-1] + '?' and waits('idle', None, long, now, now)[2] == brief(long)
    assert waits('idle', None, long[:-1] + ', also on the pages that were scanned twice?', now, now)[2] == long[:-1] + '…'
    assert [soon(now + s, now) for s in (5 * 3600, 86400, 5 * 86400, 9 * 86400)] == ['22:30', 'tomorrow 17:30', 'Sun 17:30', 'Thu 17 Dec 17:30']
    # a limit in words: green above 30% left, amber from 10 to 30, red below 10 or full; old after three hours, but never when full.
    # Beneath its row: the reset, unless the sentence names it; an old number is the last one on record, with when it was read
    week = now + 5 * 86400
    say = lambda left, wk=True, at=now - 60: (lambda r: (r['text'], r['level'], r['old'], r['under']))(reading(left, wk, week if wk else now + 5 * 3600, at, now))
    assert say(0.97) == ('97% left this week', 'ok', False, ['Resets Sun 17:30']) and [say(x)[1] for x in (0.31, 0.30, 0.10, 0.09)] == ['ok', 'low', 'low', 'critical']
    assert say(0.4, False) == ('40% left until 22:30', 'ok', False, []) and say(0.0, False, now - 9 * 3600) == ('Limit reached · resets 22:30', 'critical', False, [])
    assert say(0.97, True, now - 25 * 3600) == ('Last recorded: 97% left', 'ok', True, ['Read yesterday 16:30', 'Resets Sun 17:30'])
    assert say(0.4, False, now - 4 * 3600) == ('Last recorded: 40% left', 'ok', True, ['Read 13:30', 'Resets 22:30'])
    assert usage_row('x', 'X', reading(0.97, True, week, now - 25 * 3600, now), ['tip'], 'Shared by A and B')['sub'] == 'Shared by A and B · read yesterday 16:30 · resets Sun 17:30'
    assert usage_row('x', 'X', None, ['a', 'b']) == dict(key='x', name='X', read=0, left=None, text='no reading yet', level='', stale=False, tip='a\nb', sub='')
    # Claude: the tightest live row wins; an old reading is marked; a row whose window ended is no reading
    rows = lambda at: [dict(kind='weekly_all', used=3.0, resets=week, model='', at=at), dict(kind='weekly_scoped', used=40.0, resets=week, model='Fable', at=at)]
    got = lambda fam, at=now - 60, when=now: claude_limit(fam, rows(at), when)[0]
    assert (got('fable')['left'], got('fable')['text'], got('fable')['old']) == (0.6, '60% left this week', False) and got('opus')['left'] == 0.97
    assert got('opus', now - 25 * 3600)['old'] and got('opus', now - 60, week + 1) is None and claude_limit('opus', [], now)[0] is None
    state = {'oauthAccount': {'accountUuid': 'a'}, 'cachedUsageUtilization': {'fetchedAtMs': 5000, 'accountUuid': 'a', 'utilization': {'seven_day': {'utilization': 12, 'resets_at': '2026-12-14T01:59:59.525919+00:00'}, 'limits': None}}}
    assert claude_rows(state) == [dict(kind='weekly_all', used=12.0, resets=calendar.timegm((2026, 12, 14, 1, 59, 59)), model='', at=5.0)] and claude_rows({}) == []
    # Codex: plain reading; full window; the same after its reset; a refusal with nothing to wait for
    plan = lambda p, s, at: dict(at=at, primary=dict(used_percent=p, window_minutes=300, resets_at=now + 900), secondary=dict(used_percent=s, window_minutes=10080, resets_at=week))
    none = dict(at=now - 50, has=False, unlimited=False, balance=None)
    cx = lambda *a, when=now: (lambda r: r and (r['left'], r['text'], r['level'], r['old'], r['under']))(codex_limit(*a, when)[0])
    assert cx(plan(40, 22, now - 60), None, none) == (0.6, '60% left until 17:45', 'ok', False, [])
    assert cx(plan(40, 22, now - 5 * 3600), None, none)[3] is True                                             # no run since: an old reading
    assert cx(plan(100, 22, now - 60), dict(at=now - 50, type='workspace_owner_credits_depleted'), none) == (0.0, 'Limit reached · resets 17:45', 'critical', False, [])
    assert cx(plan(97, 22, now - 60), dict(at=now - 50, type='x'), none)[1] == 'Limit reached · resets 17:45'   # refused before the 100% was recorded
    after = codex_limit(plan(100, 22, now - 60), dict(at=now - 50, type='x'), none, now + 1000)
    assert (after[0]['left'], after[0]['text']) == (0.78, '78% left this week') and any('5-hour window reset' in l for l in after[1]) and 'No extra credits.' in after[1]
    assert cx(None, dict(at=now - 50, type='x'), none)[1] == 'out of credits' and codex_limit(None, None, None, now)[0] is None
    assert cx(plan(40, 22, now - 600), dict(at=now - 900, type='x'), none)[1] == '60% left until 17:45'        # a refusal before the last good reading is history
    # incremental scan: a half-written line left for the next run, a replaced file read again
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    box = Path(tempfile.mkdtemp(dir=CACHE.parent))   # in the app's own cache folder: a place the safe-path rule accepts
    real = {k: globals()[k] for k in ('ROOTS', 'CLAUDE', 'CODEX', 'STATE', 'CACHE', 'OPEN_ONCE', 'TASKS', 'CHECKLIST', 'processes', 'newest')}
    try:
        tc = lambda at, used: json.dumps({'timestamp': at, 'type': 'event_msg', 'payload': {'type': 'token_count', 'rate_limits': {'primary': {'used_percent': used}, 'credits': {'has_credits': False},
                                           'rate_limit_reached_type': 'workspace_owner_credits_depleted' if used > 90 else None}}}, separators=(',', ':')) + '\n'
        f = box / 'a.jsonl'; g = box / 'r.jsonl'; g.write_text(tc('2026-12-08T05:41:49.794Z', 91) + '{"token_count": half\n[1]\n' + tc('2026-12-08T05:42:49.794Z', 12)[:60])
        e2 = {}; scan(g, e2); assert e2['plan']['primary']['used_percent'] == 91 and e2['refused'] == dict(at=stamp('2026-12-08T05:41:49'), type='workspace_owner_credits_depleted') and e2['credits']['has'] is False
        with g.open('a') as h: h.write(tc('2026-12-08T05:42:49.794Z', 12)[60:])
        scan(g, e2); assert e2['plan']['primary']['used_percent'] == 12 and e2['off'] == g.stat().st_size
        g.write_text(tc('2026-12-08T05:43:49.794Z', 5)); scan(g, e2); assert e2['plan']['primary']['used_percent'] == 5 and 'refused' not in e2; f.write_text('')
        # pages: title, fallback title, decision count
        page = box / 'My-Page-2026.html'
        page.write_text('<html><head><title> A &amp; B\n page </title></head><script id="data" type="application/json">[{"n":1,"decision":{"title":"x"}},{"n":2},{"n":3,"decision":null}]</script>')
        assert page_title(page) == 'A & B page' and decisions(page) == 1
        page.write_text('<html>no title'); assert page_title(page) == 'My Page 2026' and decisions(page) == 0
        page.write_text('<h1>Questions for you</h1><p hidden>Needs you (15)</p>'); assert decisions(page) == 15   # no data block: the number is in the text
        page.write_text('<p>Needs you (9)</p><script id="data" type="application/json">[{"decision": 1}, {}]</script>'); assert decisions(page) == 1   # a data block counts first
        page.write_text('<html>no title')
        os.utime(f, (now - 60, now - 60)); os.utime(g, (now, now)); os.utime(page, (now, now))
        assert newest([f, g, page]) == g and newest([page, f, g]) == page and newest([]) is None
        # From here this Mac's folders are swapped for the box, and open-once for a command that only notes what it was handed.
        noted = box / 'open-once'; noted.write_text('#!/bin/sh\nprintf "%s|" "$@" >> "$0.log"; echo >> "$0.log"\n'); noted.chmod(0o755)
        globals().update(ROOTS=(box / 'pages', box / 'Desktop'), CLAUDE=box / 'claude', CODEX=box / 'codex', STATE=box / 'state.json',
                         CACHE=box / 'cache/usage.json', OPEN_ONCE=noted, TASKS=box / 'tasks.json', CHECKLIST=box / 'checklist.json')
        # the buttons open their links, always; only "Decisions" has a number, read from its local source page
        for root in ROOTS: root.mkdir()
        errs = []; app, sec, needs, qa = (b['url'] for b in PRIMARY)
        buttons = lambda got: [(b['path'], b['badge']) for b in got['primary']]
        got = pages(now, errs)
        assert buttons(got) == [(app, 0), (sec, 0), (needs, 0), (qa, 0)] and 'no number' in got['primary'][2]['tip'] and not got['others'] and not errs
        data = lambda *rows: '<title>S</title><script id="data" type="application/json">' + json.dumps(rows) + '</script>'
        status = ROOTS[0] / 'HushSuite-Status-2026-11-26.html'; status.write_text(data({'decision': {'t': 1}}, {'decision': {'t': 2}}, {}))
        older = ROOTS[0] / 'Needs-You-Status-2026-12-07.html'; older.write_text(data({'decision': {'t': 1}}))
        newer = ROOTS[1] / 'Needs-You-Status-2026-12-08.html'; newer.write_text(data({'decision': {'t': 1}}, {'decision': {'t': 2}}, {'decision': {'t': 3}}, {}))
        os.utime(newer, (now - 9000, now - 9000))   # the date in the name decides, not the time of the last change
        copy = ROOTS[1] / 'HushRedact-Security-Status-2026-12-07.html'; copy.write_text('<title>' + 'A local security copy ' * 4 + '</title>')
        got = pages(now, errs)
        assert buttons(got) == [(app, 0), (sec, 0), (needs, 3), (qa, 0)] and got['primary'][2]['tip'].startswith('3 decisions wait for you') and not errs
        assert [b['title'] for b in got['primary']] == ['App status', 'Security', 'Decisions', 'QA']
        # "Other pages": the source pages of the buttons stay out; an older page and a local security copy are listed
        assert sorted(o['path'] for o in got['others']) == sorted([str(older), str(copy)]), got['others']
        other = next(o for o in got['others'] if o['path'] == str(copy))
        assert len(other['title']) == 60 and other['title'].endswith('…') and other['tip'].startswith(('A local security copy ' * 4).strip() + '\n')
        # a folder that does not answer is left out and named, and the other one is still read; a folder that cannot be read has answered
        held = threading.Event(); errs = []
        assert answering(ROOTS, errs, 0.05, lambda root: root == ROOTS[1] and held.wait(5)) == [ROOTS[0]]
        assert len(errs) == 1 and errs[0].startswith(f'{ROOTS[1]} does not answer.'), errs
        held.set(); errs = []
        assert answering(ROOTS + (box / 'missing',), errs) == list(ROOTS) + [box / 'missing'] and not errs
        # opening: a link is handed to open-once with its local source, so that a tab still showing that file becomes the link's tab
        open_page(app); open_page(sec); open_page(needs); open_page(str(older))
        assert Path(f'{noted}.log').read_text().splitlines() == [f'{app}|{status}|', f'{sec}|', f'{needs}|{newer}|', f'{older}|']
        for refused in ('https://example.com/', sec + '/x', str(f), str(ROOTS[0] / 'missing.html'), app + '#item-7'):
            try: open_page(refused)
            except ValueError: continue
            raise AssertionError(f'opened {refused}')
        # a task's click: the status link at its item, with the local source as before; any other place in a link is dropped
        Path(f'{noted}.log').unlink(); open_page(app, 'item-134'); open_page(app, 'item-13;4'); open_page(sec, 'top')
        assert Path(f'{noted}.log').read_text().splitlines() == [f'{app}#item-134|{status}|', f'{app}|{status}|', f'{sec}|']
        # the tasks: no ledger, no rows; new issues first, then not done, then done, the newest change first in each group;
        # a task done more than 14 days ago is left out of the list (and nothing here writes to the ledger)
        said = []; assert tasks(now, said) == dict(label='Sent to people · all done', rows=[], tip='New issues after test: 0 · Not done: 0 · Done: 0\nA done task is listed for 14 days') and not said
        iso = lambda days: datetime.datetime.fromtimestamp(now - days * 86400).astimezone().isoformat(timespec='seconds')
        sent = lambda n, to, state, days, scope='': dict(n=n, title=f'Item {n}', scope=scope, to=to, status=state, sent=iso(days + 1), changed=iso(days))
        TASKS.write_text(json.dumps([sent(5, 'Ali', 'done', 13.9), sent(6, 'Ali', 'done', 14.1), sent(7, 'Bharat', 'open', 3), sent(8, 'Aman', 'open', 1, 'second pass'),
                                     sent(9, 'Aman', 'reopened', 2), sent(7, 'Aman', 'done', 0)]))
        before = TASKS.read_bytes(); got = tasks(now, said)
        assert [(r['id'], r['status'], r['anchor']) for r in got['rows']] == [('[9, "aman", ""]', 'reopened', 'item-9'), ('[8, "aman", "second pass"]', 'open', 'item-8'),
            ('[7, "bharat", ""]', 'open', 'item-7'), ('[7, "aman", ""]', 'done', 'item-7'), ('[5, "ali", ""]', 'done', 'item-5')], got['rows']
        assert got['label'] == 'Sent to people · 1 with new issues · 2 not done' and got['tip'].startswith('New issues after test: 1 · Not done: 2 · Done: 2\n')
        assert TASKS.read_bytes() == before and not said
        # the folded row names what is left: new issues first; no red without a task with new issues; "all done" when nothing is left
        folded = lambda *rows: task_rows(list(rows), now)['label']
        assert folded(sent(1, 'Ali', 'open', 1), sent(2, 'Ali', 'open', 1), sent(3, 'Ali', 'done', 1)) == 'Sent to people · 2 not done'
        assert folded(sent(1, 'Ali', 'reopened', 1), sent(3, 'Ali', 'done', 1)) == 'Sent to people · 1 with new issues' and folded(sent(3, 'Ali', 'done', 1)) == 'Sent to people · all done'
        first = got['rows'][0]; second = got['rows'][1]
        # a long title is cut to two lines of the row (the view would give it four); the whole title is in the hover text
        wide = 'Export gate: ' + 'every cell of a merged table stays in its place, ' * 3; cut = task_rows([dict(sent(1, 'Ali', 'open', 1), title=wide)], now)['rows'][0]
        assert len(cut['title']) <= 90 and cut['title'].endswith('…') and cut['tip'].startswith(wide + '\n'), cut
        assert first['says'] == 'New issues after test' and first['path'] == app and first['tip'].startswith('Item 9\nNew issues after test · item 9 · Aman\nsent ')
        assert (second['scope'], second['to'], second['says'], got['rows'][3]['says']) == ('second pass', 'Aman', 'Not done', 'Done')
        got = snapshot(now); assert len(got['tasks']['rows']) == 5 and not [e for e in got['errors'] if 'tasks' in e]
        # two sub-pieces of one item for one person are two rows, each with its own id
        TASKS.write_text(json.dumps([sent(7, 'Bharat', 'open', 3, 'Word files'), sent(7, 'Bharat', 'done', 1, 'PDF files'), sent(7, 'Bharat', 'open', 2)]))
        assert [(r['id'], r['scope']) for r in tasks(now, said)['rows']] == [('[7, "bharat", ""]', ''), ('[7, "bharat", "word files"]', 'Word files'), ('[7, "bharat", "pdf files"]', 'PDF files')]
        # damaged rows (each kind the ledger's own check knows, and the same task twice): they are left out, the good rows stay, and ONE line says so, in plain words
        good = sent(7, 'Bharat', 'open', 3); other = sent(8, 'Aman', 'reopened', 1)
        TASKS.write_text(json.dumps([good, {**other, 'n': True}, {**other, 'title': None}, {**other, 'status': 'finished'}, {**other, 'sent': 'yesterday'}, 'a task', dict(good), other]))
        before = TASKS.read_bytes(); got = snapshot(now); line = 'The task list has a damaged row (menubar/center/tasks.json)'
        assert [r['id'] for r in got['tasks']['rows']] == ['[8, "aman", ""]', '[7, "bharat", ""]'] and [e for e in got['errors'] if 'task' in e.lower()] == [line], got['errors']
        assert got['tasks']['label'] == 'Sent to people · 1 with new issues · 1 not done' and TASKS.read_bytes() == before and got['usage']['rows']
        # a file that is no list of tasks at all: no row, one plain line, and the rest of the popover is still read
        for broken in ('[{"n": 1', '{"n": 1}', '"tasks"', '[' * 100000, '\ud83d'):
            TASKS.write_bytes(broken.encode('utf-8', 'surrogatepass')); got = snapshot(now)
            assert got['tasks']['rows'] == [] and [e for e in got['errors'] if 'task' in e.lower()] == ['The task list cannot be read (menubar/center/tasks.json)'], (broken[:9], got['errors'])
            assert got['usage']['rows'] and not [e for e in got['errors'] if 'Error' in e or 'could not be read (' in e]
        TASKS.unlink()
        # the checklist: nothing yet, no rows; waiting for him first, done last and gone after 14 days; his words, the result and the models go along; a damaged row costs only itself
        said = []; assert checks(now, said) == dict(label='Current tasks', rows=[]) and not said
        item = lambda i, state, days=1: dict(id=i, title=f'Item {i}', words=f'do  "{i}"', status=state, added=iso(days), changed=iso(days))
        CHECKLIST.write_text(json.dumps([item(0, 'done', 15), item(1, 'done'), item(2, 'todo'), {**item(3, 'doing'), 'result': 'Done so.', 'result_by': 'astra', 'by': ['opus', 'astra']}, item(4, 'waiting'), {**item(5, 'todo'), 'words': ''}, {**item(6, 'later'), 'until': 'Monday'}]))
        got = snapshot(now); rows = got['checks']['rows']
        assert [(r['id'], r['says']) for r in rows] == [(4, 'Waiting for you'), (3, 'Doing now'), (2, 'Not started'), (1, 'Done'), (6, 'Later')] and (rows[0]['until'], rows[4]['until']) == ('', 'Monday') and got['checks']['label'] == 'Current tasks · 1 of 4 done'
        assert (rows[0]['words'], rows[0]['result'], rows[0]['by'], rows[0]['writer'], rows[1]['result'], rows[1]['by'], rows[1]['writer']) == ('do  "4"', '', [], '', 'Done so.', ['opus', 'astra'], 'astra') and [e for e in got['errors'] if 'checklist' in e] == ['The checklist has a damaged row (menubar/center/checklist.json)'] and not got['tasks']['rows']
        CHECKLIST.write_text('{'); said = []; assert checks(now, said)['rows'] == [] and said == ['The checklist cannot be read (menubar/center/checklist.json)']
        CHECKLIST.unlink()
        # one page or chat that went away, or is damaged, does not take the others with it; with no list at all, the app is told to keep what it had
        pick = newest; globals()['newest'] = lambda copies: (_ for _ in ()).throw(FileNotFoundError()) if copies[0] == older else pick(copies)
        assert [o['path'] for o in pages(now, [])['others']] == [str(copy)] and len(pages(now, [])['primary']) == 4
        (CLAUDE / 'sessions').mkdir(parents=True); procs = {i: dict(family='claude', start='s', stopped=False, files=[]) for i in (1, 2, 3)}
        procs[4] = dict(family='codex', start='s', stopped=False, files=[Path('/x/sessions/gone.jsonl'), box / 'sessions/run-of-codex.jsonl'])
        (box / 'sessions').mkdir(); (box / 'sessions/run-of-codex.jsonl').write_text(json.dumps(dict(type='event_msg', payload=dict(type='task_started'))) + '\n' + json.dumps(dict(type='turn_context', payload=dict(model='gpt-6-astra'))) + '\n')
        for i, start in ((1, (now - 7200) * 1000), (2, 'damaged'), (3, (now - 60) * 1000)):
            (CLAUDE / f'sessions/{i}.json').write_text(json.dumps(dict(pid=i, procStart='s', sessionId=f's{i}', name=f'chat {i}', status='busy', startedAt=start, statusUpdatedAt=(now - 300) * 1000)))
        helpers = CLAUDE / 'projects/p/s1/subagents'; helpers.mkdir(parents=True); rec = lambda **kw: json.dumps(kw, separators=(',', ':')) + '\n'
        human = lambda text: rec(type='user', origin=dict(kind='human'), message=dict(content=text))
        (CLAUDE / 'projects/p/s1.jsonl').write_text(rec(model='claude-opus-5') + rec(type='ai-title', aiTitle='An old title') + human('first build the export gate, please, and test it')
            + human('"\n\n<pasted_content id="1">No migration is running. Mail a@b.co</pasted_content>\nso we must upgrade the dashboard to avoid such confusion, see https://x.y/z and key sk-abcdefghijklmnopqrstuvwxyz0123')
            + rec(type='user', origin=dict(kind='task-notification'), message=dict(content='<task-notification>a helper has finished its long work</task-notification>')) + human('yes go'))
        assert topic(CLAUDE / 'projects/p/s1.jsonl') == '“So we must upgrade the dashboard to avoid such…”', topic(CLAUDE / 'projects/p/s1.jsonl')
        (box / 'short.jsonl').write_text(rec(type='ai-title', aiTitle='Yoga handoff page') + human('ok same link?')); assert topic(box / 'short.jsonl') == 'Yoga handoff page' and topic(box / 'none.jsonl') == ''
        for name, silent in (('fresh', 5), ('silent', 900)):
            (helpers / f'agent-{name}.meta.json').write_text(json.dumps(dict(description=f'{name} helper', model='claude-fable-5'))); log = helpers / f'agent-{name}.jsonl'; log.write_text('{}'); os.utime(log, (now - silent, now - silent))
        os.utime(box / 'sessions/run-of-codex.jsonl', (now, now)); globals()['processes'] = lambda: procs
        def calm():   # the damaged chat 2 is named on stderr: not wanted in the test's output
            hush = sys.stderr; sys.stderr = open(os.devnull, 'w')
            try: return agents(now)
            finally: sys.stderr.close(); sys.stderr = hush
        got = calm()
        # a helper stands under the chat whose folder holds it, indented; idle helpers are one folded row; the chat with most helpers is the main one
        shown = lambda rows: [(r['what'], r.get('name', ''), r['meta'], r.get('by', []), r.get('sub', False)) for r in rows]
        assert shown(got['working']) == [('“So we must upgrade the dashboard to avoid such…”', 'chat 1', 'Main chat · this turn: 5 min', ['opus'], False), ('Fresh helper', '', 'Started just now', ['fable'], True),
                                         ('1 idle helper', '', 'Silent helper', [], True), ('chat 3', '', 'Other chat · this turn: 5 min', [], False)], shown(got['working'])
        assert got['idle'] == [] and shown(got['codex']) == [('Codex run', '', 'Started just now', ['astra'], False)], got
        assert 'Silent helper · Fable · no recent activity, 15 min' in got['working'][2]['tip'] and all(len(r['what']) <= 53 for r in got['working'])
        # a chat that asks something and still has helpers is listed once, under "Needs you": its helpers name it instead of standing under a second row of it
        (CLAUDE / 'sessions/1.json').write_text(json.dumps(dict(pid=1, procStart='s', sessionId='s1', name='chat 1', status='idle', startedAt=(now - 7200) * 1000, statusUpdatedAt=(now - 300) * 1000)))
        with open(CLAUDE / 'projects/p/s1.jsonl', 'a') as h: h.write(rec(type='assistant', message=dict(content=[dict(type='text', text='Shall I go on?')])))
        got = calm(); assert [r['id'] for r in got['waiting']] == ['chat-s1'] and not got['idle'], got
        assert shown(got['working']) == [('Fresh helper', '', 'Started just now · chat 1', ['fable'], True), ('1 idle helper', '', 'Silent helper · chat 1', [], True), ('chat 3', '', 'Other chat · this turn: 5 min', [], False)], shown(got['working'])
        globals()['processes'] = lambda: 1 / 0; got = snapshot(now); assert got['agents'] is None and got['pages']['primary'] and [e for e in got['errors'] if e.startswith('The agents could not be read')]
        shutil.rmtree(CLAUDE); globals().update(processes=real['processes'], newest=real['newest'])
        # the last own message of a chat: text only, the newest record that has any; a tool's output and a helper's words are passed over
        talk = box / 'talk.jsonl'; say = lambda **kw: json.dumps(kw) + '\n'
        talk.write_text(say(type='assistant', message={'content': [{'type': 'text', 'text': 'First answer.'}]})
                        + say(type='user', message={'content': [{'type': 'tool_result', 'content': 'tool output?'}]})
                        + say(type='assistant', message={'content': [{'type': 'thinking', 'thinking': 'hm?'}, {'type': 'text', 'text': 'It is **done**. Shall I go on?'}]})
                        + say(type='assistant', message={'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'ls ?'}}]})
                        + say(type='assistant', isSidechain=True, message={'content': [{'type': 'text', 'text': 'A helper speaks.'}]})
                        + say(type='system', content='turn ended') + '{"type":"assistant","message":{"content":[{"type":"text","text":"half wr')
        assert last_reply(talk) == 'It is **done**. Shall I go on?' and last_reply(box / 'missing.jsonl') == ''
        assert waits('idle', None, last_reply(talk), now, now)[:3] == ('waiting', False, 'Shall I go on?')
        # usage: Fable and Opus in one row while they say the same; an old reading is grey and says beneath when it was read
        reset = calendar.timegm((2026, 12, 14, 1, 59, 59))
        STATE.write_text(json.dumps({'oauthAccount': {'accountUuid': 'a'}, 'cachedUsageUtilization': {'fetchedAtMs': (now - 25 * 3600) * 1000, 'accountUuid': 'a', 'utilization': {'limits': [{'kind': 'weekly_all', 'percent': 3, 'resets_at': '2026-12-14T01:59:59+00:00'}]}}}))
        shown = lambda u: [(r['key'], r['name'], r['left'], r['text'], r['level'], r['stale'], r['sub']) for r in u['rows']]
        use = usage(now); old = f'Read {clock(now - 25 * 3600, now)} · resets {soon(reset, now)}'
        assert shown(use) == [('claude', 'Claude', 0.97, 'Last recorded: 97% left', 'ok', True, old),
                              ('codex', 'Codex', None, 'no reading yet', '', False, 'Shared by Astra and GPT-6 · start a Codex run to get one')], shown(use)
        assert use['read'] == int(now - 25 * 3600) and 'Fable' in use['rows'][0]['tip'] and 'Opus' in use['rows'][0]['tip']
        # a damaged cache is replaced, not a failure on every run
        run = CODEX / 'sessions/d.jsonl'; run.parent.mkdir(parents=True); run.write_text(tc('2026-12-08T05:43:49.794Z', 5)); usage(now); sound = CACHE.read_text()
        for bad in ({'off': 'x'}, {'off': 0, 'plan': 7}, 5): CACHE.write_text(json.dumps(dict(v=2, codex={str(run): bad}))); usage(now); assert json.loads(CACHE.read_text()) == json.loads(sound), bad
        run.unlink()
        # another account: a reading shows only when it says it is the signed-in account's. Nothing about the account is kept on disk
        def state(who, owner, read=now - 60):
            STATE.write_text(json.dumps({'oauthAccount': who and {'accountUuid': who, 'emailAddress': 'x@y.z'},
                'cachedUsageUtilization': dict({'fetchedAtMs': read * 1000, 'utilization': {'limits': [{'kind': 'weekly_all', 'percent': 25, 'resets_at': '2026-12-14T01:59:59+00:00'}]}}, **({'accountUuid': owner} if owner else {}))}))
        left = lambda: [r['left'] for r in usage(now)['rows'][:-1]]
        state('anna', 'anna'); assert left() == [0.75]
        state('bert', 'anna'); use = usage(now); assert shown(use)[0] == ('claude', 'Claude', None, 'no reading yet', '', False, 'Type /usage in a Claude Code chat to get one') and left() == [None]
        state('bert', 'bert', now - 1); assert left() == [0.75]   # read at once after signing in, before this app looked
        for who, owner in (('bert', None), (None, 'bert'), (None, None), ('', '')): state(who, owner); assert left() == [None], (who, owner)
        STATE.write_text('{'); assert left() == [None]
        assert not any(w in p.read_text() for p in CACHE.parent.iterdir() for w in ('anna', 'bert', 'x@y.z'))
        # Codex: only a `codex exec` run that began, and was read, after the sign-in; the file's own dates count for nothing
        auth = CODEX / 'auth.json'; run = CODEX / 'sessions/r.jsonl'; auth.write_text('not read'); signed = int(auth.stat().st_ctime)
        utc = lambda t: time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(t))
        def codex(began, at, origin='codex_exec', meta='session_meta'):
            run.write_text(json.dumps({'timestamp': utc(began), 'type': meta, 'payload': {'originator': origin, 'timestamp': utc(began)}}) + '\n' + json.dumps({'timestamp': utc(at), 'type': 'event_msg',
                'payload': {'type': 'token_count', 'info': None, 'rate_limits': {'primary': {'used_percent': 40, 'window_minutes': 300, 'resets_at': signed + 900}}}}, separators=(',', ':')) + '\n')
            CACHE.unlink(missing_ok=True); return usage(signed + 60)['rows'][-1]['left']
        assert codex(signed + 5, signed + 6) == 0.6
        assert codex(signed - 900, signed + 6) is None and codex(signed - 900, signed - 600) is None     # begun before; a copied old run is a new file too
        assert codex(signed + 5, signed - 600) is None                                                    # a new run that brought an old one's record along
        assert codex(signed + 5, signed + 6, 'Codex Desktop') is None and codex(signed + 5, signed + 6, meta='turn') is None   # whose it is cannot be told
        os.utime(auth, (1, 1)); assert codex(signed - 900, signed - 600) is None                          # a sign-in file that was copied into place with an old date
        auth.unlink(); assert codex(signed + 5, signed + 6) is None                                       # signed out
    finally:
        globals().update(real); shutil.rmtree(box)
    for kind in ('busy', 'many', 'none'): json.dumps(demo(kind))
    assert tagged(dict(meta='Opus helper · started 3 min ago · quiet 12 min')) == dict(meta='Started 3 min ago · quiet 12 min', by=['opus'])
    assert [r['name'] for r in demo('busy')['usage']['rows']] == ['Fable', 'Opus', 'Codex'] and [r['name'] for r in demo('none')['usage']['rows']] == ['Claude', 'Codex']
    assert json.loads(printed(dict(a='x\ud83d', b='\U0001f600'))) == dict(a='x?', b='\U0001f600')   # half an emoji is replaced, a whole one stays
    assert all(tagged(dict(meta=m)) == dict(meta=m) for m in ('GPT-6 run · started 1 min ago', 'Agent helper · started now', ''))
    assert [(r['status'], r['to']) for r in demo('busy')['tasks']['rows']] == [('reopened', 'Aman'), ('open', 'Bharat'), ('done', 'Ali')]   # one of each colour
    assert demo('busy')['tasks']['label'] == 'Sent to people · 1 with new issues · 1 not done'
    assert [b['title'] for b in demo('busy')['pages']['primary']] == [b['title'] for b in PRIMARY] and next(r for r in demo('busy')['checks']['rows'] if r['id'] == 0)['writer'] == 'sonnet'   # every button is in the pictures
    assert demo('many')['tasks']['label'] == 'Sent to people · 1 with new issues · 10 not done' and len(demo('many')['tasks']['rows']) == 12 and demo('none')['tasks']['rows'] == []
    # the sample rows are worded by the same code as the real ones
    assert [(r['text'], r['sub']) for r in demo('busy')['usage']['rows']] == [('Last recorded: 42% left', 'Read yesterday 17:23 · resets Mon 07:29'),
            ('Last recorded: 71% left', 'Read yesterday 17:23 · resets Mon 07:29'), ('Limit reached · resets 15:34', 'Shared by Astra and GPT-6')]
    print('selftest ok')

if __name__ == '__main__':
    args = sys.argv[1:]
    if args[:1] == ['open']:
        try: open_page(args[1], args[2] if len(args) > 2 else '')
        except Exception as error:
            print(f'open: {error}', file=sys.stderr); sys.exit(1)
    elif args[:1] == ['--selftest']: selftest()
    elif args[:1] == ['--demo']: sys.stdout.buffer.write(printed(demo(args[1] if len(args) > 1 else 'busy')))
    else: sys.stdout.buffer.write(printed(snapshot(time.time())))
