#!/usr/bin/env python3
"""Independent model/vendor oracles and fake CUSE kernel. No device node is opened.
Run ONLY inside the repository's device-hiding bwrap safety boundary.
"""
import argparse, hashlib, os, random, select, signal, socket, struct, subprocess, tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OMC=Path(os.environ.get('RM_OMC',str(ROOT.parents[1]/'omega-mv/seed/out/omc')))
SHA=dict(line.split('=',1) for line in (ROOT/'rm/omc.pin').read_text().splitlines() if line and not line.startswith('#'))['OMC_SHA256']
OGKM=Path(os.environ.get('OGKM',str(Path.home()/'workspace/_ext/open-gpu-kernel-modules-580.173.02')))
UNITS=['chan/params.om','gsp/rpc.om','rm/ioctl.om','rm/handles.om','rm/memory.om','rm/model.om','rm/uvmclient.om','rm/dispatch.om','rm/import.om','rm/endpoint.om']
SIZES={43:32,42:32,41:16,78:56,79:32,87:64,88:48,74:184,200:4608,201:4,206:16,207:16,210:72}
CLASSES={65:0,128:56,8320:4,37105:56,41068:20,36967:12,51567:368,52928:0}
PARENTS={128:65,8320:128,37105:128,41068:128,36967:41068,51567:41068,52928:51567}
STATUS={0:0,1:31,2:51,3:54,4:52,5:81,6:86}
TOKEN=0xc36f0108;SCHED=0xa06c0101

def build(tmp, mutation=None, trace=False):
    if hashlib.sha256(OMC.read_bytes()).hexdigest()!=SHA: raise RuntimeError('RM compiler pin mismatch')
    parts=['om2']
    for unit in UNITS:
        text=(ROOT/unit).read_text()
        if trace and unit=='rm/endpoint.om':text=text.split('fn main to int\n',1)[0]
        if mutation and unit==mutation[0]:
            old,new=mutation[1:]
            if text.count(old)!=1: raise RuntimeError(f'mutation site {unit}: {text.count(old)}')
            text=text.replace(old,new)
        parts.append(text)
    if trace: parts.append((ROOT/'tests/rme_trace.om').read_text())
    src='\n'.join(parts);(tmp/'rme.om').write_text(src)
    p=subprocess.run([str(OMC)],input=src.encode(),capture_output=True)
    if p.returncode:
        import re
        msg=p.stderr.decode();m=re.search(r'line (\d+)',msg)
        if m:
            n=int(m[1]);msg+='\n'+'\n'.join(f'{j+1}: {s}' for j,s in enumerate(src.splitlines()) if n-6<=j<=n+3)
        raise RuntimeError(msg)
    binary=tmp/'rme';binary.write_bytes(p.stdout);binary.chmod(0o700)
    return binary

def cc(tmp,name):
    inc=['src/common/sdk/nvidia/inc','kernel-open/common/inc','src/nvidia/arch/nvalloc/unix/include','src/common/inc']
    out=tmp/name
    subprocess.run(['cc','-std=c11','-O1','-Wall','-Wextra','-Werror',*[f'-I{OGKM/p}' for p in inc],str(ROOT/'tests'/f'{name}.c'),'-o',str(out)],check=True)
    return out

def layout(tmp):
    text=subprocess.check_output([str(cc(tmp,'rme_offsets'))],text=True)
    expected={'alloc':32,'alloc.ptr':16,'alloc.size':24,'alloc.status':28,'control':32,'control.ptr':16,'control.size':24,'control.status':28,'free':16,'free.status':12,'map':56,'map.fd':48,'map.status':40,'unmap':32,'unmap.status':24,'mapdma':64,'mapdma.status':56,'unmapdma':48,'unmapdma.status':40,'heap':184,'heap.status':20,'card':72,'register':4,'event':16,'event.status':12,'version':72,'xfer':16}
    expected.update({'gr':32,'gr.ptr':8,'classes':16,'gid':268,'idv2':32})
    got={line.split()[0]:int(line.split()[1]) for line in text.splitlines() if len(line.split())==2}
    assert got==expected,(got,expected)
    assert 'escapes 43 42 41 78 79 87 88 74 200 201 206 210\n' in text
    assert 'status 31 51 54 52 81 86\n' in text
    print('RM vendor 580.173.02 layout oracle PASS')

