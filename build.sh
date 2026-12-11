#!/bin/sh
# Builds TrackingCenter.app beside this script: self-checks of the data script and of the two ledger tools, compile, check of the internet rules, sign, redraw the pictures.
set -eu
cd "$(dirname "$0")"
/usr/bin/python3 center.py --selftest
/usr/bin/python3 tasks.py --selfcheck
/usr/bin/python3 checklist.py --selfcheck
rm -rf build.app
mkdir -p build.app/Contents/MacOS
xcrun swiftc -O -swift-version 5 -target arm64-apple-macos14.0 TrackingCenter.swift -o build.app/Contents/MacOS/TrackingCenter
cp Info.plist build.app/Contents/Info.plist
build.app/Contents/MacOS/TrackingCenter --selftest
codesign --force --sign - build.app
rm -rf TrackingCenter.app
mv build.app TrackingCenter.app
mkdir -p shots
# Draws the popover off screen from real and sample data, light and dark. Nothing appears on the screen.
TrackingCenter.app/Contents/MacOS/TrackingCenter --shots shots
