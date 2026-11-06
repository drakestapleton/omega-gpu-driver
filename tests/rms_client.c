/* TEST ONLY fake CUSE kernel. The included CUDApp client is not patched.
 * Test transport replaces OS operations only; checked Omega client policy stays enabled.
 * Anonymous CPU backing belongs to this fake kernel, never to a GPU/device mapping. */
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdatomic.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <linux/fuse.h>
static int kernel_fd;
static uint64_t unique, tokens[32];
static unsigned char response[16384];
static int frame(unsigned op,const void *body,size_t size) {
    unsigned char wire[16384]={0};
    struct fuse_in_header h={.len=40+size,.opcode=op,.unique=++unique};
    assert(h.len<=sizeof wire);memcpy(wire,&h,sizeof h);memcpy(wire+40,body,size);
    assert(send(kernel_fd,wire,h.len,MSG_NOSIGNAL)==h.len);
    ssize_t n=recv(kernel_fd,response,sizeof response,0);
    assert(n>=16);struct fuse_out_header out;memcpy(&out,response,16);
    assert(out.len==(unsigned)n && out.unique==unique);
    if(out.error){errno=-out.error;return -1;}
    return (int)n;
}
static uint32_t token(int fd) {assert(fd>=100&&fd<132&&tokens[fd-100]);return tokens[fd-100];}
static int host_open(const char *path,int flags,...) {
    (void)flags;assert(!strncmp(path,"/dev/nvidia",11));
    struct fuse_open_in in={0};assert(frame(FUSE_OPEN,&in,sizeof in)>0);
    struct fuse_open_out out;memcpy(&out,response+16,sizeof out);
    for(int i=0;i<32;i++)if(!tokens[i]){tokens[i]=out.fh;return 100+i;}
    abort();
}
static int host_close(int fd) {
    struct fuse_release_in in={.fh=token(fd)};int r=frame(FUSE_RELEASE,&in,sizeof in);
    tokens[fd-100]=0;return r<0?-1:0;
}
/* Faithful unrestricted FUSE ioctl retries: each output iov is copied back to
 * precisely the address supplied by the client. No endpoint pointer dereference. */
static int kernel_ioctl(int fd,unsigned long cmd,void *arg) {
    unsigned char wire[16384]={0};
    struct fuse_ioctl_in in={.fh=token(fd),.flags=FUSE_IOCTL_UNRESTRICTED,.cmd=cmd,.arg=(uintptr_t)arg};
    struct fuse_ioctl_iovec outvec[3];unsigned outcount=0;
    for(unsigned step=0;step<5;step++) {
        memcpy(wire,&in,sizeof in);
        int n=frame(FUSE_IOCTL,wire,sizeof in+in.in_size);if(n<0)return -1;
        struct fuse_ioctl_out out;memcpy(&out,response+16,sizeof out);
        if(!(out.flags&FUSE_IOCTL_RETRY)){
            assert(n==32+(int)in.out_size);size_t at=32;
            for(unsigned i=0;i<outcount;i++){memcpy((void*)(uintptr_t)outvec[i].base,response+at,outvec[i].len);at+=outvec[i].len;}
            return out.result;
        }
        assert(out.in_iovs<=3&&out.out_iovs<=3&&out.in_iovs==out.out_iovs);
        struct fuse_ioctl_iovec input[3];memcpy(input,response+32,out.in_iovs*sizeof *input);
        memcpy(outvec,response+32+out.in_iovs*sizeof *input,out.out_iovs*sizeof *outvec);outcount=out.out_iovs;
        in.in_size=in.out_size=0;
        for(unsigned i=0;i<out.in_iovs;i++){
            assert(input[i].len<=sizeof wire-sizeof in-in.in_size);
            memcpy(wire+sizeof in+in.in_size,(void*)(uintptr_t)input[i].base,input[i].len);
            in.in_size+=input[i].len;in.out_size+=outvec[i].len;
        }
    }
    abort();
}
static int host_ioctl(int fd,unsigned long cmd,...) {
    va_list ap;va_start(ap,cmd);void *arg=va_arg(ap,void*);va_end(ap);
    uint32_t *translated=NULL,saved=0;
    if((cmd&0xffff)==0x46c9)translated=arg;
    else if((cmd&0xffff)==0x464e)translated=(uint32_t*)((char*)arg+48);
    else if(cmd==25)translated=(uint32_t*)((char*)arg+16);
    else if(cmd==33)translated=(uint32_t*)((char*)arg+9248);
    if(translated){saved=*translated;*translated=token((int)saved);}
    int r=kernel_ioctl(fd,cmd,arg);
    if(translated)*translated=saved;
    return r;
}
static void *host_mmap(void *addr,size_t n,int prot,int flags,int fd,off_t off) {
    if(fd>=100){(void)token(fd);assert(off==0);return mmap(addr,n,prot,(flags&~MAP_SHARED)|MAP_PRIVATE|MAP_ANONYMOUS,-1,0);}
    return mmap(addr,n,prot,flags,fd,off);
}
#define CUDAPP_NVRM_TEST_TRANSPORT 1
#define open host_open
#define close host_close
#define ioctl host_ioctl
#define mmap host_mmap
#include "nvrm.c"
#undef open
#undef close
#undef ioctl
#undef mmap
int main(int argc,char **argv) {
    assert(argc==3);int pair[2];assert(!socketpair(AF_UNIX,SOCK_SEQPACKET,0,pair));
    pid_t child=fork();assert(child>=0);
    if(!child){close(pair[0]);assert(dup2(pair[1],0)==0&&dup2(pair[1],1)==1);close(pair[1]);execl(argv[1],argv[1],"--fake","--host-model",argv[2],NULL);_exit(127);}
    close(pair[1]);kernel_fd=pair[0];
    struct cuse_init_in init={.major=7,.minor=31,.flags=CUSE_UNRESTRICTED_IOCTL};assert(frame(CUSE_INIT,&init,sizeof init)>0);
    Nvrm rm;int rc=nvrm_open(&rm);if(rc){fprintf(stderr,"nvrm_open: %s\n",rm.err);return 2;}
    assert(rm.target_sm==121);assert(!memcmp(rm.gpu_uuid,"HOST_MODEL_UUID1",16));
    NvrmMem m;rc=nvrm_alloc(&rm,8192,&m);if(rc){fprintf(stderr,"nvrm_alloc: %s\n",rm.err);return 3;}
    const char sample[]="HOST_MODEL CPU bytes only";char copy[sizeof sample];
    assert(!nvrm_copy_to(&rm,&m,0,sample,sizeof sample));assert(!nvrm_copy_from(&rm,&m,0,copy,sizeof copy));assert(!memcmp(sample,copy,sizeof copy));
    assert(!nvrm_free(&rm,&m));assert(!nvrm_close(&rm));close(kernel_fd);
    int status;assert(waitpid(child,&status,0)==child&&WIFEXITED(status)&&WEXITSTATUS(status)==0);
    puts("UNMODIFIED CUDApp nvrm open/alloc/control/map/free HOST_MODEL PASS; GPU_BACKING/DOORBELLS NOT_RUN");return 0;
}
