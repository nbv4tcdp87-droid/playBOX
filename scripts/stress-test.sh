#!/usr/bin/env bash
# Run the worst-case stress test on a playBOX. See docs/stress-test.md.
#
#   bash scripts/stress-test.sh --make-audio ~/playbox-media/stress-320k.mp3    (once, to make the test file)
#   bash scripts/stress-test.sh --download-url http://192.168.1.20:8000/big.bin   (the test itself)
#
# Start playing the test file from the player first. Exit status: 0 pass, 1 warn, 2 fail, 3 could not run.
set -euo pipefail

cd "$(dirname "$0")/.."
exec python3 -m playbox.stress_test "$@"
