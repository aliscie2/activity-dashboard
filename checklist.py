#!/usr/bin/python3
"""The AI's current checklist, which the Activity Dashboard lists under "Current tasks".
After a long chat was summarised, run `checklist.py list` first: every row keeps Ali's own words, unchanged.

  checklist.py add --title "Short plain title" --words "Ali's exact words" [--status todo|doing|waiting|done] [--by opus,astra]
  checklist.py set --id 3 [--status todo|doing|waiting|done] [--by opus,astra] [--words "his corrected words"]
  checklist.py set --id 3 --status later --until "Astra has credits"    (on hold; also with add; another status drops the condition)
  checklist.py result --id 3 --text "What came out, in plain words" --by fable   (a click on the row shows it; --by: the one model that wrote this summary)
  checklist.py clear-done --ids 1,2,3               (moves those that are done to checklist-removed.json, words and results with them)
  checklist.py list [--all]                         (--all: the words of done rows too)
  checklist.py --selfcheck

For --words and --text a "-" reads standard input: no trouble with quotes. --by: the models that work or worked on it.
waiting = waiting for Ali. The same title with the same words is one row: a second `add` changes nothing.
Tasks sent out to people are not here; tasks.py keeps those. The ledger is checklist.json beside this script."""
import argparse, contextlib, datetime, functools, io, json, subprocess, shutil, sys, tempfile
from pathlib import Path
sys.dont_write_bytecode = True
from tasks import HIDDEN, clean, load as load_rows, locked, save, sift as sift_rows

LEDGER = Path(__file__).resolve().with_name('checklist.json')
MODELS = ('opus', 'astra', 'fable', 'sonnet')
LONGEST = 8000   # characters of a result
UNTIL = 100      # characters of what a later task waits for
STATES = ('waiting', 'doing', 'todo', 'done', 'later')   # in the order they are listed
# shortcut: one list for all chats, rows do not say which chat they belong to; add a chat field when two chats keep lists at once

def problem(r):
    """What is wrong with a row, in a few words; None for a good one."""
    if not isinstance(r, dict): return 'it is not a task'
    if type(r.get('id')) is not int or r['id'] < 0: return 'id is not a whole number'
    if any(not isinstance(r.get(k), str) or not r[k].strip() for k in ('title', 'words')): return 'title or words is empty or not text'
    if r.get('status') not in STATES: return 'status is not one of ' + ', '.join(STATES)
    if not isinstance(r.get('result', ''), str) or len(r.get('result', '')) > LONGEST: return 'result is not text, or too long'
    if 'result_by' in r and (r['result_by'] not in MODELS or not r.get('result')): return 'result_by is not the model that wrote a result'   # a result from before 10 Dec 2026 has no writer
    until = r.get('until')
    if (not isinstance(until, str) or not clean(until) or len(until) > UNTIL) if r['status'] == 'later' else until is not None: return 'later needs what it waits for, and only later has it'
    by = r.get('by', [])
    if not isinstance(by, list) or any(m not in MODELS for m in by) or len(set(by)) < len(by): return 'by is not a list of models'
    try: [datetime.datetime.fromisoformat(r[k]).timestamp() for k in ('added', 'changed')]
    except (KeyError, TypeError, ValueError, OverflowError, OSError): return 'added or changed is not a time'
    return None

sift = functools.partial(sift_rows, problem=problem, key=lambda r: r['id'])
load = functools.partial(load_rows, check=sift)
order = lambda r: (STATES.index(r['status']), r['id'])

def verbatim(s):
    """His words as he wrote them, line breaks kept; only the hidden characters go, as they could disguise a row."""
    return '\n'.join(HIDDEN.sub('', l.replace('\t', ' ')) for l in s.strip().split('\n'))

def line(r): return f"{r['status']:<8} {r['id']:<3} {r['title']}{' [' + ', '.join(r['by']) + ']' if r.get('by') else ''}{' · waits for: ' + r['until'] if r.get('until') else ''}  (added {r['added'][:10]}, changed {r['changed'][:10]})"

