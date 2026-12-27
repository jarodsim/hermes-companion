#!/usr/bin/env bash
# Runs the tests in parallel. It does not use the network, the wallet or the user's D-Bus session.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$ROOT/tests"
export PYTHONDONTWRITEBYTECODE=1
logs="$(mktemp -d)"
trap 'rm -rf "$logs"' EXIT
suites=(test_units test_privacy test_engine.Reading test_engine.Login test_engine.Failures test_engine.Conversation test_attach.Choosing test_attach.Message test_attach.Sending test_attach.Failing test_attach.Hidden test_model test_runner test_service test_packaging test_i18n)
[ -z "${HERMES_CONTRACT_URL:-}" ] || suites+=(test_contract)
declare -A pids
for suite in "${suites[@]}"; do
    /usr/bin/python3 -m unittest "$suite" >"$logs/$suite" 2>&1 </dev/null &
    pids[$suite]=$!
done
failed=0
for suite in "${suites[@]}"; do
    # Where nobody reads the output, a skipped suite would look like a success.
    if wait "${pids[$suite]}" && { [ -z "${CI:-}" ] || ! grep -q "skipped=" "$logs/$suite"; }; then
        echo "ok      $suite ($(sed -n 's/^Ran \([0-9]*\) test.*/\1/p' "$logs/$suite") tests$(sed -n 's/^OK (skipped=\([0-9]*\))/, \1 skipped/p' "$logs/$suite"))"
    else
        failed=1
        echo "FAILED  $suite"
        cat "$logs/$suite"
    fi
done
exit $failed
