#!/bin/sh
# Pure offline checks; live checks excluded: allow_check, ally_check,
# lord_death_check, parity_check, place_check, rt_check, live/mission_fix_check.
cd "$(dirname "$0")/.." || exit 1
passed=0
total=0
run() {
    name=$1
    shift
    total=$((total + 1))
    output=$("$@" 2>&1)
    status=$?
    if [ "$status" -eq 0 ]; then
        printf '%s PASS\n' "$name"
        passed=$((passed + 1))
    else
        printf '%s FAIL\n%s\n' "$name" "$output"
    fi
}
for check in tools/*_check.py; do
    case "$check" in
        tools/mvm_iface_live_check.py|tools/mvm_std_check.py|tools/mvm_why_browser_check.py|tools/mvm_peace_check.py|tools/allow_check.py|tools/ally_check.py|tools/lord_death_check.py|tools/parity_check.py|tools/place_check.py|tools/rt_check.py) continue ;;
    esac
    run "$check" python3 "$check"
done
# R11 is included automatically in the tools/*_check.py loop.
run mvm_std_check python3 tools/mvm_std_check.py self-test
run mvm_peace_check_test python3 tools/mvm_peace_check_test.py
run mvm_llm_bot python3 tools/mvm_llm_bot.py
run mvm_soak_dry_run python3 tools/mvm_soak.py --dry-run
run siege_unittests python3 -m unittest discover -s tools -p 'test_mvm_siege*.py'
run more_smokes_unittests python3 -m unittest discover -s tools -p 'test_mvm_more_smokes.py'
run league_ring_unittests python3 -m unittest discover -s tools -p 'test_mvm_league_ring.py'
run footprint_measurement_unittests python3 -m unittest discover -s tools -p 'test_footprint_measurement.py'
# Brief 1's frozen existing-scenarios check.
run frozen_scenarios sh -c 'git diff --quiet fb163e7 -- $(git ls-tree -r --name-only fb163e7 bridge/scenarios)'
run frozen_peace_scenario python3 -c 'import hashlib; from pathlib import Path; assert hashlib.sha256(Path("bridge/scenarios/mvm-ltn-peace-v4.json").read_bytes()).hexdigest() == "349994e4a6ae7c6dd585a97bff5a43160d509a82b6b607a87cadf81064e97122"'
run frozen_std_scenario python3 -c 'import hashlib; from pathlib import Path; assert hashlib.sha256(Path("bridge/scenarios/mvm-ltn-std-v1.json").read_bytes()).hexdigest() == "26471f8b0af69cf8f6bce6cd28602acf200a6f71a35be00abb58775b9ab58a84"'
run frozen_probe_scenario python3 -c 'import hashlib; from pathlib import Path; assert hashlib.sha256(Path("bridge/scenarios/mvm-wall-probe-v1.json").read_bytes()).hexdigest() == "af0acb9f8ff27806db80717cdb54e962dce0481294e0198d5a4b1d25e1d5bcd6"'
run frozen_probe_v2_scenario python3 -c 'import hashlib; from pathlib import Path; assert hashlib.sha256(Path("bridge/scenarios/mvm-wall-probe-v2.json").read_bytes()).hexdigest() == "55f278f95f9fcb1099443fc3ec50c4f356b0a53facacb71b1d230d2febda18d7"'
run frozen_r10_1_scenario python3 -c 'import hashlib; from pathlib import Path; assert hashlib.sha256(Path("bridge/scenarios/mvm-ltn-std-v2.json").read_bytes()).hexdigest() == "e4157f3ed7a584d9e3892f14032412f66e16cd20b671144f548db2f835f9dda6"'
run frozen_r10_2_scenario python3 -c 'import hashlib; from pathlib import Path; assert hashlib.sha256(Path("bridge/scenarios/mvm-ltn-std-v2-smoke.json").read_bytes()).hexdigest() == "b209d0daab0ddbdfb15db9fa0e4fd4e3dfc7d9d9174d8ccb84c9b86108dedb7a"'
if [ "$passed" -eq "$total" ]; then
    printf 'OFFLINE-CHECKS PASS %s/%s\n' "$passed" "$total"
else
    printf 'OFFLINE-CHECKS FAIL %s/%s\n' "$((total - passed))" "$total"
    exit 1
fi
