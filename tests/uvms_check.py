#!/usr/bin/env python3
"""Independent interval/map model and byte-exact service acceptance. Test oracle only."""
import argparse
import hashlib
import os
from pathlib import Path
import random
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BASE, WIN, PAGE, PA52 = 4294967296, 268435456, 4096, 4503599627370496
PACK = lambda *v: struct.pack('<' + 'Q'*len(v), *v)

def fault(va, access=0, kind=1, valid=1, replay=1, enable=1):
    return struct.pack('<8I', 0, 0, va & 4294963200, va >> 32, 17, 0, 0,
                       kind | replay << 7 | access << 16 | enable << 30 | valid << 31)

def counter(va, value, cpu=False, valid=True, physical=False, aperture=2):
    return struct.pack('<8I', (not cpu) | physical << 1 | aperture << 8, 0,
                       va & 4294967295, va >> 32, 0, 19, value, valid << 31)

class Model:
    def __init__(self):
        self.live = False
        self.ranges = []
        self.tables = {()}
        self.ptes = {}
        self.ring = [bytes(32) for _ in range(16)]
        self.get = self.put = self.overflow = 0
        self.q = [bytes(40) for _ in range(8)]
        self.mode = self.state = 1
        self.seq = self.prod = self.cons = self.bad = 0
        self.events = []
        self.ledger = [None]*128
        self.init = False
        self.uuid = None
        self.vs = False
        self.client = self.fd = self.groups = 0
        self.objects = {}
        self.ioout = b''
        self.counter_fields = [0,0,0,0]

    def find(self, va):
        return next((r for r in self.ranges if r[0] <= va < r[0]+r[1]), None)

    def add(self, va, size, pa, policy):
        if not self.live: return 7
        if any(v % PAGE for v in (va, size, pa)): return 2
        if not size or not BASE <= va < BASE+WIN or size > BASE+WIN-va: return 6
        if pa >= PA52 or size > PA52-pa: return 6
        if pa and pa < 2147549184 and pa+size > 2147483648: return 6
        if policy > 63: return 1
        if any(va < r[0]+r[1] and r[0] < va+size for r in self.ranges): return 3
        if len(self.ranges) == 64: return 4
        self.ranges.append([va,size,pa,policy&1,(policy>>1)&3,(policy>>3)&1,(policy>>4)&1,(policy>>5)&1])
        self.ranges.sort()
        return 0

    def split(self, va):
        if va % PAGE: return 2
        r = self.find(va)
        if r is None: return 5
        if va == r[0]: return 1
        if len(self.ranges) == 64: return 4
        left, right = r.copy(), r.copy()
        left[1] = va-r[0]
        right[:3] = va, r[1]-left[1], r[2]+left[1] if r[2] else 0
        self.ranges.remove(r)
        self.ranges.extend([left,right]); self.ranges.sort()
        return 0

    def merge(self, va):
        r = self.find(va)
        if r is None: return 5
        k = self.ranges.index(r)
        if k+1 == len(self.ranges): return 5
        t = self.ranges[k+1]
        if r[0]+r[1] != t[0]: return 1
        if (r[2]+r[1] if r[2] else 0) != t[2]: return 1
        if r[3:] != t[3:]: return 7
        r[1] += t[1]; self.ranges.remove(t)
        return 0

    def remove(self, va, size):
        if va % PAGE or size % PAGE: return 2
        r = self.find(va)
        if r is None: return 5
        if r[:2] != [va,size]: return 1
        if self.prod != self.cons: return 3
        self.ranges.remove(r)
        for p in list(self.ptes):
            if va <= p < va+size: del self.ptes[p]
        for k,p in enumerate(self.ledger):
            if p and va <= p[0] < va+size: self.ledger[k] = None
        return 0

    def service(self, pkt):
        w = struct.unpack('<8I', pkt)
        va, access = ((w[3]<<32)|(w[2]&4294963200)), (w[7]>>16)&15
        valid, enable, replay, kind = w[7]>>31, (w[7]>>30)&1, (w[7]>>7)&1, w[7]&31
        r = self.find(va)
        if not valid: action = 8
        elif not self.live or self.bad or not enable or not replay or kind >= 3 or access > 3: action = 11
        elif r is None or r[7] or not r[2]: action = 10
        elif r[6] and access in (1,2): action = 11
        else: action = 9
        if action != 9:
            self.events.append([va,access,action,0,0,0]); return action
        if len(self.events) == 16: return 4
        if self.mode != 1 or self.state != 1 or self.prod-self.cons > 6 or self.seq > 18446744073709551613 or self.prod > 18446744073709551613: return 4
        slot = next((k for k,p in enumerate(self.ledger) if p and p[0] == va), None)
        if slot is None: slot = next((k for k,p in enumerate(self.ledger) if p is None), None)
        if slot is None: return 4
        pa = r[2]+va-r[0]
        mask = 2 if access in (1,2) else (3 if r[5] or not r[3] or r[4]&1 else 2)
        pte = pa | 5 | (32 if r[6] or (r[5] and access not in (1,2)) else 0)
        if va in self.ptes and self.ptes[va] != pa:
            self.events.append([va,access,11,0,0,0]); return 11
        needed = {(shift,va >> shift) for shift in (56,47,38,29,21)}
        if len(self.tables | needed) > 16:
            self.events.append([va,access,11,0,0,0]); return 11
        self.tables |= needed
        self.ptes[va] = pa
        old = self.ledger[slot]
        self.ledger[slot] = [va,mask,old[2] if old else 0]
        for op in (2,1):
            self.seq += 1
            self.q[self.prod % 8] = PACK(op,self.seq,va,pa,mask)
            self.prod += 1
        self.events.append([va,access,9,pa,pte,mask])
        return 9

    def ioctl(self, cmd, size, data):
        sizes = {805306369:16,37:40,38:20,23:16,33:9264,34:24,25:32,39:8}
        if cmd not in sizes or sizes[cmd] != size: return 1
        out = bytearray(data[:size])
        # Input bytes live in persistent staging exactly as a caller-owned argument buffer.
        u32 = lambda o: struct.unpack_from('<I',data,o)[0]
        u64 = lambda o: struct.unpack_from('<Q',data,o)[0]
        rc = 0
        if cmd == 805306369:
            if self.init: rc = 3
            elif u64(0) > 1: rc = 1
            elif self.live: rc = 3
            else: self.live = self.init = True; self.ranges=[]; self.ptes={}; self.tables={()}
        elif not self.init: rc = 7
        elif cmd == 37:
            if self.uuid is not None: rc = 3
            elif not any(data[:16]) or not u32(28) or u32(24) >= 2147483648: rc = 1
            else:
                self.uuid = data[:16]; self.fd = u32(24); self.client = u32(28)
                struct.pack_into('<II',out,16,0,4294967295)
        elif cmd == 38:
            if self.uuid is None or data[:16] != self.uuid: rc = 5
            elif self.ranges: rc = 3
            else: self.uuid = None; self.vs = False
        elif cmd == 23:
            self.groups += 1; struct.pack_into('<Q',out,0,self.groups)
        elif cmd == 25:
            if self.uuid is None or data[:16] != self.uuid: rc = 5
            elif self.vs: rc = 3
            elif u32(16) != self.fd or u32(20) != self.client or not u32(24): rc = 1
            else: self.vs = True
        elif cmd == 33:
            if self.uuid is None or not self.vs: rc = 7
            elif u64(9240) != 1 or data[24:40] != self.uuid or any(data[40:60]): rc = 1
            elif u32(9248) != self.fd or u32(9252) != self.client: rc = 7
            elif u32(9256) not in self.objects: rc = 5
            else:
                pa, cap = self.objects[u32(9256)]; off, length = u64(16), u64(8)
                if off > cap or length > cap-off: rc = 6
                else: rc = self.add(u64(0),length,pa+off,5)
        elif cmd == 34: rc = self.remove(u64(0),u64(8))
        else: struct.pack_into('<I',out,0,1)
        statusoff = {805306369:8,37:36,38:16,23:8,33:9260,34:16,25:28,39:4}[cmd]
        struct.pack_into('<I',out,statusoff,0 if rc == 0 else {7:64,3:23}.get(rc,31))
        self.ioout = bytes(out)
        return rc

    def step(self, request):
        op,a,b,c,d,e,f,payload = request
        self.events=[]; self.ioout=b''
        rc = 1
        if op == 1:
            rc = 3 if self.live else 0
            if not rc: self.live=True; self.ranges=[]; self.ptes={}; self.tables={()}
        elif op == 2:
            rc = 5 if not self.live else (3 if self.ranges or self.prod!=self.cons or self.get!=self.put else 0)
            if not rc: self.live=False
        elif op == 3: rc=self.add(a,b,c,d)
        elif op == 4: rc=self.split(a)
        elif op == 5: rc=self.merge(a)
        elif op == 6: rc=self.remove(a,b)
        elif op == 7:
            rc=4 if self.put-self.get >=16 else 0
            if rc: self.overflow=1
            else: self.ring[self.put%16]=payload; self.put+=1
        elif op == 8:
            rc=0; seen=set()
            for _ in range(16):
                if self.get == self.put: break
                p=self.ring[self.get%16]; w=struct.unpack('<8I',p)
                if not w[7]>>31: break
                key=((w[3]<<32)|(w[2]&4294963200),(w[7]>>16)&15)
                benign=bool((w[7]>>30)&1 and (w[7]>>7)&1 and w[7]&31<3)
                if not (benign and key in seen):
                    if benign: seen.add(key)
                    action=self.service(p)
                    if action==4: rc=4; break
                p=bytearray(p); p[31]&=127
                self.ring[self.get%16]=bytes(p); self.get+=1
        elif op == 9:
            rc=3 if self.get != self.put else 0
            if not rc: self.overflow=0
        elif op == 10:
            w=struct.unpack('<8I',payload)
            va=((w[3]<<32)|w[2])&~4095
            slot=next((k for k,p in enumerate(self.ledger) if p and p[0]==va),None)
            if not 1 <= a <=65535: rc=1
            elif not w[7]>>31: rc=8
            elif w[0]&2 or (w[0]>>8)&3 !=2: rc=1
            else:
                self.counter_fields = [va,w[6]&65535,w[0]&1,w[5]&1048575]
                rc = None
            if rc is None:
                if self.find(va) is None or slot is None: rc=5
                else:
                    value=w[6]&65535; self.ledger[slot][2]=value
                    if value<a or (not w[0]&1 and self.find(va)[3]==1): rc=8
                    else: rc=self.service(fault(va))
        elif op == 11: rc=self.ioctl(a,b,payload)
        elif op == 12:
            if not a or not b: rc=1
            elif b%PAGE or c%PAGE: rc=2
            elif not c or b>=PA52 or c>PA52-b or (b<2147549184 and b+c>2147483648): rc=6
            elif a in self.objects: rc=3
            elif len(self.objects)==8: rc=4
            else: self.objects[a]=(b,c); rc=0
        elif op == 13: self.cons=self.prod; rc=0
        elif op == 14:
            rc=5 if self.get==self.put else 0
            if not rc:
                p=bytearray(self.ring[self.get%16]); p[31]|=128; self.ring[self.get%16]=bytes(p)
        elif op == 15: self.mode,self.state=a,b; rc=0
        elif op == 16:
            if self.mode != 1 or self.state != 1 or self.prod-self.cons >= 8: rc=1
            else:
                self.seq+=1; self.q[self.prod%8]=PACK(1,self.seq,0,0,0); self.prod+=1; rc=0
        header=PACK(rc,int(self.live),len(self.ranges),len(self.events),self.get,self.put,self.overflow,len(self.ioout))
        ledger=b''.join(PACK(*(p or [0,0,0])) for p in self.ledger)
        return header+b''.join(PACK(*r) for r in self.ranges)+b''.join(PACK(*r) for r in self.events)+PACK(self.mode,self.state,self.seq,self.prod,self.cons,self.bad)+b''.join(self.q)+b''.join(self.ring)+ledger+PACK(*self.counter_fields)+self.ioout


