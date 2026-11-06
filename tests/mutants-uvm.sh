#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# Deliberately broken variants of the UVM units. A mutant must still compile
# and must make the independent checker fail. A corrupted good trace must
# also fail the checker. Surviving a mutant, or accepting a corrupted trace,
# is a failed test.
set -eu
here=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
repo=$(CDPATH= cd -- "$here/.." && pwd)
omc=/home/drakestapleton/work/cudastack/omega-mv/seed/out/omc
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

echo "mutants-uvm: baseline"
if ! sh "$here/uvm_diff.sh" > "$tmp/base.log" 2>&1; then
  echo "mutants-uvm: baseline is not green" >&2
  cat "$tmp/base.log" >&2
  exit 2
fi
cat "$tmp/base.log"

# Rebuild the good trace once so the gate negative control has bytes to flip.
cat "$repo/uvm/fmt.om" "$repo/uvm/pt.om" "$repo/uvm/fault.om" "$repo/tests/uvm_trace.om" > "$tmp/good.om"
taskset -c 10-14 nice -n 10 "$omc" < "$tmp/good.om" > "$tmp/good.bin"
chmod +x "$tmp/good.bin"
taskset -c 10-14 nice -n 10 "$tmp/good.bin" > "$tmp/good.txt"
python3 - "$tmp/good.txt" "$tmp/bad.txt" <<'PY'
import sys
text = open(sys.argv[1], "r", encoding="utf-8").read()
old = "W 0 0000000080001014"
new = "W 0 0000000080001015"
if old not in text:
    sys.stderr.write("gate line missing\n")
    sys.exit(1)
open(sys.argv[2], "w", encoding="utf-8").write(text.replace(old, new, 1))
PY
if python3 "$here/uvm_check.py" "$tmp/bad.txt" > "$tmp/gate.log" 2>&1; then
  echo "mutants-uvm: corrupted trace was accepted" >&2
  exit 1
fi
echo "mutants-uvm: gate negative control killed"

run_mutant() {
  name=$1
  file=$2
  old=$3
  new=$4
  n=$(grep -F -c "$old" "$file" || true)
  if [ "$n" != "1" ]; then
    echo "mutants-uvm: $name pattern found $n times" >&2
    exit 1
  fi
  mkdir -p "$tmp/$name"
  sed "s|$old|$new|" "$file" > "$tmp/$name/$(basename "$file")"
  FMT_OM=$repo/uvm/fmt.om
  PT_OM=$repo/uvm/pt.om
  FAULT_OM=$repo/uvm/fault.om
  case $(basename "$file") in
    fmt.om) FMT_OM=$tmp/$name/fmt.om ;;
    pt.om) PT_OM=$tmp/$name/pt.om ;;
    fault.om) FAULT_OM=$tmp/$name/fault.om ;;
  esac
  if FMT_OM=$FMT_OM PT_OM=$PT_OM FAULT_OM=$FAULT_OM sh "$here/uvm_diff.sh" > "$tmp/$name.log" 2>&1; then
    echo "mutants-uvm: $name SURVIVED" >&2
    exit 1
  fi
  echo "mutants-uvm: $name killed"
}

run_mutant aperture "$repo/uvm/fmt.om" 'v = or ulong 1 shl and ap 3 1' 'v = or ulong 1 shl and ap 3 2'
run_mutant align "$repo/uvm/pt.om" 'if ne and va sub page 1 0' 'if ne ulong 0 0'
run_mutant overlap "$repo/uvm/pt.om" 'if or eq r UVMAPPED eq r UVCONF' 'if eq r UVCONF'
run_mutant replay "$repo/uvm/fault.om" 'if eq get uvfrep 0 0' 'if eq get uvfrep 0 2'
run_mutant alloc "$repo/uvm/pt.om" 'if uvoverlap va sz' 'if eq ulong 0 1'

echo "mutants-uvm: PASS (baseline green, gate killed, 5 mutants killed)"
