#!/usr/bin/python3
"""The ledger of tasks sent out to people, which the Activity Dashboard lists under "Tasks".
Written for the /telegram-task-maker skill:

  tasks.py add --n 134 --title "Board title" [--scope "sub-piece"] --to Bharat
  tasks.py set --n 134 --to Bharat [--scope "sub-piece"] --status open|done|reopened
  tasks.py remove --n 134 --to Bharat [--scope "sub-piece"]
  tasks.py list
  tasks.py --selfcheck

n is the item's number on the status page. One row is one item, for one person, in one scope (the sub-piece; no scope
is the whole item): two sub-pieces of an item for the same person are two rows. A new task starts open. A second `add`
of the same row updates its title and never its status. `set` and `remove` need --scope only when that person has more
than one row of the item. reopened (new issues after a test) is accepted only for a task that is done.
`add` and `set` print the row. The ledger is tasks.json beside this script, a list of
{n, title, scope, to, status, sent, changed}; it is written whole and swapped in, never changed in place.
Standard library only."""
import argparse, contextlib, datetime, fcntl, io, json, os, re, shlex, shutil, subprocess, sys, tempfile
from pathlib import Path

LEDGER = Path(__file__).resolve().with_name('tasks.json')
STATES = ('reopened', 'open', 'done')   # in the order they are listed
KEYS = ('n', 'title', 'scope', 'to', 'status', 'sent', 'changed')
HIDDEN = re.compile('[\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]')   # control characters, and the ones that turn the reading direction and so can disguise a row

def clean(s):
    """Text as it is stored: one line, single spaces, none of the hidden characters."""
    return ' '.join(w for w in (HIDDEN.sub('', w) for w in s.split()) if w)

def key(r):
    """What makes two rows the same task: the item, the person and the scope, however the last two are typed."""
    return r['n'], r['to'].casefold(), r['scope'].casefold()

def problem(r):
    """What is wrong with a row, in a few words; None for a good one."""
    if not isinstance(r, dict): return 'it is not a task'
    if type(r.get('n')) is not int or r['n'] < 1: return 'n is not a whole number above 0'   # True is no number here
    if any(not isinstance(r.get(k), str) or not r[k].strip() for k in ('title', 'to')): return 'title or to is empty or not text'
    if not isinstance(r.get('scope'), str): return 'scope is not text'
    if r.get('status') not in STATES: return 'status is not one of ' + ', '.join(STATES)
    try: [datetime.datetime.fromisoformat(r[k]).timestamp() for k in ('sent', 'changed')]
    except (KeyError, TypeError, ValueError, OverflowError, OSError): return 'sent or changed is not a time'
    return None

def sift(rows, problem=problem, key=key):
    """The good rows of a ledger and, for every other row, its place and what is wrong with it. The ONE check of a row,
    for the writer here and for the reader in center.py: a row that passes can be listed, sorted and drawn."""
    good, bad, seen = [], [], set()
    for place, r in enumerate(rows, 1):
        why = problem(r) or ('the same task a second time' if key(r) in seen else None)
        if why: bad.append((place, why))
        else: good.append(r); seen.add(key(r))
    return good, bad

def load(path, check=sift):
    """A missing file is an empty ledger. A damaged one is an error that names the row, so that it is never written over."""
    try: text = path.read_text(encoding='utf-8')
    except FileNotFoundError: return []
    try: rows = json.loads(text)
    except (ValueError, RecursionError): rows = None
    bad = check(rows)[1] if isinstance(rows, list) else [('', 'it is not a list of tasks')]
    if bad: raise ValueError(f'{path} is damaged ({"row %s: " % bad[0][0] if bad[0][0] else ""}{bad[0][1]}); nothing was changed')
    return rows

def save(path, rows):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.tasks-')   # in the same folder, so that the swap is one step
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as h:
            json.dump(rows, h, ensure_ascii=False, indent=1); h.write('\n'); h.flush(); os.fsync(h.fileno())
        os.chmod(tmp, 0o644); os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError): os.unlink(tmp)
        raise