def req(op,*args,payload=b''):
    return (op,*args,*(0 for _ in range(6-len(args))),payload)

def suite():
    # Focused service traces, then a separate deterministic interval fuzz.
    q=[req(1),req(1),req(3,BASE,8*PAGE,1073741824,13)]
    q += [req(7,payload=fault(BASE)),req(7,payload=fault(BASE+7)),req(7,payload=fault(BASE,1)),req(7,payload=fault(BASE+PAGE)),req(8),req(13)]
    q += [req(10,10,payload=counter(BASE,9)),req(10,10,payload=counter(BASE,10)),req(13),req(10,1,payload=counter(BASE,99,physical=True)),req(10,0,payload=counter(BASE,1)),req(10,10,payload=counter(BASE,10,valid=False))]
    q += [req(7,payload=fault(BASE+2*PAGE,valid=0)),req(8),req(14),req(8),req(13)]
    # Queue capacity is reserved before PTE or residency mutation; retry preserves ring GET.
    q += [req(7,payload=fault(BASE+j*PAGE)) for j in range(8)]
    q += [req(8),req(8),req(13),req(8),req(13)]
    q += [req(7,payload=fault(BASE+j*PAGE)) for j in range(3)]
    q += [req(8),req(16),req(7,payload=fault(BASE+7*PAGE)),req(8),req(13),req(8),req(13)]
    q += [req(7,payload=fault(BASE+64*PAGE)) for _ in range(17)]
    q += [req(9),req(8),req(9)]
    q += [req(7,payload=fault(BASE,kind=3)),req(7,payload=fault(BASE,replay=0)),req(7,payload=fault(BASE,enable=0)),req(7,payload=fault(BASE,access=7)),req(8)]
    q += [req(4,BASE+4*PAGE),req(5,BASE),req(6,BASE,8*PAGE),req(2),req(1),req(3,BASE,PAGE,1073741824,16),req(7,payload=fault(BASE,1)),req(8),req(6,BASE,PAGE),req(3,BASE,PAGE,0,0),req(7,payload=fault(BASE)),req(8),req(6,BASE,PAGE)]
    # Removing backing with unconsumed replay records or reusing a space with live faults is refused.
    q += [req(3,BASE,PAGE,1073741824,0),req(7,payload=fault(BASE)),req(8),req(6,BASE,PAGE),req(2),req(13),req(6,BASE,PAGE),req(7,payload=fault(BASE)),req(2),req(8),req(2),req(1)]
    rng=random.Random(20261105)
    for _ in range(10000):
        op=rng.choice([3,3,4,5,6])
        va=BASE+rng.randrange(128)*PAGE+rng.choice([0,0,0,1])
        size=rng.randrange(1,9)*PAGE
        if op==3: q.append(req(op,va,size,1073741824+(va-BASE)//PAGE*PAGE,rng.randrange(64)))
        elif op==6: q.append(req(op,va,size))
        else: q.append(req(op,va))
    return q

def capacity_suite():
    q=[req(1)]
    q += [req(3,BASE+2*j*PAGE,PAGE,1073741824+2*j*PAGE,0) for j in range(65)]
    q += [req(3,BASE+1,PAGE,1073741824,0),req(3,BASE+WIN,PAGE,1073741824,0)]
    q += [req(6,BASE+2*j*PAGE,PAGE) for j in range(64)]
    q += [req(2),req(1),req(3,BASE,WIN,1073741824,0)]
    for j in range(16):
        q += [req(7,payload=fault(BASE+j*2097152)),req(8),req(13)]
    return q

def io_suite():
    uuid=bytes(range(1,17))
    reg=bytearray(40); reg[:16]=uuid; struct.pack_into('<III',reg,24,7,11,0)
    vs=bytearray(32); vs[:16]=uuid; struct.pack_into('<III',vs,16,7,11,19)
    mapping=bytearray(9264); struct.pack_into('<QQQ',mapping,0,BASE,2*PAGE,0); mapping[24:40]=uuid
    struct.pack_into('<QIII',mapping,9240,1,7,11,23)
    badmapping=bytearray(mapping); struct.pack_into('<I',badmapping,9256,24)
    q=[req(11,39,8,payload=bytes(8)),req(11,805306369,16,payload=PACK(0,0)),req(11,805306369,16,payload=PACK(0,0))]
    q += [req(11,37,40,payload=bytes(reg)),req(11,23,16,payload=bytes(16)),req(11,25,32,payload=bytes(vs)),req(12,23,1073741824,4*PAGE),req(11,33,9264,payload=bytes(badmapping)),req(11,33,9264,payload=bytes(mapping)),req(11,38,20,payload=uuid+bytes(4)),req(11,34,24,payload=PACK(BASE,2*PAGE,0)),req(11,38,20,payload=uuid+bytes(4)),req(11,39,8,payload=bytes(8)),req(11,999,8,payload=bytes(8))]
    q += [req(11,cmd,1,payload=b'\0') for cmd in (805306369,37,38,23,33,34,25,39)]
    q += [req(11,39,9,payload=bytes(9))]
    return q

UNITS=['range','ring','resident','service','ioctl']
MUTANTS={
 'range':[('if lt sget i 0 add va size','if gt sget i 0 add va size'),('sset i 1 off','sset i 1 add off UV4K')],
 'ring':[('put fbov 0 1','put fbov 0 0'),('if eq get fbacc j get uvfacc 0','if eq get fbacc j get fbacc j')],
 'resident':[('if lt get scval 0 limit','if le get scval 0 limit'),('put spage add mul j 3 f 0','put spage add mul j 3 f 1')],
 'service':[('if gt sub get iqcprod 0 get iqccons 0 6','if gt sub get iqcprod 0 get iqccons 0 7'),('r = iqcommand 2 add','r = iqcommand 1 add')],
 'ioctl':[('if ne need size','if lt need size'),('sistore 0 4 1','sistore 0 4 0')],
}

def abi_check(tmp):
    vendor=Path(os.environ.get('OGKM',str(Path.home()/'work/nvidia-gsp-vendor')))
    pin='20e4e6e19cc26ba47b5cbe23130a396be100c427'
    actual=subprocess.check_output(['git','-C',str(vendor),'rev-parse','HEAD'],text=True).strip()
    if actual != pin: raise RuntimeError('NVIDIA header source pin mismatch')
    includes=['kernel-open/nvidia-uvm','src/common/sdk/nvidia/inc','kernel-open/common/inc']
    cmd=['taskset','-c','10-14','nice','-n','10','cc']
    cmd += ['-I'+str(vendor/p) for p in includes]
    cmd += [str(ROOT/'tests/uvms_offsets.c'),'-o',str(tmp/'offsets')]
    subprocess.run(cmd,check=True)
    result=subprocess.check_output([str(tmp/'offsets')])
    if result != (ROOT/'tests/uvms-abi.txt').read_bytes(): raise AssertionError('host cc offsetof ABI mismatch')
    print('UVMS ABI PASS vendor='+pin+' host cc sizeof/offsetof')

def build(tmp, mutation=None):
    omc=Path(os.environ.get('UVM_OMC','/home/drakestapleton/work/cudastack/omega-mv/seed/out/omc'))
    digest=hashlib.sha256(omc.read_bytes()).hexdigest()
    if digest!='2c82480596bbdc50cda9626866209ef662d5834f278f839ff4ce0250c495029f': raise RuntimeError('compiler pin mismatch')
    adapter=Path(os.environ.get('UVM_QUEUE_ROOT',str(ROOT.parent/'DriverOmega')))
    queuepin='b06b3f9a3dd1e74a3099350760cb3d26a3f33577'
    def queue_source(path):
        return subprocess.check_output(['git','-C',str(adapter),'show',queuepin+':'+path],text=True)
    queue=queue_source('gsp/irqqueue.om')
    marker='note Explicit model-only UVM command queue'
    if queue.count(marker)!=1: raise RuntimeError('queue model extraction marker changed')
    queue=queue[queue.index(marker):]
    parts=[(ROOT/'uvm'/f'{unit}.om').read_text() for unit in ['fmt','pt','fault']]
    parts += [queue,queue_source('gsp/irqcmd.om')]
    for unit in UNITS:
        src=(ROOT/'uvm'/f'{unit}.om').read_text()
        if mutation and unit==mutation[0]:
            old,new=mutation[1:]
            if src.count(old)!=1: raise RuntimeError(f'mutant site {unit}: {src.count(old)}')
            src=src.replace(old,new)
        parts.append(src)
    parts.append((ROOT/'tests/uvms_trace.om').read_text())
    src='\n'.join(parts)
    source=tmp/'service.om'; source.write_text(src)
    binary=tmp/'service'
    p=subprocess.run(['taskset','-c','10-14','nice','-n','10',str(omc)],input=src.encode(),capture_output=True)
    if p.returncode:
        message=p.stderr.decode()
        import re
        match=re.search(r'line (\d+)',message)
        if match:
            line=int(match[1])
            message += '\n'+'\n'.join(f'{n+1}: {s}' for n,s in enumerate(src.splitlines()) if line-6 <= n <= line+2)
        raise RuntimeError(f'compile rc={p.returncode}: {message}')
    binary.write_bytes(p.stdout); binary.chmod(0o755)
    if mutation is None:
        print('COMPILER sha256='+digest)
        print('SOURCE sha256='+hashlib.sha256(src.encode()).hexdigest())
        print('BINARY sha256='+hashlib.sha256(p.stdout).hexdigest())
        print('QUEUE sha256='+hashlib.sha256(queue.encode()).hexdigest())
        print('QUEUE source-pin='+queuepin+' dependency=omega-gpu-driver#11')
    return binary

def compare(binary, cases, negative=False):
    data=b''.join(PACK(*r[:7],len(r[7]))+r[7] for r in cases)
    m=Model(); expected=b''.join(m.step(r) for r in cases)
    p=subprocess.run(['taskset','-c','10-14','nice','-n','10',str(binary)],input=data,capture_output=True)
    if p.returncode: raise RuntimeError(f'runtime rc={p.returncode} stderr={p.stderr!r}')
    if negative: p.stdout=bytes([p.stdout[0]^1])+p.stdout[1:]
    if p.stdout != expected:
        at=next((i for i,(x,y) in enumerate(zip(p.stdout,expected)) if x!=y),min(len(p.stdout),len(expected)))
        return False,f'byte={at} actual={p.stdout[at:at+16].hex()} expected={expected[at:at+16].hex()} lengths={len(p.stdout)}/{len(expected)}'
    return True,f'requests={len(cases)} bytes={len(expected)}'

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--mutants',action='store_true'); args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='uvms-') as td:
        tmp=Path(td); abi_check(tmp); binary=build(tmp)
        for name,cases in [('service+range-fuzz',suite()),('capacity',capacity_suite()),('ioctl',io_suite())]:
            ok,msg=compare(binary,cases)
            if not ok: raise AssertionError(name+' '+msg)
            print('UVMS '+name+' PASS '+msg)
        ok,msg=compare(binary,io_suite(),negative=True)
        if ok: raise AssertionError('flipped-output negative control accepted')
        print('UVMS CHECKER NEGATIVE PASS rejected flipped output '+msg)
        if args.mutants:
            for unit,changes in MUTANTS.items():
                for n,(old,new) in enumerate(changes,1):
                    binary=build(tmp,(unit,old,new))
                    killed=False
                    for cases in (suite(),capacity_suite(),io_suite()):
                        ok,msg=compare(binary,cases)
                        if not ok: killed=True; break
                    if not killed: raise AssertionError(f'survived {unit}-{n}')
                    print(f'UVMS MUTANT {unit}-{n} KILLED {msg}')
        print('UVMS PASS host-only; chip NOT_RUN')
if __name__=='__main__': main()
