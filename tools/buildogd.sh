#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# Composed model launcher only; physical invocation refuses before any device effect.
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
cd "$R"
sh tools/getirqomc.sh
rm -f build/ogd build/ogd.tmp
while IFS= read -r unit; do cat "$unit"; printf '\n'; done < tools/ogd.units > build/ogd.om
if ! build/irq-omc < build/ogd.om > build/ogd.tmp; then
    rm -f build/ogd.tmp
    exit 1
fi
chmod +x build/ogd.tmp
mv build/ogd.tmp build/ogd
echo build/ogd
