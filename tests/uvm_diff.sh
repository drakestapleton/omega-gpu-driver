#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# Build the UVM host trace with the pinned omc and check it against an
# independent Python walk. The checker never calls the Omega binary.
set -eu
here=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
repo=$(CDPATH= cd -- "$here/.." && pwd)
omc=/home/drakestapleton/work/cudastack/omega-mv/seed/out/omc
pin=2c82480596bbdc50cda9626866209ef662d5834f278f839ff4ce0250c495029f
got=$(sha256sum "$omc" | cut -c1-64)
if [ "$got" != "$pin" ]; then
  echo "uvm_diff: omc pin mismatch" >&2
  exit 1
fi
fmt=${FMT_OM:-$repo/uvm/fmt.om}
pt=${PT_OM:-$repo/uvm/pt.om}
fault=${FAULT_OM:-$repo/uvm/fault.om}
trace=${TRACE_OM:-$repo/tests/uvm_trace.om}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cat "$fmt" "$pt" "$fault" "$trace" | taskset -c 10-14 nice -n 10 "$omc" > "$tmp/uvm.bin" 2>"$tmp/compile.log" || {
  echo "uvm_diff: compile failed" >&2
  cat "$tmp/compile.log" >&2
  exit 1
}
chmod +x "$tmp/uvm.bin"
taskset -c 10-14 nice -n 10 "$tmp/uvm.bin" > "$tmp/trace.txt"
python3 "$here/uvm_check.py" "$tmp/trace.txt"
