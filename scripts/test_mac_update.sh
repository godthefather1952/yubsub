#!/usr/bin/env bash
# Real update on a real Mac: make this build believe it is v0.8.0, open it, and
# press the buttons in Sparkle's window until it is replaced by the live release.
set -euo pipefail
APP=/Applications/YUBSUB.app
PLIST="$APP/Contents/Info.plist"
SHOTS="$PWD/update-test"
mkdir -p "$SHOTS"
version() { /usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$PLIST" 2>/dev/null || true; }
rm -rf "$APP"
ditto dist/YUBSUB.app "$APP"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion 800" "$PLIST"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString 0.8.0" "$PLIST"
codesign --force --sign - "$APP"
open "$APP"
sleep 15
screencapture -x "$SHOTS/mac-outdated-$(uname -m).png" || true
for _ in $(seq 1 100); do
  osascript 2>&1 <<'AS' || true
tell application "System Events" to tell process "YUBSUB"
  repeat with w in windows
    repeat with b in (buttons of w)
      if name of b is in {"Install Update", "Install and Relaunch"} then
        set label to name of b
        click b
        return "Clicked " & label
      end if
    end repeat
  end repeat
end tell
AS
  now="$(version)"
  if [[ -n "$now" && "$now" != "0.8.0" ]]; then
    echo "OK: outdated YUBSUB replaced itself; now installed: $now"
    for _ in $(seq 1 30); do
      if pgrep -x YUBSUB >/dev/null; then echo "OK: YUBSUB reopened"; pkill -x YUBSUB || true; exit 0; fi
      sleep 1
    done
    echo "YUBSUB did not reopen" >&2; exit 1
  fi
  sleep 3
done
screencapture -x "$SHOTS/mac-failed-$(uname -m).png" || true
echo "YUBSUB did not update" >&2
exit 1
