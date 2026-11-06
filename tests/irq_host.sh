#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# HOST ONLY: independent C oracle, explicit in-image device peer, compiling mutants.
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
OMC=${OMC:-$R/build/omc}
. "$R/tools/omc.pin"
a=$(sha256sum "$OMC"); a=${a%% *}
[ "$a" = "$OMC_SHA256" ] || { echo 'irq_host: INVALID compiler pin' >&2; exit 2; }
export R OMC
python3 - <<'PY'
import hashlib, os, pathlib, struct, subprocess, tempfile
r = pathlib.Path(os.environ['R'])
omc = os.environ['OMC']
policy = (r/'gsp/irq.om').read_text()
peer = (r/'gsp/irqsim.om').read_text()
trace = (r/'tests/irq_trace.om').read_text()

def case(**kw):
    v = dict(raw=64, mask=255, dest=255, queued=3, budget=8,
             edge=0, fail=0, lock=0, tail=0, inactive=0, mode=0, stale=0, again=0)
    v.update(kw)
    return bytes(v.values()) + bytes(3)

# Named boundaries also have explicit expectations independent of both implementations.
# Output fields are fixed little-endian u64; status is biased by 32, not truncated.
named = [
 ('idle',case(raw=0),(0,1,0,0,0,0,0,1,0)),
 ('drain',case(),(3,1,0,3,3,0,1,2,0)),
 ('empty-edge',case(queued=0),(0,1,0,0,0,0,1,2,0)),
 ('masked',case(mask=0),(0,1,0,0,0,64,0,1,0)),
 ('not-host',case(dest=0),(0,1,0,0,0,64,0,1,0)),
 ('halt',case(raw=80),(-13,2,80,0,0,80,0,1,1)),
 ('unknown',case(raw=65),(-13,2,65,0,0,65,0,1,1)),
 ('masked-halt',case(raw=80,mask=64),(3,1,0,3,3,16,1,2,0)),
 ('edge-in-drain',case(edge=1),(4,1,64,4,4,64,1,2,0)),
 ('edge-after-empty',case(tail=1),(3,1,64,3,3,64,1,2,0)),
 ('budget',case(budget=2),(-11,2,64,2,2,0,1,1,1)),
 ('exact-budget',case(budget=3),(3,1,0,3,3,0,1,2,0)),
 ('max-budget',case(queued=64,budget=64),(64,1,0,64,64,0,1,2,0)),
 ('over-max',case(queued=65,budget=64),(-11,2,64,64,64,0,1,1,1)),
 ('peer-error',case(fail=2),(-15,2,64,1,1,0,1,1,1)),
 ('lockdown',case(lock=2),(2,3,64,2,2,0,1,1,0)),
 ('inactive',case(inactive=1),(-9,1,0,0,0,64,0,0,0)),
 ('hardware-refused',case(mode=1),(-9,1,0,0,0,64,0,0,0)),
 ('stale-generation',case(stale=1),(-10,1,0,0,0,64,0,0,0)),
 ('zero-budget',case(budget=0),(-1,1,0,0,0,64,0,0,0)),
 ('large-budget',case(budget=65),(-1,1,0,0,0,64,0,0,0)),
]
more = [case(**x) for x in [dict(edge=1,again=1),dict(tail=1,again=1),
 dict(lock=1,again=1),dict(fail=1,again=1),dict(budget=1,again=1),
 dict(raw=80,again=1),dict(stale=1,again=1),dict(queued=0,again=1)]]
# All byte-sized raw statuses against independent mask/host routing combinations.
matrix = [case(raw=s,mask=m,dest=d,queued=1,budget=1)
          for s in range(256) for m in (0,16,64,80,255) for d in (0,16,64,80,255)]

def run(p, data):
    z = subprocess.run([str(p)],input=data,capture_output=True,timeout=10)
    if z.returncode or len(z.stdout) != 128:
        raise RuntimeError(f'INVALID {p.name}: rc={z.returncode} bytes={len(z.stdout)} {z.stderr!r}')
    return z.stdout

def compile_om(t, source, name):
    z = subprocess.run([omc],input=(source+'\n'+peer+'\n'+trace).encode(),capture_output=True)
    if z.returncode:
        raise RuntimeError(f'INVALID compile {name}: {z.stderr.decode()}')
    p=t/name; p.write_bytes(z.stdout); p.chmod(0o700)
    return p

with tempfile.TemporaryDirectory(prefix='gsp-irq-') as td:
    t=pathlib.Path(td)
    ref=t/'ref'
    subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',str(r/'tests/irq_ref.c'),'-o',str(ref)],check=True)
    p=compile_om(t,policy,'irq')
    cases=[x[1] for x in named]+more+matrix
    want=[run(ref,x) for x in cases]
    for i,(name,_,expected) in enumerate(named):
        v=list(struct.unpack('<16Q',want[i])); v[0]-=32
        if tuple(v[:9])!=expected or v[15]!=0:
            raise RuntimeError(f'INVALID referee {name}: {v}, expected {expected}')
    for i,data in enumerate(cases):
        if run(p,data)!=want[i]:
            raise RuntimeError(f'FAIL differential case {i}: {list(data)}')
    print(f'irq_host: PASS {len(cases)} exact C/model differential cases, including {len(named)} independently asserted boundaries')
    controls=[
      ('ack-before-drain','iqclear IQSW\nr = iqpump budget','r = iqpump budget\niqclear IQSW'),
      ('missing-ack','iqclear IQSW','note omitted acknowledgement'),
      ('wrong-ack-mask','iqclear IQSW','iqclear 16'),
      ('late-clear','put iqpend 0 iqread','iqclear IQSW\nput iqpend 0 iqread'),
      ('stale-generation','if ne gen get iqgen 0','if false'),
      ('hardware-admission','if ne get iqmode 0 0','if false'),
      ('inactive-access','if not iqpm','if false'),
      ('quarantine-latch','put iqstate 0 2','put iqstate 0 1'),
      ('missing-mask','iqmask\nput iqstate','note omitted mask\nput iqstate'),
      ('budget','if ge get iqdone 0 budget','if false'),
      ('unsupported-source','if ne and p not IQSW 0','if false'),
      ('lockdown-access','if eq r 2','if false'),
      ('peer-error','if lt r 0\nret iqstop -15','if lt r 0\nret 0'),
      ('reinitialization','if ne get iqstate 0 0','if false'),
    ]
    # Each mutant must compile, run with rc=0 and well-formed output, then differ in behavior.
    # A crash, trap, setup error or compiler refusal is INVALID, never a detected control.
    for name,old,new in controls:
        if policy.count(old)!=1: raise RuntimeError('INVALID mutant anchor '+name)
        mutant=compile_om(t,policy.replace(old,new),name)
        killed=False
        for data,expected in zip(cases[:len(named)+len(more)],want):
            if run(mutant,data)!=expected:
                killed=True; break
        if not killed: raise RuntimeError('SURVIVED '+name)
        print('DETECTED',name)
    print('irq source sha256',hashlib.sha256((policy+'\n'+peer+'\n'+trace).encode()).hexdigest())
    print('irq binary sha256',hashlib.sha256(p.read_bytes()).hexdigest())
    print(f'irq_host: PASS {len(controls)} compiling behavior mutants; HOST_MODEL only; physical IRQ/firmware/GB10 NOT_RUN')
PY
