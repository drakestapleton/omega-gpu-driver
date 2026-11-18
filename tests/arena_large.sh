#!/bin/sh
# Host-only on AArch64. The simulator uses an anonymous CPU mapping.
set -eu
r=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
fw=${1:?usage: arena_large.sh FIRMWARE VERIFIED_GB20B_PACKAGE}
package=${2:?missing GB20B package from fwprep}
compiler=${OMC:-$r/build/irq-omc}
pin=$(sed -n 's/^OMC_SHA256=//p' "$r/tools/irq-omc.pin")
printf '%s  %s\n' "$pin" "$compiler" | sha256sum -c -
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
(
    cd "$r"
    test "$(tail -1 tools/ogd.units)" = ogd.om
    sed '$d' tools/ogd.units | xargs cat
    cat tests/arena_large.om
) > "$tmp/large.om"
"$compiler" < "$tmp/large.om" > "$tmp/large"
chmod +x "$tmp/large"
python3 "$r/tests/arena_large.py" "$tmp/large" "$fw" "$package"
sha256sum "$tmp/large.om" "$tmp/large"
orig='ret arbyte get aroword arword o o'
test "$(grep -Fxc "$orig" "$tmp/large.om")" -eq 1
sed "s/^$orig\$/ret uchar xor arbyte get aroword arword o o 1/" "$tmp/large.om" > "$tmp/mut.om"
"$compiler" < "$tmp/mut.om" > "$tmp/mut"
chmod +x "$tmp/mut"
if python3 "$r/tests/arena_large.py" "$tmp/mut" "$fw" "$package" > "$tmp/mut.log" 2>&1; then
    echo 'FAIL high-byte copy mutant survived'; exit 1
else
    rc=$?
fi
test "$rc" = 1
grep -Fxq 'AssertionError: firmware bytes changed' "$tmp/mut.log"
echo 'PASS compiled high-byte copy mutant ran and changed the firmware bytes'