class Server:
    def __init__(self,binary):
        self.sock,child=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET);self.sock.settimeout(8)
        self.proc=subprocess.Popen([str(binary),'--fake','--host-model',str(ROOT/'rm/host-model.fixture')],stdin=child,stdout=child,stderr=subprocess.PIPE,start_new_session=True);child.close();self.seq=0
        self.frame(4096,struct.pack('<IIII',7,31,0,1))
    def frame(self,op,body=b'',error=0):
        self.seq+=1;self.sock.send(struct.pack('<IIQQIIII',40+len(body),op,self.seq,0,os.getuid(),os.getgid(),os.getpid(),0)+body)
        data=self.sock.recv(16384);assert len(data)>=16
        n,err,seq=struct.unpack_from('<IiQ',data);assert (n,err,seq)==(len(data),error,self.seq),(op,n,err,error)
        return data[16:]
    def open(self): return struct.unpack_from('<Q',self.frame(14,bytes(8)))[0]
    def release(self,fh,error=0):return self.frame(18,struct.pack('<QIIQ',fh,0,0,0),error)
    def raw(self,fh,cmd,ins=b'',outs=None,arg=0x100000,flags=2,error=0):
        if outs is None:outs=len(ins)
        return self.frame(39,struct.pack('<QIIQII',fh,flags,cmd,arg,len(ins),outs)+ins,error)
    def ioctl(self,fh,nr,header,params=b''):
        cmd=0xc0004600|(len(header)<<16)|nr
        retry=self.raw(fh,cmd)
        assert struct.unpack_from('<IIII',retry)==(0,4,1,1)
        assert struct.unpack_from('<QQQQ',retry,16)==(0x100000,len(header),0x100000,len(header))
        out=self.raw(fh,cmd,header)
        if params:
            assert struct.unpack_from('<IIII',out)==(0,4,2,2)
            ptr=struct.unpack_from('<Q',header,16)[0]
            assert struct.unpack_from('<QQQQQQQQ',out,16)==(0x100000,len(header),ptr,len(params),0x100000,len(header),ptr,len(params))
            out=self.raw(fh,cmd,header+params)
        assert out[:16]==bytes(16)
        assert len(out)==16+len(header)+len(params)
        return out[16:]
    def alloc(self,fh,cli,par,obj,cls,params=None):
        if params is None:params=bytes(CLASSES.get(cls,0))
        h=struct.pack('<IIIIQII',cli,par,obj,cls,0x200000 if params else 0,len(params),0xdeadbeef)
        out=self.ioctl(fh,43,h,params)
        return struct.unpack_from('<I',out,28)[0],struct.unpack_from('<I',out,8)[0]
    def free(self,fh,cli,par,obj):
        out=self.ioctl(fh,41,struct.pack('<IIII',cli,par,obj,0xdeadbeef));return struct.unpack_from('<I',out,12)[0]
    def ctrl(self,fh,cli,obj,cmd,params):
        out=self.ioctl(fh,42,struct.pack('<IIIIQII',cli,obj,cmd,0,0x200000 if params else 0,len(params),0xdeadbeef),params)
        return struct.unpack_from('<I',out,28)[0],out[32:]
    def close(self):
        self.sock.close()
        try:self.proc.wait(timeout=8)
        except subprocess.TimeoutExpired:os.killpg(self.proc.pid,signal.SIGKILL);self.proc.wait();raise
        assert self.proc.returncode==0,self.proc.stderr.read()
    def abort(self):
        self.sock.close()
        if self.proc.poll() is None:os.killpg(self.proc.pid,signal.SIGKILL)
        self.proc.wait()

class Model:
    """Independent tree-of-objects specification; no slots, byte codecs or RM routing reuse."""
    def __init__(self):self.nodes={};self.seen=set();self.roots=0
    def alloc(self,cli,par,obj,cls):
        if cls not in CLASSES:return 86,obj
        if cls==65:
            if (cli,par,obj)!=(0,0,0):return 31,obj
            self.roots+=1;cli=obj=self.roots;par=obj
        else:
            parent=self.nodes.get((cli,par))
            if parent is None or parent[1]!=PARENTS[cls]:return 54,obj
            if obj==0:return 31,obj
            if (cli,obj) in self.seen:return 52,obj
        if len(self.seen)==64:return 81,obj
        self.nodes[cli,obj]=(par,cls);self.seen.add((cli,obj));return 0,obj
    def free(self,cli,par,obj):
        node=self.nodes.get((cli,obj))
        if node is None:return 51
        if node[0]!=par:return 54
        dead={obj}
        while True:
            more={o for (c,o),(p,_) in self.nodes.items() if c==cli and p in dead}
            if more<=dead:break
            dead|=more
        self.nodes={key:value for key,value in self.nodes.items() if key[0]!=cli or key[1] not in dead}
        return 0

