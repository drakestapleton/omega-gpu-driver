#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# HOST_MODEL mapped GSP transport. No VFIO/device open. Independent declarative wire outcomes.
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
OMC=${IRQ_OMC:-$R/build/irq-omc}
. "$R/tools/irq-omc.pin"
a=$(sha256sum "$OMC"); a=${a%% *}
[ "$a" = "$OMC_SHA256" ] || { echo 'irqqueue_host: INVALID compiler pin' >&2; exit 2; }
export R OMC
python3 - <<'PY'
import os, pathlib, struct, subprocess, tempfile
r=pathlib.Path(os.environ['R']); omc=os.environ['OMC']
files=['tests/dma_replay.om','gsp/mmio.om','gsp/sim.om','gsp/seq.om',
       'chan/gmmu.om','chan/mem.om','chan/chan.om','chan/sim.om','tests/dma_check.om',
       'gsp/rpc.om','gsp/sysinfo.om','chan/params.om','gsp/boot.om','gsp/arena.om',
       'gsp/connect.om','gsp/owned.om','gsp/profile.om','gsp/dispatch.om',
       'chan/complete.om','chan/rmchan.om','tests/arena_trace.om','tests/rpc_trace.om',
       'gsp/transport.om','gsp/notify.om','gsp/service.om','gsp/irqqueue.om',
       'tests/transport_trace.om','tests/irqqueue_trace.om']
parts={}
for i,name in enumerate(files):
    s=(r/name).read_text()
    if name.startswith('tests/') and name!='tests/irqqueue_trace.om':
        s=s.replace('fn main to int',f'fn qrfixture{i} to int')
    parts[name]=s
# Exact field expectations constrain behavior independently of the transport and adapter implementations.
# capture,handler,initial-consumer,captured-consumer,final-consumer,local-consumer,
# pending,transport-state,boot-state,adapter-state,lockdown,rx-sequence,delay-count,delay-value,probe,dead.
def expected(**kw):
    v=dict(c=1,h=1,initial=0,captured=0,final=1,local=1,pending=0,transport=1,
           boot=5,adapter=0,lock=0,rx=1,delay_count=0,delay_value=0,probe=-6,dead=0)
    v.update(kw)
    out=list(v.values()); out[0]+=32; out[1]+=32; out[14]+=32
    return struct.pack('<16Q',*out)
want={i:expected() for i in (0,7,9,10,11)}
want.update({
 1:expected(boot=4,delay_count=1,delay_value=5),
 2:expected(h=2,final=0,pending=2,boot=4,adapter=2,lock=1),
 3:expected(c=-3,h=0,final=0,local=0,pending=2,transport=2,boot=12,adapter=3,rx=0,dead=1),
 4:expected(h=-13,final=0,pending=2,transport=2,boot=12,adapter=3,dead=1),
 5:expected(h=-6,transport=2,boot=12,adapter=3,dead=1),
 6:expected(h=-13,final=0,pending=2,transport=2,boot=12,adapter=3,dead=1),
 8:expected(boot=4,delay_count=1,delay_value=5),
 13:expected(c=0,h=0,final=0,local=0,boot=4,rx=0),
 14:expected(c=-6,h=0,final=0,local=0,transport=2,boot=12,adapter=3,rx=0,dead=1),
 15:expected(c=-1,h=0,final=0,local=0,pending=2,transport=2,boot=12,adapter=3,rx=0,dead=1),
})
def build(t,pieces,name):
    source='\n'.join(pieces.values())
    z=subprocess.run([omc],input=source.encode(),capture_output=True)
    if z.returncode: raise RuntimeError(f'INVALID compile {name}: {z.stderr.decode()}')
    p=t/name; p.write_bytes(z.stdout); p.chmod(0o700); return p

def run(p,mode):
    z=subprocess.run([str(p)],input=bytes([mode]),capture_output=True,timeout=10)
    if z.returncode or len(z.stdout)!=128:
        raise RuntimeError(f'INVALID runtime {p.name} mode{mode}: rc={z.returncode} bytes={len(z.stdout)} stderr={z.stderr!r}')
    return z.stdout

def change(path,old,new):
    if old not in parts[path]: raise RuntimeError(f'INVALID missing mutation {old}')
    p=dict(parts); p[path]=p[path].replace(old,new,1); return p

store='x = mapset get mmwh 0 add get qtcmd 0 32 4 rqget32 0 32'
mutants=[
 ('early-consumer','gsp/transport.om','ret 1\nend\nfn qthandled',
  'early = mapset get mmwh 0 add get qtcmd 0 32 4 rqget32 0 32\nret 1\nend\nfn qthandled'),
 ('missing-publication','gsp/transport.om',store,'x = long 0'),
 ('completion-proof','gsp/transport.om','if ne get qthand 0 1\nret -6\nend','if false\nret -6\nend'),
 ('stale-completion','gsp/transport.om','if or ne get qtpend 0 2 ne token get qttok 0','if false'),
 ('semantic-skipped','gsp/irqqueue.om','r = drvstep ne get qruse 0 0','r = long 1'),
 ('sequencer-is-not-lockdown','gsp/irqqueue.om','put qthold 0 0\nif lt r 0',
  'put qthold 0 0\nif eq r 2\nret 2\nend\nif lt r 0'),
 ('capture-is-immutable','gsp/irqqueue.om','r = drvstep ne get qruse 0 0',
  'late = mapread get mmwh 0 add get qtstat 0 RQSLOT rqout 0 RQSLOT\nr = drvstep ne get qruse 0 0'),
 ('no-publish-after-lockdown','gsp/irqqueue.om','put qrlock 0 1',
  'late = mapset get mmwh 0 add get qtcmd 0 32 4 rqget32 0 32\nput qrlock 0 1'),
 ('peer-error-is-not-empty','gsp/irqqueue.om','ret qrfail r','ret 0'),
 ('no-cursor-rollback','gsp/irqqueue.om','fn qrfail r long to long\nqtlose',
  'fn qrfail r long to long\nrqput32 0 32 get qtrd 0\nqtlose'),
]
with tempfile.TemporaryDirectory(prefix='irqqueue-') as td:
    t=pathlib.Path(td); p=build(t,parts,'queue')
    for mode,target in sorted(want.items()):
        if mode==5: continue
        got=run(p,mode)
        if got!=target: raise RuntimeError(f'FAIL mode{mode}: {struct.unpack("<16Q",got)} != {struct.unpack("<16Q",target)}')
    # A provider may report failure AFTER the store. Cursor publication is uncertain/advanced, never rolled back.
    p=build(t,change('gsp/transport.om',store,'actual = mapset get mmwh 0 add get qtcmd 0 32 4 rqget32 0 32\nx = long -5'),'postpublish-error')
    if run(p,5)!=want[5]: raise RuntimeError('FAIL post-publication error handling')
    print(f'irqqueue_host: PASS {len(want)} independent mapped wire/semantic/order cases')
    for name,path,old,new in mutants:
        p=build(t,change(path,old,new),name)
        detected=False
        for mode,target in sorted(want.items()):
            if mode==5: continue
            if run(p,mode)!=target: detected=True; break
        if not detected: raise RuntimeError(f'FAIL undetected mutant {name}')
    print(f'irqqueue_host: PASS {len(mutants)} compiling terminating behavior mutants; physical transport/firmware/GB10 NOT_RUN')
PY
