#!/bin/sh
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
OMC=${OMC:-$HOME/canon/omega-mv/seed/out/omc}
mkdir -p "$R/build"
cat "$HOME/work/aienux-pure-omega/native/omega/gpu/units/ident.om" \
    "$HOME/work/aienux-pure-omega/native/omega/gpu/units/gmmu.om" \
    "$R/chan/gb20b_policy.om" \
    "$R/tests/gb20b_policy_test.om" > "$R/build/gb20b_policy_test.om"
"$OMC" < "$R/build/gb20b_policy_test.om" > "$R/build/gb20b_policy_test.tmp"
chmod +x "$R/build/gb20b_policy_test.tmp"
mv -f "$R/build/gb20b_policy_test.tmp" "$R/build/gb20b_policy_test"
"$R/build/gb20b_policy_test"
"$OMC" < "$R/aien_m16.om" > "$R/build/aien-m16-om.tmp"
chmod +x "$R/build/aien-m16-om.tmp"
mv -f "$R/build/aien-m16-om.tmp" "$R/build/aien-m16-om"
if [ -r /dev/aien-gpu ] && [ -w /dev/aien-gpu ]; then
  "$R/build/aien-m16-om"
fi
echo "OGD_GB20B_PURE_OMEGA: PASS"
