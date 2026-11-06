#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Independent fake-kernel CUSE byte oracle; real processes, sockets and eventfd.
No NVIDIA, VFIO, /dev/cuse, privileged ioctl, or device word is executed.
"""
import argparse
import hashlib
import multiprocessing as mp
import os
from pathlib import Path
import selectors
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import traceback
sys.dont_write_bytecode = True
import uvms_check as service

ROOT = Path(__file__).resolve().parents[1]
PREFIX = ['taskset', '-c', '10-14', 'nice', '-n', '10']
OMC = ROOT.parent/'omega-mv-vfioirq/seed/out/omc'
PIN = '78122a72a7bb7129271088b30093e8b3b9b52f8d'
SHA = '734bf4f3f858d56288902700cf581cdbaa4a24d1b3254a2beea014aaccf0fa38'
QUEUE = 'b06b3f9a3dd1e74a3099350760cb3d26a3f33577'
SIZES = {805306369:16,37:40,38:20,23:16,33:9264,34:24,25:32,39:8}
MUTANTS = {
 'endpoint': [
  ('if ne size add need 72', 'if lt size add need 72'),
  ('i = epfind epget 40 8\nif eq i 8\nepbegin -9 0\nret\nend\nif ne epget 48', 'i = ulong 0\nif eq i 8\nepbegin -9 0\nret\nend\nif ne epget 48'),
  ('put epclnt base 0', 'put epclnt base get epclnt base'),
  ('r = fclose get epdevice 0', 'r = long 0'),
  ('r = send fd epwire add off pos sub n pos 0', 'r = write fd epwire add off pos sub n pos'),
 ],
 'notify': [('put unbytes 0 1', 'put unbytes 0 2'), ('put unlive 0 2', 'put unlive 0 0')],
}

def compile_omega(tmp, target='endpoint', mutation=None):
    if hashlib.sha256(OMC.read_bytes()).hexdigest() != SHA:
        raise AssertionError('compiler binary pin mismatch')
    actual = subprocess.check_output(['git','-C',str(OMC.parents[2]),'rev-parse','HEAD'],text=True).strip()
    if actual != PIN:
        raise AssertionError('compiler source pin mismatch')
    def dep(path):
        return subprocess.check_output(['git','-C',str(ROOT.parent/'DriverOmega'),'show',QUEUE+':'+path],text=True)
    queue = dep('gsp/irqqueue.om')
    queue = queue[queue.index('note Explicit model-only UVM command queue'):]
    units = ['fmt','pt','fault']
    parts = ['om2', 'abstract unirq ulong'] + [(ROOT/'uvm'/f'{u}.om').read_text() for u in units]
    parts += [queue, dep('gsp/irqcmd.om')]
    for u in service.UNITS + ['notify'] + (['endpoint'] if target == 'endpoint' else []):
        text = (ROOT/'uvm'/f'{u}.om').read_text()
        if u == 'notify':
            text = text.replace('abstract unirq ulong\n', '')
        if mutation and u == mutation[0]:
            if text.count(mutation[1]) != 1:
                raise AssertionError(f'mutant site count {u}: {text.count(mutation[1])}')
            text = text.replace(mutation[1],mutation[2])
        parts.append(text)
    if target == 'notify':
        parts.append((ROOT/'tests/uvme_notify.om').read_text())
    src = '\n'.join(parts)
    out = tmp/(target+('-mutant' if mutation else ''))
    p = subprocess.run(PREFIX+[str(OMC)],input=src.encode(),capture_output=True,timeout=120)
    if p.returncode:
        import re
        m = re.search(r'line (\d+)',p.stderr.decode())
        context = ''
        if m:
            n = int(m[1]); context = '\n'.join(f'{i+1}: {x}' for i,x in enumerate(src.splitlines()) if n-5 <= i <= n+2)
        raise AssertionError(f'compile rc={p.returncode}: {p.stderr.decode()}\n{context}')
    out.write_bytes(p.stdout); out.chmod(0o755)
    if not mutation:
        print(f'{target} SOURCE sha256={hashlib.sha256(src.encode()).hexdigest()} BINARY sha256={hashlib.sha256(p.stdout).hexdigest()}',flush=True)
    return out

def abi(tmp):
    out = tmp/'offsets'
    subprocess.run(PREFIX+['cc','-std=c11','-Wall','-Wextra','-Werror',str(ROOT/'tests/uvme_offsets.c'),'-o',str(out)],check=True)
    p = subprocess.run(PREFIX+[str(out)],capture_output=True,text=True,check=True)
    expected = '''fuse_in_header 40
fuse_in_header.unique 8
fuse_in_header.pid 32
fuse_in_header.total_extlen 36
fuse_out_header 16
fuse_out_header.error 4
fuse_out_header.unique 8
cuse_init_in 16
cuse_init_out 72
cuse_init_out.flags 12
cuse_init_out.max_read 16
cuse_init_out.spare 32
fuse_open_in 8
fuse_open_out 16
fuse_open_out.open_flags 8
fuse_release_in 24
fuse_flush_in 24
fuse_ioctl_in 32
fuse_ioctl_in.flags 8
fuse_ioctl_in.cmd 12
fuse_ioctl_in.arg 16
fuse_ioctl_in.in_size 24
fuse_ioctl_in.out_size 28
fuse_ioctl_out 16
fuse_ioctl_out.flags 4
fuse_ioctl_out.in_iovs 8
fuse_ioctl_out.out_iovs 12
fuse_ioctl_iovec 16
fuse_ioctl_iovec.len 8
flags 1 2 4 33
'''
    assert p.stdout == expected, (p.stdout,expected)
    print('CUSE ABI PASS sizeof/offsetof measured by host cc; header-sha256='+hashlib.sha256(Path('/usr/include/linux/fuse.h').read_bytes()).hexdigest(),flush=True)

def packet(op, seq, body=b'', pid=None, ext=0):
    return struct.pack('<IIQQIIIHH',40+len(body),op,seq,0,os.getuid(),os.getgid(),os.getpid() if pid is None else pid,ext,0)+body

def reply(seq, body=b'', error=0):
    return struct.pack('<IiQ',16+len(body),error,seq)+body

def same_reply(got,want):
    assert got == want, f'expected={want[:80].hex()} observed={got[:80].hex()} lengths={len(want)},{len(got)}'

def ioctl_body(fh, cmd, data=None, flags=2, arg=65536, ins=None, outs=None):
    n = 0 if data is None else len(data)
    return struct.pack('<QIIQII',fh,flags,cmd,arg,n if ins is None else ins,n if outs is None else outs)+(data or b'')

class Server:
    def __init__(self, binary):
        self.sock, child = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.sock.settimeout(8)
        blocked=signal.pthread_sigmask(signal.SIG_UNBLOCK,{signal.SIGPIPE})
        try:
            self.p = subprocess.Popen(PREFIX+[str(binary),'--fake'],stdin=child,stdout=child,stderr=subprocess.PIPE,close_fds=True,start_new_session=True,restore_signals=True)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK,blocked)
        child.close(); self.seq = 0; self.frames = self.bytes = 0
    def raw(self, data):
        self.sock.sendall(data)
        got = self.sock.recv(16384)
        if not got:
            rc=self.p.wait(timeout=2)
            raise AssertionError(f'endpoint closed rc={rc} stderr={self.p.stderr.read().decode()}')
        self.frames += 1; self.bytes += len(got)
        return got
    def call(self, op, body=b'', error=0, output=b'', pid=None, ext=0):
        self.seq += 1
        got = self.raw(packet(op,self.seq,body,pid,ext))
        want = reply(self.seq,output,error)
        same_reply(got,want)
        return got
    def init(self):
        self.call(14,bytes(8),error=-71)
        self.call(4096,struct.pack('<4I',8,39,0,1),error=-71)
        self.call(4096,struct.pack('<4I',7,15,0,1),error=-71)
        out = struct.pack('<8I',7,39,0,1,9264,9264,0,0)+bytes(40)+b'DEVNAME=omega-uvm-test\0'
        self.call(4096,struct.pack('<4I',7,39,0,1),output=out)
        self.call(4096,struct.pack('<4I',7,39,0,1),error=-16)
    def opened(self):
        self.seq += 1
        data = self.raw(packet(14,self.seq,bytes(8)))
        same_reply(data[:16],reply(self.seq,bytes(16))[:16])
        fh, flags, padding = struct.unpack('<QII',data[16:])
        assert fh and flags == 33 and padding == 0
        return fh
    def children(self):
        p = Path(f'/proc/{self.p.pid}/task/{self.p.pid}/children')
        return [int(x) for x in p.read_text().split()]
    def descriptors(self):
        kids = self.children()
        assert kids
        for pid in kids:
            links = [os.readlink(p) for p in Path(f'/proc/{pid}/fd').iterdir()]
            # stderr, one private socket, and an eventfd only. No CUSE channel/sibling sockets.
            assert len(links) == 3, (pid,links)
            assert sum(x.startswith('socket:') for x in links) == 1, (pid,links)
            assert sum(x == 'anon_inode:[eventfd]' for x in links) == 1, (pid,links)
    def close(self):
        self.sock.shutdown(socket.SHUT_RDWR); self.sock.close()
        try:
            rc = self.p.wait(timeout=8)
        except subprocess.TimeoutExpired:
            os.killpg(self.p.pid,signal.SIGKILL); self.p.wait(); raise
        err = self.p.stderr.read(); self.p.stderr.close()
        assert rc == 0, (rc,err)
        assert not Path(f'/proc/{self.p.pid}').exists()
    def abort(self):
        self.sock.close()
        try:
            os.killpg(self.p.pid,signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.p.wait()
        self.p.stderr.close()

class Client:
    def __init__(self, conn, index):
        self.conn = conn; self.seq = 1000000+index*10000; self.model = service.Model(); self.frames = 0
        self.seq += 1; data = self.exchange(packet(14,self.seq,bytes(8)))
        same_reply(data[:16],reply(self.seq,bytes(16))[:16])
        self.fh,flags,padding = struct.unpack('<QII',data[16:]); assert flags == 33 and padding == 0
        self.model.objects[23] = (service.BASE+self.fh*service.WIN,service.WIN)
    def exchange(self,data):
        self.conn.send(('frame',data)); out = self.conn.recv(); self.frames += 1
        if not isinstance(out,bytes): raise AssertionError(out)
        return out
    def ioctl(self,cmd,data):
        size=SIZES[cmd]; assert len(data)==size
        self.seq += 1
        got = self.exchange(packet(39,self.seq,ioctl_body(self.fh,cmd)))
        want = reply(self.seq,struct.pack('<4i',0,4,1,1)+struct.pack('<4Q',65536,size,65536,size))
        assert got == want, ('retry',cmd,got.hex(),want.hex())
        self.seq += 1
        # A different task ID must still use the SAME file-description namespace.
        got = self.exchange(packet(39,self.seq,ioctl_body(self.fh,cmd,data),pid=os.getpid()+1))
        self.model.ioctl(cmd,size,data)
        want = reply(self.seq,bytes(16)+self.model.ioout)
        same_reply(got,want)
    def release(self):
        self.seq += 1
        got = self.exchange(packet(18,self.seq,struct.pack('<QIIQ',self.fh,0,0,0),pid=0))
        assert got == reply(self.seq)


def client_process(conn,index,barrier):
    try:
        c=Client(conn,index)
        uuid=bytes(range(1,17))
        reg=bytearray(40); reg[:16]=uuid; struct.pack_into('<III',reg,24,7,11,0)
        vs=bytearray(32); vs[:16]=uuid; struct.pack_into('<III',vs,16,7,11,19)
        def mapping(va):
            b=bytearray(9264); struct.pack_into('<QQQ',b,0,va,service.PAGE,0); b[24:40]=uuid
            struct.pack_into('<QIII',b,9240,1,7,11,23); return b
        c.ioctl(39,bytes(8)) # semantic refusal before initialization, not outer ioctl failure
        c.ioctl(805306369,bytes(16)); c.ioctl(805306369,bytes(16))
        c.ioctl(37,reg); c.ioctl(25,vs)
        for _ in range(12): c.ioctl(23,bytes(16))
        c.ioctl(39,bytes(8))
        va=service.BASE+index*service.PAGE
        c.ioctl(33,mapping(va))
        barrier.wait(timeout=12)
        c.ioctl(34,struct.pack('<3Q',service.BASE+(1-index)*service.PAGE,service.PAGE,0)) # peer VA must not resolve
        c.ioctl(34,struct.pack('<3Q',va,service.PAGE,0))
        barrier.wait(timeout=12)
        c.ioctl(33,mapping(service.BASE)) # identical VA/UUID/RM handle on distinct opens
        barrier.wait(timeout=12)
        if index==0: c.ioctl(34,struct.pack('<3Q',service.BASE,service.PAGE,0))
        barrier.wait(timeout=12)
        if index==1:
            c.ioctl(33,mapping(service.BASE)) # still BUSY: peer free did not remove this mapping
            c.ioctl(34,struct.pack('<3Q',service.BASE,service.PAGE,0))
        c.ioctl(38,uuid+bytes(4)); c.ioctl(39,bytes(8)); c.release()
        conn.send(('done',(c.fh,c.frames)))
    except BaseException:
        conn.send(('error',traceback.format_exc()))
    finally:
        conn.close()


def concurrent_clients(s):
    ctx=mp.get_context('fork'); barrier=ctx.Barrier(2); workers=[]; mux=selectors.DefaultSelector(); done=[]
    for index in range(2):
        parent,child=ctx.Pipe()
        p=ctx.Process(target=client_process,args=(child,index,barrier)); p.start(); child.close()
        workers.append((p,parent)); mux.register(parent.fileno(),selectors.EVENT_READ,parent)
    deadline=time.monotonic()+35
    try:
        while len(done)<2:
            if time.monotonic()>deadline: raise AssertionError('concurrent clients timed out')
            for key,_ in mux.select(1):
                conn=key.data; op,data=conn.recv()
                if op=='frame': conn.send(s.raw(data))
                elif op=='done':
                    done.append(data); mux.unregister(conn.fileno())
                else: raise AssertionError(data)
        for p,conn in workers:
            p.join(5); assert p.exitcode==0, p.exitcode
        assert len({x[0] for x in done})==2
        assert not s.children(), s.children()
        return done
    finally:
        mux.close()
        for p,conn in workers:
            conn.close()
            if p.is_alive(): p.terminate(); p.join(5)


def endpoint_suite(binary, quiet=False):
    s=Server(binary)
    try:
        s.init()
        done=concurrent_clients(s)
        a=s.opened(); apid=s.children()[0]; b=s.opened()
        assert a not in [x[0] for x in done] and b>a
        # This deliberately exceeds the in-flight frame deadline, with no partial request.
        time.sleep(5.1)
        s.descriptors()
        # Kernel may abandon a copyin attempt; no global pending retry state is held.
        for fh in (a,b):
            s.call(39,ioctl_body(fh,39),output=struct.pack('<4i',0,4,1,1)+struct.pack('<4Q',65536,8,65536,8))
        for flags in (0,1,3,4,8,16,32):
            s.call(39,ioctl_body(a,39,flags=flags),error=-22)
        for cmd in (0,999,4294967295): s.call(39,ioctl_body(a,cmd),error=-22)
        for cmd,size in SIZES.items():
            for data in (bytes(1),bytes(size+1)):
                s.call(39,ioctl_body(a,cmd,data),error=-22)
            s.call(39,ioctl_body(a,cmd,bytes(size),outs=size+1),error=-22)
            s.call(39,ioctl_body(a,cmd,bytes(size))+b'x',error=-22)
        for addr in (0,281474976710656,18446744073709551615,281474976710655):
            s.call(39,ioctl_body(a,39,arg=addr),error=-14)
        s.call(39,ioctl_body(a,39)+b'x',error=-22)
        s.call(39,bytes(31),error=-22)
        s.call(14,bytes(8),error=-71,ext=1)
        s.call(25,struct.pack('<QIIQ',a,0,0,0))
        s.call(25,struct.pack('<QIIQ',999,0,0,0),error=-9)
        # Kill one actual private worker: EPIPE/EOF must not kill parent or another client.
        kids=s.children(); assert len(kids)==2
        status=dict(line.split(':',1) for line in Path(f'/proc/{s.p.pid}/status').read_text().splitlines() if ':' in line)
        pipebit=1 << (signal.SIGPIPE-1)
        assert all(not (int(status[k].strip(),16) & pipebit) for k in ('SigIgn','SigBlk','SigCgt')), status
        death=os.pidfd_open(apid)
        try:
            os.kill(apid,signal.SIGKILL)
            with selectors.DefaultSelector() as deathwait:
                deathwait.register(death,selectors.EVENT_READ)
                assert deathwait.select(5), 'worker exit barrier failed'
        finally:
            os.close(death)
        s.call(39,ioctl_body(a,39,bytes(8)),error=-5)
        s.call(39,ioctl_body(a,39),error=-9)
        m=service.Model(); m.ioctl(39,8,bytes(8))
        s.call(39,ioctl_body(b,39,bytes(8)),output=bytes(16)+m.ioout)
        s.call(18,struct.pack('<QIIQ',b,0,0,0),pid=0)
        s.call(18,struct.pack('<QIIQ',b,0,0,0),error=-9,pid=0)
        for fh,_ in done: s.call(39,ioctl_body(fh,39),error=-9)
        # Fill and release the bounded handle table; replacements never reuse handles.
        handles=[s.opened() for _ in range(8)]
        s.call(14,bytes(8),error=-24)
        for fh in handles: s.call(18,struct.pack('<QIIQ',fh,0,0,0),pid=0)
        assert not s.children()
        # Leave two open: connection EOF must close/reap both workers.
        s.opened(); s.opened(); survivors=s.children(); s.close()
        assert all(not Path(f'/proc/{pid}').exists() for pid in survivors), survivors
        if not quiet: print(f'CUSE FAKE PASS {s.frames} frames {s.bytes} reply bytes; 2 concurrent client processes; per-open isolation, lifecycle, worker death, ABI negatives',flush=True)
    except BaseException:
        s.abort(); raise


def notification(binary, quiet=False):
    p=subprocess.run(PREFIX+[str(binary)],capture_output=True,timeout=10)
    assert p.returncode==0 and not p.stdout and not p.stderr, (p.returncode,p.stdout,p.stderr)
    if not quiet: print('NOTIFICATION PASS typed eventfd wake/coalescing, ring dedup, PTE plus invalidate/replay order, overflow refusal, empty poll, stale token, no reopen; no VFIO',flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--mutants',action='store_true')
    parser.add_argument('--emit-dir',type=Path,help='retain passed Omega and kernel-consumer binaries; never opens a device')
    args=parser.parse_args()
    print('COMPILER source='+PIN+' sha256='+SHA+' dependency=omega-mv#1045',flush=True)
    with tempfile.TemporaryDirectory(prefix='uvme-') as td:
        tmp=Path(td); abi(tmp)
        kernel=tmp/'kernel-client'
        subprocess.run(PREFIX+['cc','-D_GNU_SOURCE','-std=c11','-Wall','-Wextra','-Werror',str(ROOT/'tests/uvme_kernel.c'),'-o',str(kernel)],check=True)
        print('KERNEL CONSUMER BUILD PASS; execution NOT_RUN (no authorized CUSE node)',flush=True)
        endpoint=compile_omega(tmp); endpoint_suite(endpoint)
        notify=compile_omega(tmp,'notify'); notification(notify)
        # A corrupted output byte is rejected independently of implementation mutants.
        expected=reply(1,bytes(16)); wrong=bytearray(expected); wrong[-1]=1
        try:
            same_reply(bytes(wrong),expected)
        except AssertionError:
            print('NEGATIVE CONTROL PASS altered response byte rejected by the live comparator',flush=True)
        else:
            raise AssertionError('altered response byte accepted')
        if args.mutants:
            for unit,pairs in MUTANTS.items():
                for index,(old,new) in enumerate(pairs,1):
                    binary=compile_omega(tmp,'endpoint' if unit=='endpoint' else 'notify',(unit,old,new))
                    try:
                        (endpoint_suite if unit=='endpoint' else notification)(binary,quiet=True)
                    except (AssertionError,OSError,EOFError,subprocess.TimeoutExpired) as e:
                        if unit=='endpoint' and index==5:
                            assert 'endpoint closed rc=-13 ' in str(e), ('not a demonstrated SIGPIPE kill',str(e))
                        print(f'MUTANT KILLED {unit}:{index} {str(e).splitlines()[0][:160]}',flush=True)
                    else: raise AssertionError(f'MUTANT SURVIVED {unit}:{index}')
        if args.emit_dir:
            args.emit_dir.mkdir(parents=True,exist_ok=True)
            for path in (endpoint,notify,kernel):
                dest=args.emit_dir/path.name
                dest.write_bytes(path.read_bytes()); dest.chmod(0o755)
            print('ARTIFACTS '+str(args.emit_dir),flush=True)
    print('UVME PASS host fake-kernel and eventfd; real CUSE ioctl hop NOT_RUN; chip NOT_RUN',flush=True)

if __name__=='__main__': main()
