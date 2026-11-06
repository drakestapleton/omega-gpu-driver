#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# Same seed birth/hash convention as getomc.sh, isolated from its existing compiler and gates.
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
. "$R/tools/irq-omc.pin"
mkdir -p "$R/build"
ok() { [ -x "$1" ] && [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$OMC_SHA256" ]; }
if ok "$R/build/irq-omc"; then exit 0; fi
if [ -n "${AIEN_IRQ_OMC:-}" ] && ok "$AIEN_IRQ_OMC"; then cp "$AIEN_IRQ_OMC" "$R/build/irq-omc"; exit 0; fi
S="$R/build/irq-omega-src"
if [ ! -d "$S/.git" ]; then git clone -q "$OMEGA_REPO" "$S"; fi
git -C "$S" fetch -q origin "$OMEGA_COMMIT"
git -C "$S" checkout -q --detach "$OMEGA_COMMIT"
(cd "$S" && sh seed/omega-from-seed.sh >/dev/null)
ok "$S/seed/out/omc" || { echo 'getirqomc: compiler does not match IRQ pin' >&2; exit 1; }
cp "$S/seed/out/omc" "$R/build/irq-omc"
