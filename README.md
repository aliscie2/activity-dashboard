# Activity Dashboard

A small Mac menu-bar app that helps you and Claude Code keep track of work:
what needs you, the current task list (click a task to read its result), which Claude and Codex chats and helpers are running, the allowance left, and internet up/down.
It only reads files on your Mac. No AI calls, nothing sent out.

## Install (Mac M1 or newer, macOS 14+)

```sh
git clone https://github.com/aliscie2/activity-dashboard.git ~/activity-dashboard
~/activity-dashboard/install.sh
```

## Use

Tell Claude "add this to the checklist", or run:

```sh
python3 ~/activity-dashboard/checklist.py add --title "Fix login" --words "what it is" --status doing --by opus
python3 ~/activity-dashboard/checklist.py list
```

Done tasks are removed with the bin button in the popover.
The report buttons at the bottom open Ali's team pages on claude.ai.
