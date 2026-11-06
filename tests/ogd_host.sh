#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# HOST/QEMU_USER only. No physical provider adoption or device access.
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
cd "$R"
sh tools/buildogd.sh
export R
python3 - <<'PY'
import os, pathlib, shutil, struct, subprocess, tempfile
r=pathlib.Path(os.environ['R']); p=r/'build/ogd'
units=(r/'tools/ogd.units').read_text().splitlines()
parts={name:(r/name).read_text() for name in units}
expected=(131,3,1,1,3,2,1,5,128,128,112,2,128,128,4,114)
def run(command,arg,rc=0):
    z=subprocess.run([*command,arg],capture_output=True,timeout=10)
    if z.returncode!=rc: raise RuntimeError(f'INVALID {command} {arg}: rc={z.returncode} {z.stderr!r}')
    return z

def check(command):
    if run(command,'modes').stdout!=b'model\nmodel-trace\n': raise RuntimeError('FAIL advertised hardware mode')
    for denied in ('physical','ident','boot','hello','exec','', 'model-tracex'):
        z=run(command,denied,95)
        if z.stdout or b'physical VFIO/GSP launch refused' not in z.stderr: raise RuntimeError('FAIL physical refusal')
    z=run(command,'model-trace')
    if len(z.stdout)!=128 or struct.unpack('<16Q',z.stdout)!=expected:
        raise RuntimeError(f'FAIL composed trace: {z.stdout.hex()}')
    z=run(command,'model')
    if not z.stdout.startswith(b'ogd MODEL PASS:') or b'published DMA retained' not in z.stdout:
        raise RuntimeError('FAIL model lifecycle report')

check([str(p)])
print('ogd_host: PASS native composed sequencer/INIT_DONE/lockdown, ordered consumer, revoke/sync/device-stop; 7 physical-mode refusals')
qemu=os.environ.get('QEMU_AARCH64') or shutil.which('qemu-aarch64')
if not qemu: raise RuntimeError('NOT_RUN: qemu-aarch64 is required for composed model acceptance')
check([qemu,str(p)])
print('ogd_host: PASS QEMU-user composed model and physical-mode refusals; NOT a system/device/chip qualification')
mutants=[
 ('snapshot-retirement','gsp/irqctl.om','put ilsnap 0 0\nend\nend\nfn iqpm','put ilsnap 0 1\nend\nend\nfn iqpm'),
 ('missing-clear-effect','gsp/irqctl.om','r = pvwrite get icspan 0 get icowner 0 get icgen 0 4 value','r = long 0'),
 ('lockdown-mmio','gsp/irqprovider.om','if ne get pvlocked 0 0\nret -14\nend','if false\nret -14\nend'),
 ('sequencer-is-lockdown','gsp/irqqueue.om','put qthold 0 0\nif lt r 0','put qthold 0 0\nif eq r 2\nret 2\nend\nif lt r 0'),
 ('premature-device-idle','gsp/irqlease.om','if not pvattest get ilepoch 0 get ilback 0','if false'),
 ('old-handler-accepted','gsp/irqlease.om','if or not irvalid cap gen or ne get ilstate 0 2 ne get pvlocked 0 0','if or not irvalid cap gen ne get ilstate 0 2'),
]
with tempfile.TemporaryDirectory(prefix='ogd-host-') as td:
    for name,path,old,new in mutants:
        if old not in parts[path]: raise RuntimeError(f'INVALID missing mutation {name}')
        changed=dict(parts); changed[path]=changed[path].replace(old,new,1)
        z=subprocess.run([str(r/'build/irq-omc')],input='\n'.join(changed.values()).encode(),capture_output=True)
        if z.returncode: raise RuntimeError(f'INVALID compile {name}: {z.stderr.decode()}')
        m=pathlib.Path(td)/name; m.write_bytes(z.stdout); m.chmod(0o700)
        z=run([str(m)],'model-trace')
        if len(z.stdout)!=128: raise RuntimeError(f'INVALID output {name}')
        if struct.unpack('<16Q',z.stdout)==expected: raise RuntimeError(f'FAIL undetected mutant {name}')
print(f'ogd_host: PASS {len(mutants)} compiling terminating composed behavior mutants; physical VFIO/GSP/GB10 NOT_RUN')
PY
