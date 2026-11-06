/* SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
 * A read-only host offsetof oracle, not an endpoint implementation. */
#include <linux/fuse.h>
#include <stddef.h>
#include <stdio.h>
#define SIZE(t) printf(#t " %zu\n", sizeof(struct t))
#define OFF(t,f) printf(#t "." #f " %zu\n", offsetof(struct t,f))
int main(void) {
    SIZE(fuse_in_header); OFF(fuse_in_header,unique); OFF(fuse_in_header,pid); OFF(fuse_in_header,total_extlen);
    SIZE(fuse_out_header); OFF(fuse_out_header,error); OFF(fuse_out_header,unique);
    SIZE(cuse_init_in); SIZE(cuse_init_out); OFF(cuse_init_out,flags); OFF(cuse_init_out,max_read); OFF(cuse_init_out,spare);
    SIZE(fuse_open_in); SIZE(fuse_open_out); OFF(fuse_open_out,open_flags);
    SIZE(fuse_release_in); SIZE(fuse_flush_in);
    SIZE(fuse_ioctl_in); OFF(fuse_ioctl_in,flags); OFF(fuse_ioctl_in,cmd); OFF(fuse_ioctl_in,arg); OFF(fuse_ioctl_in,in_size); OFF(fuse_ioctl_in,out_size);
    SIZE(fuse_ioctl_out); OFF(fuse_ioctl_out,flags); OFF(fuse_ioctl_out,in_iovs); OFF(fuse_ioctl_out,out_iovs);
    SIZE(fuse_ioctl_iovec); OFF(fuse_ioctl_iovec,len);
    printf("flags %u %u %u %u\n", CUSE_UNRESTRICTED_IOCTL, FUSE_IOCTL_UNRESTRICTED, FUSE_IOCTL_RETRY, FOPEN_DIRECT_IO | FOPEN_NOFLUSH);
    return 0;
}