def exercise(binary,red=False):
    s=Server(binary)
    try:
        a=s.open();b=s.open();m=Model()
        def alloc(cli,par,obj,cls):
            expected=m.alloc(cli,par,obj,cls);observed=s.alloc(a,cli,par,obj,cls)
            if red:expected=(31,0)
            assert observed==expected,('alloc',cli,par,obj,cls,observed,expected)
            return observed[1]
        def free(cli,par,obj):
            expected=m.free(cli,par,obj);observed=s.free(a,cli,par,obj)
            assert observed==expected,('free',cli,par,obj,observed,expected)
        root=alloc(0,0,0,65);dev=alloc(root,root,100,128)
        alloc(root,dev,101,8320);alloc(root,dev,102,41068)
        alloc(root,101,103,128) # Wrong class parent.
        assert s.alloc(b,root,dev,100,8320)[0]==54 # per-open isolation.
        root2=alloc(0,0,0,65);alloc(root2,root2,200,128)
        alloc(root2,dev,201,8320) # cross-client parent.
        assert s.ctrl(a,root,102,SCHED,b'\1\0\0')[0]==0
        assert s.ctrl(a,root,101,SCHED,b'\1\0\0')[0]==54
        assert s.ctrl(a,root2,102,SCHED,b'\1\0\0')[0]==51
        free(root,root,dev);free(root,dev,101);free(root,dev,dev);alloc(root,root,100,128)
        # Explicit events remain refused; host memory rejects unknown ownership.
        for nr in (206,207):
            out=s.ioctl(a,nr,bytes(16))
            assert struct.unpack_from('<I',out,12)[0]==86
        s.raw(a,0xc00446c9,bytes(4),error=-9)
        s.raw(a,0xc01046ff,bytes(16),error=-22)
        s.raw(a,0xc01f462b,bytes(31),error=-22)
        s.raw(a,0xc021462b,bytes(33),error=-22)
        s.raw(a,0x8020462b,bytes(32),error=-22)
        s.raw(a,0xc020472b,bytes(32),error=-22)
        s.raw(a,0xc020462b,bytes(32),arg=0,error=-14)
        s.raw(a,0xc020462b,bytes(32),flags=0,error=-22)
        h=struct.pack('<IIIIQII',root,root,999,128,0x200000,4097,0)
        s.raw(a,0xc020462b,h,error=-22)
        h=struct.pack('<IIIIQII',root,root,999,128,0xffffffffffffffff,56,0)
        s.raw(a,0xc020462b,h,error=-14)
        rng=random.Random(2718)
        # Hundreds of interleaved valid/invalid tree mutations, including exhausted tombstones.
        for _ in range(320):
            cli=rng.choice([root,root2,999]);par=rng.choice([root,root2,200,201,999]);obj=rng.randrange(200,240)
            if rng.randrange(3):alloc(cli,par,obj,rng.choice([128,8320,41068]))
            else:free(cli,par,obj)
        for obj in range(300,370):alloc(root2,200,obj,8320)
        free(root2,root2,root2);free(root2,root2,root2)
        opened=[s.open() for _ in range(6)];s.frame(14,bytes(8),error=-24)
        s.release(a);s.release(a,error=-9);s.raw(a,0xc0104629,bytes(16),error=-9)
        fresh=s.open();assert fresh not in [a,b,*opened]
        assert s.alloc(fresh,root,root,100,128)[0]==54
        s.close()
    except BaseException:s.abort();raise

