#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# HOST_ONLY: ptrace child-owned memfd, actual eventfd, no device opens.
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
OMC=${IRQ_OMC:-$R/build/irq-omc}
. "$R/tools/irq-omc.pin"
a=$(sha256sum "$OMC"); a=${a%% *}
[ "$a" = "$OMC_SHA256" ] || { echo 'irqvfio_host: INVALID compiler pin' >&2; exit 2; }
export R OMC
python3 - <<'PY'
import importlib.util, os, pathlib, platform, subprocess, tempfile
if platform.machine() != 'aarch64':
    raise RuntimeError('NOT_RUN: native AArch64 ptrace fixture required')
r = pathlib.Path(os.environ['R']); omc = os.environ['OMC']
spec = importlib.util.spec_from_file_location('irqvfio_ref', r/'tests/irqvfio_ref.py')
ref = importlib.util.module_from_spec(spec); spec.loader.exec_module(ref)
parts = {name:(r/name).read_text() for name in
         ['gsp/irqtypes.om','gsp/irqvfio.om','gsp/irqprovider.om','gsp/irqlease.om','tests/irqvfio_trace.om']}
def build(t, sources, name):
    z = subprocess.run([omc],input='\n'.join(sources.values()).encode(),capture_output=True)
    if z.returncode: raise RuntimeError(f'INVALID compile {name}: {z.stderr.decode()}')
    p=t/name; p.write_bytes(z.stdout); p.chmod(0o700); return p
mutants = [
 ('missing-mask-capability','gsp/irqvfio.om','if ne and flags 3 3','if false',[18]),
 ('wrong-eventfd','gsp/irqvfio.om','viput 0 add 20 mul i 4 ulong e','viput 0 add 20 mul i 4 4294967295',[0]),
 ('unacknowledged-disable','gsp/irqvfio.om','r = viset 33 0 0\nif ne r 0','r = viset 33 0 0\nif false',[6,11]),
 ('ambiguous-close','gsp/irqvfio.om','r = fclose get viefd 0\nif ne r 0','r = fclose get viefd 0\nif false',[20]),
 ('missing-unmask','gsp/irqvfio.om','r = viset 17 get vincount 0 get vistart 0','r = long 0',[0]),
 ('missing-cancel-wake','gsp/irqvfio.om','r = write get viefd 0 viwake 0 8','r = long 8',[0]),
 ('full-vector-boundary','gsp/irqvfio.om','if gt count sub n start','if ge count sub n start',[12]),
 ('exact-page-boundary','gsp/irqvfio.om','if lt size 4096','if le size 4096',[0]),
 ('returned-index','gsp/irqvfio.om','if or ne viget 1 0 16 ne viget 1 8 idx','if ne viget 1 0 16',[16]),
 ('irq-idle-as-device-stop','gsp/irqprovider.om','if ne get pvmode 0 1\nret -95\nend\nif eq get pvbad 0 7','if false\nret -95\nend\nif eq get pvbad 0 7',[0]),
]
with tempfile.TemporaryDirectory(prefix='irqvfio-') as td:
    t=pathlib.Path(td); p=build(t,parts,'vfio')
    for mode in range(21):
        failures, records=ref.exercise(p,mode)
        if failures: raise RuntimeError(f'FAIL fixture {mode}: {failures}')
    print('irqvfio_host: PASS 21 independently checked UAPI/memfd/eventfd ownership cases')
    for name,path,old,new,cases in mutants:
        if old not in parts[path]: raise RuntimeError(f'INVALID missing mutation {name}')
        changed=dict(parts); changed[path]=changed[path].replace(old,new,1)
        p=build(t,changed,name)
        if not any(ref.exercise(p,mode)[0] for mode in cases):
            raise RuntimeError(f'FAIL undetected mutant {name}')
    print(f'irqvfio_host: PASS {len(mutants)} compiling terminating behavior mutants; physical VFIO/GSP/GB10 NOT_RUN')
PY
