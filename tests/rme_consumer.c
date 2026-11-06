/* SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
 * TEST ONLY fake kernel and vendor-ABI consumer. No real ioctl/device open. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <sys/ioctl.h>
#include <linux/fuse.h>
#include "nvos.h"
#include "nv-ioctl.h"
#include "nv-ioctl-numbers.h"
#include "nv_escape.h"
#include "class/cl0000.h"
#include "class/cl0080.h"
#include "class/cl2080.h"
#include "class/cl90f1.h"
#include "class/cla06c.h"
#include "class/cl9067.h"
#include "class/clc96f.h"
#include "class/clcec0.h"
#include "alloc/alloc_channel.h"
#include "ctrl/ctrla06c.h"
#include "ctrl/ctrlc36f.h"
static int fd; static uint64_t seq,fh;
static unsigned char reply[16384];
static size_t frame(unsigned op,const void *body,size_t size) {
 unsigned char buf[16384]={0};struct fuse_in_header h={.len=sizeof h+size,.opcode=op,.unique=++seq};
 memcpy(buf,&h,sizeof h);memcpy(buf+sizeof h,body,size);
 assert(send(fd,buf,h.len,0)==h.len);ssize_t n=recv(fd,reply,sizeof reply,0);assert(n>=16);
 struct fuse_out_header out;memcpy(&out,reply,sizeof out);assert(out.unique==seq&&out.len==(unsigned)n&&out.error==0);return n;
}
/* Kernel retry-iovec protocol copies only addresses explicitly supplied by this consumer.
 * The endpoint never dereferences process VAs. */