def main(argv, ledger=LEDGER, now=None):
    def title(s):
        if not clean(s): raise argparse.ArgumentTypeError('must not be empty')
        return clean(s)
    def models(s):
        got = list(dict.fromkeys(m for m in clean(s).lower().replace(' ', '').split(',') if m))
        if any(m not in MODELS for m in got): raise argparse.ArgumentTypeError('only ' + ', '.join(MODELS))
        return got
    def until(s):
        if len(title(s)) > UNTIL: raise argparse.ArgumentTypeError(f'at most {UNTIL} characters')
        return clean(s)
    def model(s):
        if s.strip().lower() not in MODELS: raise argparse.ArgumentTypeError('one of ' + ', '.join(MODELS))
        return s.strip().lower()
    def ids(s): return {int(i) for i in s.split(',')}
    p = argparse.ArgumentParser(prog='checklist.py', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--selfcheck', action='store_true', help='check this program against a ledger in a temporary folder')
    sub = p.add_subparsers(dest='cmd')
    c = sub.add_parser('add'); c.add_argument('--title', type=title, required=True); c.add_argument('--words', required=True); c.add_argument('--status', choices=STATES, default='todo'); c.add_argument('--by', type=models, default=[]); c.add_argument('--until', type=until)
    c = sub.add_parser('set'); c.add_argument('--id', type=int, required=True); c.add_argument('--status', choices=STATES); c.add_argument('--by', type=models); c.add_argument('--words'); c.add_argument('--until', type=until)
    c = sub.add_parser('result'); c.add_argument('--id', type=int, required=True); c.add_argument('--text', required=True); c.add_argument('--by', type=model, required=True)
    c = sub.add_parser('clear-done'); c.add_argument('--ids', type=ids, required=True)
    c = sub.add_parser('list'); c.add_argument('--all', action='store_true')
    args = p.parse_args(argv)
    if args.selfcheck: return selfcheck()
    if not args.cmd: p.print_help(); return 2
    now = now or datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    try:
        if args.cmd == 'list':
            for r in sorted(load(ledger), key=order):
                print(line(r))
                if args.all or r['status'] != 'done': print('\n'.join('    | ' + l for l in r['words'].split('\n')))
                if r.get('result_by'): print(f"    summary by {r['result_by']}:")
                if r.get('result'): print('\n'.join('    > ' + l for l in r['result'].split('\n')))
            return 0
        text = args.text if args.cmd == 'result' else getattr(args, 'words', None)
        words = None if text is None else verbatim(sys.stdin.read() if text == '-' else text)   # read before the lock
        if words is not None and not words.strip(): raise ValueError('the text must not be empty')
        if args.cmd == 'result' and len(words) > LONGEST: raise ValueError(f'the result is {len(words)} characters long, {LONGEST} is the most; nothing was changed')
        if args.cmd == 'set' and args.status is None and args.by is None and words is None and args.until is None: raise ValueError('set needs --status, --until, --by or --words')
        with locked(ledger):
            rows = load(ledger); attic = ledger.with_name('checklist-removed.json'); removed = load(attic)
            if args.cmd == 'clear-done':   # one that was opened again meanwhile stays
                go = [r for r in rows if r['id'] in args.ids and r['status'] == 'done']; gone = {r['id'] for r in go}
                if go:   # first into the one file, then out of the other: if the second step fails, nothing has left the list
                    save(attic, [r for r in removed if r['id'] not in gone] + [dict(r, removed=now) for r in go])
                    save(ledger, [r for r in rows if r['id'] not in gone])
                print(f'removed from the list: {len(go)}'); return 0
            if args.cmd == 'add':
                row = next((r for r in rows if (r['title'].casefold(), r['words']) == (args.title.casefold(), words)), None)
                if row: print(f"checklist.py: already there as {row['id']}; it stays {row['status']}", file=sys.stderr)
                else:
                    row = dict(id=max((r['id'] for r in rows + removed), default=-1) + 1, title=args.title, words=words, status=args.status, added=now, changed=now, by=args.by); rows.append(row)
                    if args.until: row['until'] = args.until
            else:
                row = next((r for r in rows if r['id'] == args.id), None)
                if not row: raise ValueError(f'no row {args.id} in the checklist')
                new = dict(result=words, result_by=args.by) if args.cmd == 'result' else {k: v for k, v in (('status', args.status), ('by', args.by), ('words', words), ('until', args.until)) if v is not None}
                if any(row.get(k) != v for k, v in new.items()): row.update(new, changed=now)
                if args.cmd == 'set' and args.status not in (None, 'later') and args.until is None: row.pop('until', None)
            if problem(row): raise ValueError(problem(row) + '; nothing was changed')
            save(ledger, rows)
        print(line(row)); return 0
    except (OSError, ValueError) as e:
        print(f'checklist.py: {e}', file=sys.stderr); return 1

def selfcheck():
    with tempfile.TemporaryDirectory() as box:
        ledger = Path(box) / 'checklist.json'; out = io.StringIO(); day = lambda d: f'2026-12-{d:02d}T09:00:00+05:30'
        def run(*argv, on=1):
            out.seek(0); out.truncate()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                try: return main(list(argv), ledger, day(on))
                except SystemExit as e: return e.code
        rows = lambda: json.loads(ledger.read_text())
        said = 'it should  become "red"\nwhen don\'t internet; ok?'
        assert run('list') == 0 and not ledger.exists()
        # his words stay exactly as they were, double spaces, quotes and line breaks included; only hidden characters go
        assert run('add', '--title', ' Internet\n icon ', '--words', said + '\x1b‮') == 0
        assert rows() == [dict(id=0, title='Internet icon', words=said, status='todo', added=day(1), changed=day(1), by=[])]
        assert run('list') == 0 and out.getvalue().splitlines()[1:] == ['    | ' + l for l in said.split('\n')]
        # the same again is no second row; other words under the same title are
        assert run('add', '--title', 'internet ICON', '--words', said, on=2) == 0 and 'already there as 0' in out.getvalue() and len(rows()) == 1
        assert run('add', '--title', 'Internet icon', '--words', 'bigger', '--status', 'waiting', on=2) == 0 and [r['id'] for r in rows()] == [0, 1]
        stdin, sys.stdin = sys.stdin, io.StringIO('from a pipe\n')
        try: assert run('add', '--title', 'Pipe', '--words', '-', on=3) == 0 and rows()[2]['words'] == 'from a pipe'
        finally: sys.stdin = stdin
        # set; the list has what waits for him first and done last, and leaves out the words of done rows unless asked
        assert run('set', '--id', '0', '--status', 'done', on=4) == 0 and run('set', '--id', '0', '--status', 'done', on=5) == 0 and rows()[0]['changed'] == day(4)
        assert run('set', '--id', '2', '--status', 'doing') == 0 and run('list') == 0
        assert [l.split()[:2] for l in out.getvalue().splitlines() if l[0] != ' '] == [['waiting', '1'], ['doing', '2'], ['done', '0']] and 'red' not in out.getvalue()
        assert run('list', '--all') == 0 and '"red"' in out.getvalue()
        # the models on a task, the corrected words, and the result: kept as they are, printed, and refused when they are not right
        assert run('set', '--id', '1', '--by', 'Opus, astra,opus', on=6) == 0 and rows()[1]['by'] == ['opus', 'astra'] and rows()[1]['status'] == 'waiting' and '[opus, astra]' in out.getvalue()
        assert run('set', '--id', '1', '--by', 'opus,haiku') == 2 and run('add', '--title', 'y', '--words', 'y', '--by', 'gpt') == 2 and run('set', '--id', '1') == 1
        assert run('set', '--id', '1', '--words', 'much\nbigger') == 0 and rows()[1]['words'] == 'much\nbigger' and rows()[1]['by'] == ['opus', 'astra'] and run('set', '--id', '1', '--words', ' ') == 1
        assert run('add', '--title', 'With tag', '--words', 'w', '--by', 'sonnet') == 0 and rows()[3]['by'] == ['sonnet'] and run('set', '--id', '3', '--by', '') == 0 and rows()[3]['by'] == []
        assert run('result', '--id', '0', '--text', 'It works.\n<b>See</b> https://a.b/c\x1b[2J', '--by', 'opus', on=6) == 0 and rows()[0]['result'] == 'It works.\n<b>See</b> https://a.b/c[2J'
        assert run('list') == 0 and '    > It works.\n    > <b>See' in out.getvalue()
        # who wrote the result: one model, required with a new result, kept with it, listed; a row from before has none
        assert run('result', '--id', '0', '--text', 'x') == 2 and run('result', '--id', '0', '--text', 'x', '--by', 'opus,astra') == 2 and run('result', '--id', '0', '--text', 'x', '--by', 'gpt') == 2 and rows()[0]['result_by'] == 'opus' and 'result_by' not in rows()[1]
        assert run('result', '--id', '0', '--text', 'By its maker.', '--by', 'Fable', on=7) == 0 and (rows()[0]['result'], rows()[0]['result_by'], rows()[0]['changed']) == ('By its maker.', 'fable', day(7))
        assert run('result', '--id', '0', '--text', 'By its maker.', '--by', 'astra', on=8) == 0 and (rows()[0]['result_by'], rows()[0]['changed']) == ('astra', day(8)) and run('list') == 0 and '    summary by astra:\n    > By its maker.' in out.getvalue()
        assert run('result', '--id', '1', '--text', 'x' * 8001, '--by', 'opus') == 1 and run('result', '--id', '1', '--text', 'x' * 8000, '--by', 'opus') == 0 and run('result', '--id', '9', '--text', 'x', '--by', 'opus') == 1 and run('result', '--id', '1', '--text', '', '--by', 'opus') == 1
        before = ledger.read_text()
        assert run('set', '--id', '9', '--status', 'done') == 1 and run('set', '--id', '1', '--status', 'finished') == 2 and run('add', '--title', 'x') == 2
        assert run('add', '--title', ' ', '--words', 'x') == 2 and run('add', '--title', 'x', '--words', ' \x00') == 1 and ledger.read_text() == before
        # later: what it waits for is required, short and plain, and goes when the status changes
        assert run('set', '--id', '3', '--status', 'later') == 1 and run('add', '--title', 'L', '--words', 'w', '--status', 'later') == 1 and run('set', '--id', '3', '--until', 'x') == 1
        assert run('set', '--id', '3', '--status', 'later', '--until', 'x' * 101) == 2 and run('set', '--id', '3', '--status', 'later', '--until', ' ') == 2 and ledger.read_text() == before
        assert run('set', '--id', '3', '--status', 'later', '--until', 'Astra\n has\x1b credits') == 0 and rows()[3]['until'] == 'Astra has credits' and 'waits for: Astra has credits' in out.getvalue()
        assert run('set', '--id', '3', '--by', 'opus') == 0 and run('set', '--id', '3', '--until', 'Monday') == 0 and rows()[3]['until'] == 'Monday' and run('list') == 0 and out.getvalue().index('done ') < out.getvalue().index('later ')
        assert run('set', '--id', '3', '--status', 'doing', '--until', 'x') == 1 and run('set', '--id', '3', '--status', 'doing') == 0 and 'until' not in rows()[3]
        assert run('add', '--title', 'L', '--words', 'w', '--status', 'later', '--until', 'Monday') == 0 and rows()[4]['until'] == 'Monday'
        # one check of a row, shared with the reader; a damaged ledger is refused and left as it is
        good = rows()[0]
        for bad in ({**good, 'id': True}, {**good, 'id': -1}, {**good, 'id': 7, 'words': ''}, {**good, 'id': 7, 'title': None}, {**good, 'id': 7, 'status': 'open'}, {**good, 'id': 7, 'added': 'x'}, {**good, 'id': 7, 'status': 'later'}, {**good, 'id': 7, 'until': 'x'}, {**good, 'id': 7, 'status': 'later', 'until': 'x' * 101}, {**good, 'id': 7, 'result': 5}, {**good, 'id': 7, 'result': 'x' * 8001}, {**good, 'id': 7, 'result_by': 'haiku'}, {**good, 'id': 7, 'result_by': ['opus']}, {k: v for k, v in {**good, 'id': 7}.items() if k != 'result'}, {**good, 'id': 7, 'by': 'opus'}, {**good, 'id': 7, 'by': ['haiku']}, {**good, 'id': 7, 'by': [['opus']]}, 'x', dict(good)):
            assert sift([good, bad])[0] == [good] and [p for p, _ in sift([good, bad])[1]] == [2], bad
        for damaged in ('{}', '[{"id": 1', json.dumps([good, good])):
            ledger.write_text(damaged); assert run('add', '--title', 'x', '--words', 'y') == 1 and run('list') == 1 and 'damaged' in out.getvalue() and ledger.read_text() == damaged
        old = {k: v for k, v in good.items() if k not in ('by', 'result', 'result_by')}; assert sift([old]) == ([old], [])   # a row from before tags and results
        # clear-done: only the named rows that are done, kept whole in the other file; their ids never come back, the same task again is a new row
        ledger.unlink(); attic = ledger.with_name('checklist-removed.json')
        for i in range(4): run('add', '--title', f't{i}', '--words', f'w{i}', '--status', 'done' if i else 'todo')
        run('result', '--id', '3', '--text', 'all well', '--by', 'opus')
        assert run('clear-done', '--ids', '0,2,3,99') == 0 and [r['id'] for r in rows()] == [0, 1] and 'list: 2' in out.getvalue()
        kept = json.loads(attic.read_text()); assert [(r['id'], r['words'], r.get('result')) for r in kept] == [(2, 'w2', None), (3, 'w3', 'all well')]
        assert run('add', '--title', 't3', '--words', 'w3') == 0 and rows()[-1]['id'] == 4 and run('clear-done', '--ids', '2') == 0 and run('clear-done', '--ids', 'x') == 2
        # a save that fails, at either step, removes nothing; the next try works and keeps every row once
        real = globals()['save']
        for step in (1, 2):
            calls = []
            def broken(*a):
                calls.append(a)
                if len(calls) == step: raise OSError('disk full')
                real(*a)
            before = ledger.read_text(); globals()['save'] = broken
            try: assert run('clear-done', '--ids', '1') == 1 and ledger.read_text() == before
            finally: globals()['save'] = real
        assert run('clear-done', '--ids', '1') == 0 and [r['id'] for r in rows()] == [0, 4] and sorted(r['id'] for r in json.loads(attic.read_text())) == [1, 2, 3]
        attic.write_text('{'); assert run('clear-done', '--ids', '0') == 1 and run('add', '--title', 'z', '--words', 'z') == 1 and len(rows()) == 2; attic.unlink()
        # eight calls at the same moment: every row arrives
        ledger.unlink(); copy = shutil.copy(__file__, box); shutil.copy(Path(__file__).resolve().with_name('tasks.py'), box)
        calls = [subprocess.Popen([sys.executable, copy, 'add', '--title', f't{i}', '--words', 'w'], stdout=subprocess.DEVNULL) for i in range(8)]
        assert [c.wait() for c in calls] == [0] * 8 and sorted(r['id'] for r in rows()) == list(range(8))
    print('selfcheck ok'); return 0

if __name__ == '__main__': sys.exit(main(sys.argv[1:]))