@contextlib.contextmanager
def locked(path):
    """Two calls at the same moment take turns, so neither loses the other's row."""
    lock = os.open(path.parent, os.O_RDONLY)
    try: fcntl.flock(lock, fcntl.LOCK_EX); yield
    finally: os.close(lock)

def line(r):
    return f"{r['status']:<8} #{r['n']:<4} {r['to']:<8} {r['title']}" + (f" · {r['scope']}" if r['scope'] else '') + f"  (sent {r['sent'][:10]}, changed {r['changed'][:10]})"

def main(argv, ledger=LEDGER, now=None):
    def text(s):
        if not clean(s): raise argparse.ArgumentTypeError('must not be empty')
        return clean(s)
    def number(s):   # it becomes part of a link, so digits only
        if not re.fullmatch(r'[1-9][0-9]{0,6}', s): raise argparse.ArgumentTypeError('must be the item number: 1 or more, digits only')
        return int(s)
    p = argparse.ArgumentParser(prog='tasks.py', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--selfcheck', action='store_true', help='check this program against a ledger in a temporary folder')
    sub = p.add_subparsers(dest='cmd')
    for cmd in ('add', 'set', 'remove'):
        c = sub.add_parser(cmd); c.add_argument('--n', type=number, required=True); c.add_argument('--to', type=text, required=True)
        c.add_argument('--scope', type=clean, default='' if cmd == 'add' else None)   # not given to set or remove: the person's only row of the item
        if cmd == 'add': c.add_argument('--title', type=text, required=True)
        if cmd == 'set': c.add_argument('--status', choices=STATES, required=True)
    sub.add_parser('list')
    args = p.parse_args(argv)
    if args.selfcheck: return selfcheck()
    if not args.cmd: p.print_help(); return 2
    now = now or datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    try:
        if args.cmd == 'list':
            for r in sorted(load(ledger), key=lambda r: (STATES.index(r['status']), r['n'])): print(line(r))
            return 0
        with locked(ledger):
            rows = load(ledger); who = f'task {args.n} for {args.to}'
            mine = [r for r in rows if key(r)[:2] == (args.n, args.to.casefold())]   # this item for this person: one row per scope
            found = [r for r in mine if args.scope is None or r['scope'].casefold() == args.scope.casefold()]
            if args.cmd == 'add' and not found:
                found = [dict(n=args.n, title=args.title, scope=args.scope, to=args.to, status='open', sent=now, changed=now)]; rows += found
            elif args.cmd == 'add':   # sent or recorded once more: the status stays, a done task does not turn yellow by itself
                if found[0]['title'] != args.title: found[0].update(title=args.title, changed=now)
                elif found[0]['status'] == 'done': print(f'tasks.py: {who} is done and stays done; if it was sent again, run set with --status open', file=sys.stderr)
            elif len(found) != 1:
                scopes = ' or '.join('--scope ' + shlex.quote(r['scope']) for r in mine)
                raise ValueError(f'no {who} in the ledger' if not mine else f'{who} has no such scope; it has {scopes}' if not found else
                                 f'{who} is {len(found)} rows: say which one with {scopes}')
            row = found[0]
            if args.cmd == 'set' and args.status == 'reopened' and row['status'] == 'open':
                raise ValueError(f'{who} is not done yet: reopened is for a task that was done and then showed new issues in a test')
            if args.cmd == 'set' and row['status'] != args.status: row.update(status=args.status, changed=now)
            if args.cmd == 'remove': rows.remove(row)
            save(ledger, rows)
        print(('removed: ' if args.cmd == 'remove' else '') + line(row)); return 0
    except (OSError, ValueError) as e:
        print(f'tasks.py: {e}', file=sys.stderr); return 1

def selfcheck():
    with tempfile.TemporaryDirectory() as box:
        ledger = Path(box) / 'tasks.json'; out = io.StringIO(); day = lambda d: f'2026-12-{d:02d}T09:00:00+05:30'
        def run(*argv, on=1):
            out.seek(0); out.truncate()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                try: return main(list(argv), ledger, day(on))
                except SystemExit as e: return e.code   # argparse refused an argument
        rows = lambda: json.loads(ledger.read_text())
        seen = lambda: [(r['to'], r['scope'], r['status'], r['changed']) for r in rows()]
        T, B, A, pages = ('--title', 'Export keeps page numbers'), ('--n', '134', '--to', 'Bharat'), ('--n', '134', '--to', 'Aman'), ('--scope', 'rotated pages')
        assert run('list') == 0 and not ledger.exists()   # an empty ledger, and listing writes nothing
        # a new task is open; its text is stored as one line with single spaces and without the hidden characters (U+202E turns the reading direction)
        assert run('add', '--n', '134', '--title', ' Export  keeps\npage\x07 num‮bers\x00 ', '--to', 'Bha‮rat') == 0
        assert rows() == [dict(n=134, title=T[1], scope='', to='Bharat', status='open', sent=day(1), changed=day(1))]
        assert run('add', '--n', '5', '--title', '‮ \x00', '--to', 'Ali') == 2 and run('add', '--n', '5', *T, '--to', '\x7f') == 2   # nothing is left of it: empty
        # one row is an item, a person and a scope: another sub-piece for the same person is another row, and so is another person
        assert run('add', *B, *T, *pages, on=2) == 0 and run('add', *A, *T, on=2) == 0
        assert seen() == [('Bharat', '', 'open', day(1)), ('Bharat', 'rotated pages', 'open', day(2)), ('Aman', '', 'open', day(2))]
        # the same row again, however the name and the scope are typed: nothing new, nothing changes; a new title is taken
        assert run('add', '--n', '134', '--to', 'bharat', *T, '--scope', 'Rotated  PAGES', on=3) == 0 and seen()[1] == ('Bharat', 'rotated pages', 'open', day(2))
        assert run('add', *B, '--title', 'Export keeps its page numbers', on=3) == 0 and (rows()[0]['title'], *seen()[0][2:]) == ('Export keeps its page numbers', 'open', day(3))
        # set: with two rows for one person the scope must be named, and the refusal says which there are; with one row it need not be
        assert run('set', *B, '--status', 'done', on=4) == 1 and "2 rows: say which one with --scope '' or --scope 'rotated pages'" in out.getvalue() and len(seen()) == 3
        assert run('set', *B, '--scope', 'ROTATED pages', '--status', 'done', on=4) == 0 and [s[2:] for s in seen()] == [('open', day(3)), ('done', day(4)), ('open', day(2))]
        assert run('set', *B, '--scope', '', '--status', 'done', on=4) == 0 and run('set', *A, '--status', 'open', on=4) == 0 and seen()[2] == ('Aman', '', 'open', day(2))
        assert run('set', *B, '--scope', 'tables', '--status', 'open') == 1 and 'no such scope' in out.getvalue()
        assert run('set', *B, '--status', 'finished') == 2 and run('set', '--n', '7', '--to', 'Bharat', '--status', 'done') == 1 and 'no task 7 for Bharat' in out.getvalue()
        assert run('add', '--n', '0', *T, '--to', 'Ali') == 2 and run('add', '--n', '1#x', *T, '--to', 'Ali') == 2 and run('add', '--n', '5', '--title', ' ', '--to', 'Ali') == 2
        # new issues after a test: only for a task that is done; one that was never done is refused and stays as it is
        assert run('set', *A, '--status', 'reopened', on=5) == 1 and 'is not done yet' in out.getvalue() and seen()[2] == ('Aman', '', 'open', day(2))
        assert run('set', *A, '--status', 'done', on=5) == 0 and run('set', *A, '--status', 'reopened', on=6) == 0 and run('set', *A, '--status', 'reopened', on=7) == 0
        assert seen()[2] == ('Aman', '', 'reopened', day(6))
        # recorded once more: a done task stays done (and the answer says so), one with new issues stays as it is
        assert run('add', *B, *T, *pages, on=8) == 0 and 'stays done' in out.getvalue() and run('add', *A, *T, on=8) == 0
        assert [s[2:] for s in seen()] == [('done', day(4)), ('done', day(4)), ('reopened', day(6))] and rows()[1]['sent'] == day(2)
        # the list: one line per task, new issues first
        assert run('list') == 0
        assert [l.split()[:3] for l in out.getvalue().splitlines()] == [['reopened', '#134', 'Aman'], ['done', '#134', 'Bharat'], ['done', '#134', 'Bharat']], out.getvalue()
        assert sorted(rows()[0]) == sorted(KEYS) and [p.name for p in Path(box).iterdir()] == ['tasks.json']   # no temporary file is left
        # one check of a row, shared with the reader: each of these beside a good row is found, with its place
        good = rows()[0]; other = {**good, 'scope': 'tables'}; less = dict(other); del less['changed']   # other: a second good row, so that only the named fault counts
        for bad in ({**other, 'n': True}, {**other, 'n': 0}, {**other, 'n': -3}, {**other, 'n': 1.5}, {**other, 'n': '134'}, {**other, 'title': None}, {**other, 'title': ' '},
                    {**other, 'to': ''}, {**other, 'to': 7}, {**other, 'scope': None}, {**other, 'status': 'finished'}, {**other, 'status': ['open']}, {**other, 'sent': 'yesterday'},
                    {**other, 'changed': None}, {**other, 'sent': '0001-01-01T00:00:00'}, less, 'a task', None, [other], dict(good), {**good, 'to': 'BHARAT'}):
            got = sift([good, bad]); assert got[0] == [good] and [place for place, _ in got[1]] == [2] and got[1][0][1], (bad, got)
        assert sift(rows()) == (rows(), []) and sift([other, good]) == ([other, good], [])
        # a damaged ledger is refused, with the row's place, and left as it is
        for damaged in (json.dumps([good, {**good, 'n': True}]), '[{"n": 1', '{}', '[' * 100000):
            ledger.write_text(damaged)
            assert run('add', '--n', '9', *T, '--to', 'Ali') == 1 and 'is damaged' in out.getvalue() and ('row 2: n is not' in out.getvalue()) == (damaged[:2] == '[{' and damaged[-1] == ']')
            assert run('list') == 1 and run('set', *B, '--status', 'open') == 1 and run('remove', *B) == 1 and ledger.read_text() == damaged
        # remove takes one row out, by the same rule as set
        ledger.write_text(json.dumps([good, {**good, 'scope': 'rotated pages'}, {**good, 'to': 'Aman'}]))
        assert run('remove', *B) == 1 and '2 rows' in out.getvalue() and run('remove', '--n', '7', '--to', 'Bharat') == 1 and len(rows()) == 3
        assert run('remove', *B, '--scope', 'Rotated pages') == 0 and out.getvalue().startswith('removed: done') and [(r['to'], r['scope']) for r in rows()] == [('Bharat', ''), ('Aman', '')]
        assert run('remove', *B) == 0 and run('remove', '--n', '134', '--to', 'aman') == 0 and rows() == [] and run('list') == 0 and out.getvalue() == ''
        # eight calls at the same moment (a copy of this program beside the ledger): every row arrives
        ledger.unlink(); copy = shutil.copy(__file__, box)
        calls = [subprocess.Popen([sys.executable, copy, 'add', '--n', str(i), *T, '--to', 'Ali'], stdout=subprocess.DEVNULL) for i in range(1, 9)]
        assert [c.wait() for c in calls] == [0] * 8 and sorted(r['n'] for r in rows()) == list(range(1, 9))
    print('selfcheck ok'); return 0

if __name__ == '__main__': sys.exit(main(sys.argv[1:]))
