#!/bin/sh
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
set -eu
R=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
OMC=${IRQ_OMC:-$R/build/irq-omc}
. "$R/tools/irq-omc.pin"
a=$(sha256sum "$OMC"); a=${a%% *}
[ "$a" = "$OMC_SHA256" ] || { echo 'irqcmd_host: INVALID compiler pin' >&2; exit 2; }
export R OMC
python3 - <<'PY'
import os, pathlib, struct, subprocess, tempfile
r=pathlib.Path(os.environ['R']); omc=os.environ['OMC']
units=(r/'tools/ogd.units').read_text().splitlines()
parts={name:(r/name).read_text() for name in units if name!='ogd.om'}
parts['tests/irqcmd_trace.om']=(r/'tests/irqcmd_trace.om').read_text()
# WolframLanguageEvaluator:{8*8,8*8+40}->{64,104} bytes per status/capture record.
cases={
 'pre-admission':[1,4,7], 'full':[0]+[1]*9,
 'ordered':[0,1,2,4,5,4,5,4], 'stale-ack':[0,1,4,6,5],
 'double-ack':[0,1,4,5,5], 'immutable':[0,1,4,9,5],
 'revoke-held':[0,1,4,7,5,1,4], 'no-implicit-reset':[0,0],
 'duplicate-sequence':[0,1,3,11], 'bad-op':[0,10],
 'non-model':[0,1,8,1,4,5,7], 'wrap':[0]+[1,4,5]*24,
}
def reference(commands):
    mode=state=prod=cons=seq=held=0; slots=[bytes(40) for _ in range(8)]; item=bytes(40); out=b''
    for op in commands:
        status=0
        if op==0:
            if state: status=-4
            else: mode=state=1
        elif op==8: mode=0
        elif op==9:
            value=bytearray(slots[cons%8]); value[8]=99; slots[cons%8]=bytes(value)
        elif op in (1,2,3,10,11):
            newseq=seq+1 if op in (1,2,10) else seq if op==3 else 0
            function=op if op in (1,2) else 3 if op==10 else 1
            if mode!=1: status=-95
            elif state!=1 or newseq==0 or newseq<=seq: status=-4
            elif function not in (1,2): status=-1
            elif prod-cons>=8: status=-2
            else:
                slots[prod%8]=struct.pack('<5Q',function,newseq,16,32,4); prod+=1; seq=newseq
        elif op==4:
            if mode!=1: status=-95
            elif state!=1 or held: status=-4
            elif prod==cons: status=0
            else: item=slots[cons%8]; held=1; status=1
        elif op in (5,6):
            token=struct.unpack('<5Q',item)[1]+int(op==6)
            if mode!=1: status=-95
            elif state!=1 or held!=1 or token==0 or token!=struct.unpack('<5Q',item)[1]: status=-4
            else: held=0; cons+=1
        elif op==7:
            if mode!=1: status=-95
            elif state!=1: status=-4
            else: state=2; held=0
        fields=struct.unpack('<5Q',item)
        out+=struct.pack('<8Q',status+128,prod,cons,state,held,seq,fields[0],fields[1])+item
    return out

def build(t,sources,name):
    z=subprocess.run([omc],input='\n'.join(sources.values()).encode(),capture_output=True)
    if z.returncode: raise RuntimeError(f'INVALID compile {name}: {z.stderr.decode()}')
    p=t/name; p.write_bytes(z.stdout); p.chmod(0o700); return p

def run(p,commands):
    z=subprocess.run([str(p)],input=bytes(commands),capture_output=True,timeout=5)
    if z.returncode or len(z.stdout)!=104*len(commands): raise RuntimeError(f'INVALID run {p.name}: {z.returncode} {z.stderr!r}')
    return z.stdout

mutants=[
 ('early-consumer','gsp/irqcmd.om','put iqchold 0 1','put iqccons 0 add get iqccons 0 1\nput iqchold 0 1','ordered'),
 ('wrong-sequence','gsp/irqcmd.om','if or eq seq 0 ne seq iqcget 1','if eq seq 0','stale-ack'),
 ('double-ack','gsp/irqcmd.om','if or ne get iqcstate 0 1 ne get iqchold 0 1','if ne get iqcstate 0 1','double-ack'),
 ('revoke-publishes','gsp/irqcmd.om','put iqcstate 0 2','put iqccons 0 get iqcprod 0\nput iqcstate 0 2','revoke-held'),
 ('live-alias','gsp/irqcmd.om','v = ulong 0\nfor i ulong 8\nv = or v shl ulong get iqcitem add mul word 8 i mul i 8','o = add mul rem get iqccons 0 8 40 mul word 8\nv = ulong 0\nfor i ulong 8\nv = or v shl ulong get iqcmd add o i mul i 8','immutable'),
]
with tempfile.TemporaryDirectory(prefix='irqcmd-') as td:
    t=pathlib.Path(td); p=build(t,parts,'commands')
    for name,commands in cases.items():
        if run(p,commands)!=reference(commands): raise RuntimeError(f'FAIL {name}')
    print(f'irqcmd_host: PASS {len(cases)} independent five-word queue/ownership cases')
    for name,path,old,new,case in mutants:
        if old not in parts[path]: raise RuntimeError(f'INVALID mutation {name}')
        changed=dict(parts); changed[path]=changed[path].replace(old,new,1)
        p=build(t,changed,name)
        if run(p,cases[case])==reference(cases[case]): raise RuntimeError(f'FAIL undetected {name}')
    print(f'irqcmd_host: PASS {len(mutants)} compiling terminating behavior mutants; physical MMU/TLB completion NOT_RUN')
PY
