#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# Run every host gate once, fail closed on a failed gate, retain per-gate logs.
# This is verification orchestration, not a driver runtime dependency.
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
cd "$R"
: "${AIENUX:?Set AIENUX to the pinned aienux C referee checkout documented in README.md}"
: "${OGKM:?Set OGKM to NVIDIA open-gpu-kernel-modules 580.173.02 (verification only)}"
: "${FW:?Set FW to the pinned read-only gsp_ga10x.bin firmware oracle}"
OMC=${OMC:-$R/build/omc}
export OMC
. "$R/tools/omc.pin"
a=$(sha256sum "$OMC"); a=${a%% *}
[ "$a" = "$OMC_SHA256" ] || { echo 'host suite: INVALID compiler pin' >&2; exit 2; }
# window_sim intentionally checks build/omc as well as OMC. Never silently replace it.
a=$(sha256sum build/omc); a=${a%% *}
[ "$a" = "$OMC_SHA256" ] || { echo 'host suite: INVALID build/omc pin' >&2; exit 2; }
# Separate IRQ-effect compiler: do not replace the historical gate/compiler pin.
sh tools/getirqomc.sh
a=$(git -C "$AIENUX" rev-parse HEAD)
[ "$a" = a108b1144a064aa7b824374a622d627c6ba91fd1 ] || { echo 'host suite: INVALID aienux reference revision' >&2; exit 2; }
a=$(git -C "$OGKM" rev-parse HEAD)
[ "$a" = 20e4e6e19cc26ba47b5cbe23130a396be100c427 ] || { echo 'host suite: INVALID NVIDIA reference revision' >&2; exit 2; }
logs=$R/build/host-tests
mkdir -p "$logs"
printf 'gate\trc\n' > "$logs/status.tsv"
n=0
for s in tests/*.sh; do
    [ "$s" != tests/run.sh ] || continue
    name=${s##*/}
    if sh "$s" > "$logs/$name.log" 2>&1; then rc=0; else rc=$?; fi
    printf '%s\t%s\n' "$s" "$rc" >> "$logs/status.tsv"
    if [ "$rc" -ne 0 ]; then
        cat "$logs/$name.log"
        printf 'OMEGA GPU DRIVER HOST TESTS FAIL (%s rc=%s)\n' "$s" "$rc"
        exit "$rc"
    fi
    n=$((n + 1))
    printf 'host suite: PASS %s\n' "$s"
done
printf 'OMEGA GPU DRIVER HOST TESTS PASS (%s gates)\n' "$n"