MUTANTS=[
 ('stale-handle','rm/handles.om','if rmseen t cli obj','if false'),
 ('wrong-parent','rm/handles.om','if not rmparent cls get t add mul p 5 4','if false'),
 ('size-off-by-one','rm/ioctl.om','if ne cmd or or ulong 3221225472 shl n 16 or ulong 17920 nr','if false'),
 ('cascade-skip','rm/handles.om','if rmchild t cli get t add k 3','if false'),
 ('status-map','rm/ioctl.om','if eq code 2\nret 51','if eq code 2\nret 31'),
 ('cross-client','rm/handles.om','if eq get t add k 2 cli\nret j','if true\nret j'),
 ('unknown-escape','rm/ioctl.om','if eq n 0\nret 0','if eq n 0\nret 16'),
 ('double-free','rm/handles.om','if eq s 64\nret 2','if eq s 64\nret 0'),
 ('oversized-payload','rm/endpoint.om','if gt p 4096','if gt p 8192'),
 ('control-object-class','rm/dispatch.om','if ne cls 41068','if false'),
]
def workers(binary):
    s=Server(binary)
    try:
        a=s.open()
        children=Path(f'/proc/{s.proc.pid}/task/{s.proc.pid}/children')
        first=set(map(int,children.read_text().split()));assert len(first)==1
        b=s.open()
        second=set(map(int,children.read_text().split()))-first;assert len(second)==1
        assert s.alloc(a,0,0,0,65)==(0,1)
        assert s.alloc(b,0,0,0,65)==(0,1)
        # A worker owns stderr and its private channel only: no fake kernel socket or sibling endpoint.
        for pid in first|second:
            fds=list(Path(f'/proc/{pid}/fd').iterdir())
            assert len(fds)==2,[(str(fd),os.readlink(fd)) for fd in fds]
        dead=second.pop();pidfd=os.pidfd_open(dead)
        try:
            os.kill(dead,signal.SIGKILL)
            assert select.select([pidfd],[],[],8)[0],'worker death was not observed'
        finally:os.close(pidfd)
        s.raw(b,0xc0104629,bytes(16),error=-5)
        s.raw(b,0xc0104629,bytes(16),error=-9)
        assert s.alloc(a,1,1,100,128)==(0,100)
        s.close()
    except BaseException:s.abort();raise
    print('RM worker fd isolation / dead-worker SIGPIPE / surviving peer PASS')

def routing(tmp):
    folder=tmp/'route';folder.mkdir()
    trace=build(folder,trace=True)
    data=subprocess.check_output([str(trace)],timeout=8)
    expected=struct.pack('<IIII',0,1,103,1)
    expected+=struct.pack('<IIIIIIII',1,0,1,65,0,120,0,0)
    expected+=struct.pack('<II',1,0)+b'aien-ogd'+bytes(104)
    expected+=struct.pack('<III',81,1,64)
    assert data==expected,(data.hex(),expected.hex())
    print('RM GSP frame publication / refusal rollback PASS (host model, not firmware completion)')
def main():
    p=argparse.ArgumentParser();p.add_argument('--mutants',action='store_true');p.add_argument('--build',action='store_true');args=p.parse_args()
    assert os.environ.get('AIEN_TEST_CPUS')=='10-14','required CPU safety boundary'
    assert not Path('/dev/nvidiactl').exists() and not Path('/dev/cuse').exists(),'device-hiding bwrap required'
    with tempfile.TemporaryDirectory(prefix='ogd-rme-') as d:
        tmp=Path(d);binary=build(tmp)
        print(f'RM compiler SHA256 {SHA}')
        print(f'RM endpoint source SHA256 {hashlib.sha256((tmp/"rme.om").read_bytes()).hexdigest()}')
        print(f'RM endpoint ELF SHA256 {hashlib.sha256(binary.read_bytes()).hexdigest()}')
        if args.build:print('RM endpoint compile PASS');return
        layout(tmp);exercise(binary);print('RM handle differential / fake CUSE kernel PASS')
        try:exercise(binary,red=True)
        except AssertionError:print('RM independent model red control PASS (deliberate mismatch rejected)')
        else:raise AssertionError('red control accepted mismatch')
        consumer=cc(tmp,'rme_consumer');subprocess.run([str(consumer),str(binary),str(ROOT/'rm/host-model.fixture')],check=True,timeout=30)
        routing(tmp)
        workers(binary)
        if args.mutants:
            for name,unit,old,new in MUTANTS:
                with tempfile.TemporaryDirectory(dir=tmp) as md:
                    mutant=build(Path(md),(unit,old,new))
                    try:exercise(mutant)
                    except (AssertionError,ConnectionError,socket.timeout):print(f'RM mutant {name} KILLED')
                    else:raise AssertionError(f'survived behavior mutant {name}')
        print('RM endpoint HOST_EXERCISED PASS; CHIP/LIVE_RM/VFIO NOT_RUN')
if __name__=='__main__':main()
