#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# HOST_ONLY. No VFIO open or GPU access. Anonymous map fixtures only.
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
OMC=${IRQ_OMC:-$R/build/irq-omc}
. "$R/tools/irq-omc.pin"
a=$(sha256sum "$OMC"); a=${a%% *}
[ "$a" = "$OMC_SHA256" ] || { echo 'irqlease_host: INVALID compiler pin' >&2; exit 2; }
export R OMC
python3 - <<'PY'
import importlib.util, os, pathlib, random, struct, subprocess, tempfile
r = pathlib.Path(os.environ['R']); omc = os.environ['OMC']
spec = importlib.util.spec_from_file_location('irqlease_ref', r/'tests/irqlease_ref.py')
ref = importlib.util.module_from_spec(spec); spec.loader.exec_module(ref)
parts = {name:(r/name).read_text() for name in
         ['gsp/irqtypes.om','gsp/irqvfio.om','gsp/irqprovider.om','gsp/irqlease.om','tests/irqlease_trace.om']}
# Each named scenario is a distinct ownership/acknowledgement boundary, not a hardware claim.
named = {
 'closed': [0,0,1,7,8,10,9,10,11,13,7],
 'device-not-irq-idle': [0,0,1,6,9,7,8,10,11,9,10,9,10,11],
 'queued-device-access': [0,0,1,6,7,8,10,9,10,9,10,9,10,11],
 'active-owner': [0,0,1,2,7,8,13,3,8,9,10,11],
 'snapshot-owned': [0,0,1,2,15,7,3,8,9,10,16,3,8,10,11],
 'cancelled-wait': [0,0,1,4,7,8,5,8,9,10,11],
 'duplicate-leave': [0,0,1,2,3,3,2,19,3,7,8,9,10,11],
 'duplicate-enter': [0,0,1,2,2,3,19,7,8,9,10,11],
 'sticky-lockdown': [0,0,1,2,14,12,13,14,7,13,3,8,9,10,11],
 'late-entry': [0,0,1,7,2,4,6,8,9,10,6,11],
 'late-peer-after-stop': [0,0,1,7,8,9,10,25,11],
 'stale-generation': [0,0,1,2,20,21,22,23,24,3,7,8,9,10,11],
 'rollback-ack': [1,0,1,2,7,8,9,10,11],
 'rollback-uncertain': [2,0,1,2,7,8,9,10,11],
 'disable-uncertain': [3,0,1,6,9,7,8,9,10,11],
 'cancel-uncertain': [4,0,1,4,7,5,8,9,10,11],
 'device-never-stops': [5,0,1,6,7,8,9,9,9,10,11],
 'release-uncertain': [6,0,1,7,8,9,10,11,11],
 'stop-uncertain': [7,0,1,7,8,9,10,11],
 'enable-before-attach': [0,1,0,1,2,13,3,7,8,9,10,11],
 'no-enable-after-lock': [0,0,12,1,2,13,7,8,9,10,11],
}
cases = [bytes(v) for v in named.values()]
rng = random.Random(58017302)
for bad in range(8):
    for _ in range(12):
        cases.append(bytes([bad,0,1]+[rng.choice(list(range(17))+[19,20,21,22,23]) for _ in range(32)]))
want = [ref.reference(x) for x in cases]
# Independent declarative facts additionally constrain the reference itself.
def rows(data):
    out = [list(struct.unpack('<16Q',data[o:o+128])) for o in range(0,len(data),128)]
    return [tuple([v[0]-128]+v[1:]) for v in out]
def at(name, step): return rows(want[list(named).index(name)])[step]
assert at('device-not-irq-idle',7)[0:2] == (-16,4), at('device-not-irq-idle',7)
assert at('snapshot-owned',7)[0] == -16
assert at('rollback-uncertain',0)[1:4] == (7,1,1)
assert at('release-uncertain',8)[1:4] == (7,1,1)
assert at('sticky-lockdown',7)[10] == 1
assert at('sticky-lockdown',9)[10] == 1
assert rows(want[0])[-3][1] == 6

def build(t, source, name):
    z = subprocess.run([omc],input=source.encode(),capture_output=True)
    if z.returncode:
        raise RuntimeError(f'INVALID compile {name}: {z.stderr.decode()}')
    p = t/name; p.write_bytes(z.stdout); p.chmod(0o700); return p

def run(p, data):
    z = subprocess.run([str(p)],input=data,capture_output=True,timeout=5)
    if z.returncode or len(z.stdout) != len(data)*128:
        raise RuntimeError(f'INVALID runtime {p.name}: rc={z.returncode}, bytes={len(z.stdout)}: {z.stderr!r}')
    return z.stdout

source = '\n'.join(parts.values())
mutants = [
 ('revoke-order','gsp/irqlease.om','put ilstate 0 3','put ilstate 0 2'),
 ('irq-idle-is-not-stop','gsp/irqprovider.om','put pvenable 0 0\nput pvmasks','put pvwork 0 0\nput pvenable 0 0\nput pvmasks'),
 ('old-owner','gsp/irqlease.om','or eq open owner 0 ne open owner get ilowner 0','eq open owner 0'),
 ('snapshot-owner','gsp/irqlease.om','if ne get ilsnap 0 0\nret -16\nend','if false\nret -16\nend'),
 ('lock-read','gsp/irqprovider.om','if ne get pvlocked 0 0\nret -14\nend','if false\nret -14\nend'),
 ('generation','gsp/irqprovider.om','eq gen get pvgen 0','eq gen gen'),
 ('span-bound','gsp/irqprovider.om','if or gt off sub get pvbytes 0 4 ne rem off 4 0','if or ge off sub get pvbytes 0 4 ne rem off 4 0'),
 ('device-attestation','gsp/irqlease.om','if not pvattest get ilepoch 0 get ilback 0','if false'),
 ('release-ack','gsp/irqprovider.om','if eq get pvbad 0 6','if false'),
 ('late-peer','gsp/irqprovider.om','fn pvpeer to long\nif ne get pvstopr 0 0','fn pvpeer to long\nif false'),
 ('cancel-ack','gsp/irqprovider.om','if eq get pvbad 0 4','if false'),
 ('rollback-ack','gsp/irqprovider.om','if ne get pvbad 0 2','if true'),
]
with tempfile.TemporaryDirectory(prefix='irqlease-') as td:
    t=pathlib.Path(td); p=build(t,source,'lease')
    for i,case in enumerate(cases):
        got=run(p,case)
        if got != want[i]:
            actual, expected = rows(got), rows(want[i])
            step=next(j for j,(a,b) in enumerate(zip(actual,expected)) if a!=b)
            raise RuntimeError(f'FAIL case{i} {list(named)[i] if i<len(named) else "generated"} step{step}: {actual[step]} != {expected[step]}')
    print(f'irqlease_host: PASS {len(cases)} independent state-machine cases; {len(named)} named boundaries')
    for name,path,old,new in mutants:
        if old not in parts[path]: raise RuntimeError(f'INVALID missing mutation {name}')
        changed=dict(parts); changed[path]=changed[path].replace(old,new,1)
        p=build(t,'\n'.join(changed.values()),name)
        detected=False
        for case,expected in zip(cases,want):
            if run(p,case)!=expected:
                detected=True; break
        if not detected: raise RuntimeError(f'FAIL undetected mutant {name}')
    print(f'irqlease_host: PASS {len(mutants)} compiling terminating behavior mutants; physical IRQ/QEMU/GB10 NOT_RUN')
PY
