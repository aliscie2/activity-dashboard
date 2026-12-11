#!/bin/sh
# One-step install: build the app, start it now and at every login.
set -eu
cd "$(dirname "$0")"; DIR=$(pwd)
xcode-select -p >/dev/null 2>&1 || { echo "Run: xcode-select --install   then run this again"; exit 1; }
./build.sh
P=~/Library/LaunchAgents/com.aliscie.tracking-center.plist
sed "s#__DIR__#$DIR#; s#__HOME__#$HOME#g" launchagent.plist.template > "$P"
launchctl unload "$P" 2>/dev/null || true
launchctl load "$P"
echo "Done. Look for the two-ring sign in your menu bar."