static void fake_ioctl(unsigned nr, void *arg, size_t hsize, void *params, size_t psz) {
 unsigned char buf[8192]={0};struct fuse_ioctl_in in={.fh=fh,.flags=FUSE_IOCTL_UNRESTRICTED,.cmd=_IOC(_IOC_READ|_IOC_WRITE,'F',nr,hsize),.arg=(uintptr_t)arg};
 memcpy(buf,&in,sizeof in);size_t n=frame(FUSE_IOCTL,buf,sizeof in);assert(n==64);
 struct fuse_ioctl_out out;memcpy(&out,reply+16,sizeof out);assert(out.flags==FUSE_IOCTL_RETRY&&out.in_iovs==1&&out.out_iovs==1);
 struct fuse_ioctl_iovec v;memcpy(&v,reply+32,sizeof v);assert(v.base==(uintptr_t)arg&&v.len==hsize);
 in.in_size=in.out_size=hsize;memcpy(buf,&in,sizeof in);memcpy(buf+sizeof in,arg,hsize);
 n=frame(FUSE_IOCTL,buf,sizeof in+hsize);memcpy(&out,reply+16,sizeof out);
 if(psz) {
  assert(n==96&&out.flags==FUSE_IOCTL_RETRY&&out.in_iovs==2&&out.out_iovs==2);
  memcpy(&v,reply+48,sizeof v);assert(v.base==(uintptr_t)params&&v.len==psz);
  in.in_size=in.out_size=hsize+psz;memcpy(buf,&in,sizeof in);memcpy(buf+sizeof in+hsize,params,psz);
  n=frame(FUSE_IOCTL,buf,sizeof in+hsize+psz);memcpy(&out,reply+16,sizeof out);
 }
 assert(out.flags==0&&out.result==0&&n==32+hsize+psz);
 memcpy(arg,reply+32,hsize);if(psz)memcpy(params,reply+32+hsize,psz);
}
static uint32_t root;
static uint32_t allocobj(uint32_t parent,uint32_t obj,uint32_t cls,void *p,size_t n) {
 NVOS21_PARAMETERS a={.hRoot=root,.hObjectParent=parent,.hObjectNew=obj,.hClass=cls,.pAllocParms=p,.paramsSize=n};
 fake_ioctl(NV_ESC_RM_ALLOC,&a,sizeof a,p,n);assert(a.status==0);return a.hObjectNew;
}
static void freeobj(uint32_t parent,uint32_t obj) {
 NVOS00_PARAMETERS a={.hRoot=root,.hObjectParent=parent,.hObjectOld=obj};fake_ioctl(NV_ESC_RM_FREE,&a,sizeof a,0,0);assert(!a.status);
}
static void control(uint32_t obj,uint32_t cmd,void *p,size_t n) {
 NVOS54_PARAMETERS a={.hClient=root,.hObject=obj,.cmd=cmd,.params=p,.paramsSize=n};fake_ioctl(NV_ESC_RM_CONTROL,&a,sizeof a,p,n);assert(!a.status);
}
int main(int argc,char **argv) {
 assert(argc==3);int s[2];assert(!socketpair(AF_UNIX,SOCK_SEQPACKET,0,s));pid_t pid=fork();assert(pid>=0);
 if(!pid){close(s[0]);assert(dup2(s[1],0)==0&&dup2(s[1],1)==1);close(s[1]);execl(argv[1],argv[1],"--fake","--host-model",argv[2],NULL);_exit(127);}
 close(s[1]);fd=s[0];struct cuse_init_in init={.major=7,.minor=31,.flags=CUSE_UNRESTRICTED_IOCTL};frame(CUSE_INIT,&init,sizeof init);
 struct fuse_open_in open={0};frame(FUSE_OPEN,&open,sizeof open);struct fuse_open_out opened;memcpy(&opened,reply+16,sizeof opened);fh=opened.fh;
 root=allocobj(0,0,NV01_ROOT_CLIENT,0,0);
 NV0080_ALLOC_PARAMETERS dp={.hClientShare=root,.vaMode=NV_DEVICE_ALLOCATION_VAMODE_OPTIONAL_MULTIPLE_VASPACES};
 uint32_t dev=allocobj(root,0xcf000001,NV01_DEVICE_0,&dp,sizeof dp);
 NV2080_ALLOC_PARAMETERS sp={0};uint32_t sub=allocobj(dev,0xcf000002,NV20_SUBDEVICE_0,&sp,sizeof sp);
 NV_VASPACE_ALLOCATION_PARAMETERS vp={.vaBase=0x1000,.vaSize=0x1fffffb000000ull,.flags=NV_VASPACE_ALLOCATION_FLAGS_ENABLE_PAGE_FAULTING|NV_VASPACE_ALLOCATION_FLAGS_IS_EXTERNALLY_OWNED};
 uint32_t vas=allocobj(dev,0xcf000003,FERMI_VASPACE_A,&vp,sizeof vp);
 NV_CHANNEL_GROUP_ALLOCATION_PARAMETERS gp={.engineType=1};uint32_t tsg=allocobj(dev,0xcf000004,KEPLER_CHANNEL_GROUP_A,&gp,sizeof gp);
 NV_CTXSHARE_ALLOCATION_PARAMETERS cp={.hVASpace=vas,.flags=1};uint32_t ctx=allocobj(tsg,0xcf000005,FERMI_CONTEXT_SHARE_A,&cp,sizeof cp);
 NV_CHANNEL_ALLOC_PARAMS ch={.gpFifoOffset=0x100000,.gpFifoEntries=1024,.hContextShare=ctx};
 uint32_t chan=allocobj(tsg,0xcf000006,BLACKWELL_CHANNEL_GPFIFO_A,&ch,sizeof ch);
 uint32_t comp=allocobj(chan,0xcf000007,BLACKWELL_COMPUTE_B,0,0);
 NVC36F_CTRL_CMD_GPFIFO_GET_WORK_SUBMIT_TOKEN_PARAMS tok={.workSubmitToken=0xffffffff};control(chan,NVC36F_CTRL_CMD_GPFIFO_GET_WORK_SUBMIT_TOKEN,&tok,sizeof tok);assert(tok.workSubmitToken==chan);
 NVA06C_CTRL_GPFIFO_SCHEDULE_PARAMS sc={.bEnable=1};control(tsg,NVA06C_CTRL_CMD_GPFIFO_SCHEDULE,&sc,sizeof sc);
 freeobj(chan,comp);freeobj(tsg,chan);freeobj(tsg,ctx);freeobj(dev,tsg);freeobj(dev,vas);freeobj(dev,sub);freeobj(root,dev);freeobj(root,root);
 struct fuse_release_in rel={.fh=fh};frame(FUSE_RELEASE,&rel,sizeof rel);close(fd);int status;assert(waitpid(pid,&status,0)==pid&&WIFEXITED(status)&&WEXITSTATUS(status)==0);
 puts("CUDApp RM alloc/control/free fake consumer PASS");return 0;
}
