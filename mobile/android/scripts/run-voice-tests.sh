#!/usr/bin/env bash
# Runs the voice live tests (LiveVoiceSetupTest, LiveVoiceTest) against the real desktop code in this checkout.
# Needs a running headless emulator with Android 12 or newer and the repository's .venv. Usage:
#   ./scripts/run-voice-tests.sh
# Sets the phone's assistant from outside each run: when Raticode stops being the assistant, Android revokes the
# permissions the role gave it and ends its process, and with it any test running inside. Each test gets a fresh
# fixture (invitations are single-use). The phone's own assistant is restored at the end, even after a failure.
set -euo pipefail
cd "$(dirname "$0")/.."

python="$PWD/../../.venv/bin/python"
[[ -x "$python" ]] || { echo "Create the repository's .venv first (uv sync at the repository root)." >&2; exit 2; }
adb="${ANDROID_HOME:?Set ANDROID_HOME to your Android SDK}/platform-tools/adb"
if [[ -z "${ANDROID_SERIAL:-}" ]]; then
  mapfile -t devices < <("$adb" devices | awk 'NR>1 && $2=="device" {print $1}')
  (( ${#devices[@]} == 1 )) || { echo "Set ANDROID_SERIAL to one private emulator." >&2; exit 2; }
  export ANDROID_SERIAL="${devices[0]}"
fi
shell() { "$adb" -s "$ANDROID_SERIAL" shell "$@" < /dev/null | tr -d '\r'; }

role=android.app.role.ASSISTANT
app=dev.raticode.mobile
remote=/data/local/tmp/raticode-test-invitation.txt

# Fixture files stay off /tmp, which is often RAM-backed.
work_root="${XDG_CACHE_HOME:-$HOME/.cache}/raticode-fixture"
mkdir -p -m 700 "$work_root"
work="$(mktemp -d "$work_root/voice.XXXXXX")"
fixture=""
previous=""
recorded=""
others() { tr ';' '\n' <<<"$previous" | grep -vx -e "$app" -e '' || true; }
restore() {
  shell cmd role remove-role-holder "$role" "$app" >/dev/null || true
  while read -r holder; do shell cmd role add-role-holder "$role" "$holder" >/dev/null || true; done < <(others)
  # An assistant that was Raticode itself stays Raticode.
  [[ ";$previous;" != *";$app;"* ]] || shell cmd role add-role-holder "$role" "$app" >/dev/null || true
}
cleanup() {
  status=$?
  [[ -z "$fixture" ]] || kill "$fixture" 2>/dev/null || true
  if [[ -n "$recorded" ]]; then
    restore
    if [[ "$(shell cmd role get-role-holders "$role")" != "$previous" ]]; then
      echo "The phone's assistant was not restored to '$previous'." >&2; status=1
    fi
  fi
  rm -rf "$work"
  exit "$status"
}
trap cleanup EXIT

./gradlew installDebug installDebugAndroidTest --console=plain -q
previous="$(shell cmd role get-role-holders "$role")"
recorded=1

failed=0
# run <Class#method> <invitation argument> <raticode|other>: the assistant the phone has when the test starts.
run() {
  local test=$1 argument=$2 assistant=$3
  if [[ "$assistant" == raticode ]]; then
    shell cmd role add-role-holder "$role" "$app" >/dev/null
  else
    shell cmd role remove-role-holder "$role" "$app" >/dev/null
    while read -r holder; do shell cmd role add-role-holder "$role" "$holder" >/dev/null; done < <(others)
  fi
  rm -f "$work/raticode-test-invitation.txt"
  RATICODE_FIXTURE_OUT="$work" PYTHONDONTWRITEBYTECODE=1 \
    "$python" scripts/live-device-fixture.py --workspace --remote --desktop >"$work/fixture.log" 2>&1 &
  fixture=$!
  for _ in {1..60}; do
    [[ -s "$work/raticode-test-invitation.txt" ]] && break
    kill -0 "$fixture" 2>/dev/null || { cat "$work/fixture.log" >&2; echo "The desktop fixture stopped." >&2; exit 1; }
    sleep 1
  done
  [[ -s "$work/raticode-test-invitation.txt" ]] || { echo "The desktop fixture never wrote an invitation." >&2; exit 1; }
  "$adb" -s "$ANDROID_SERIAL" push "$work/raticode-test-invitation.txt" "$remote" >/dev/null
  local output
  output="$("$adb" -s "$ANDROID_SERIAL" shell am instrument -w -r -e listener dev.raticode.mobile.ClearTestClients \
    -e class "dev.raticode.mobile.$test" -e "$argument" "$remote" \
    dev.raticode.mobile.test/androidx.test.runner.AndroidJUnitRunner < /dev/null | tr -d '\r')"
  kill "$fixture" 2>/dev/null || true; wait "$fixture" 2>/dev/null || true; fixture=""
  # A skipped test (status -4) means the phone wasn't set up as the test needs, so it counts as a failure here.
  if grep -q '^OK (1 test)' <<<"$output" && ! grep -q '^INSTRUMENTATION_STATUS_CODE: -4' <<<"$output"; then
    echo "PASS $test"
  else
    echo "FAIL $test" >&2
    grep -E '^(INSTRUMENTATION_STATUS: stack=|INSTRUMENTATION_RESULT|	at dev\.raticode)' <<<"$output" | head -12 >&2 || true
    failed=1
  fi
}

run LiveVoiceSetupTest#launchOfferLeadsToAndroidsAssistantChoice voiceSetupInvitationFile other
run LiveVoiceSetupTest#notNowAsksAgainAndDontAskAgainStops voiceSetupInvitationFile other
run LiveVoiceTest#voiceTurnsReachRemFromEveryEntryPoint voiceInvitationFile raticode
exit "$failed"
