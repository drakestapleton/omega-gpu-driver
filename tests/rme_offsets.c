/* SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
 * Independent TEST ONLY vendor ABI oracle. Not linked into the endpoint. */
#include <stdio.h>
#include <stddef.h>
#include <sys/ioctl.h>
#include "nvos.h"
#include "nv-ioctl.h"
#include "nv-ioctl-numbers.h"
#include "nv_escape.h"
#include "nv-unix-nvos-params-wrappers.h"
#include "nvstatus.h"
#include "ctrl/ctrl0000/ctrl0000gpu.h"
#include "ctrl/ctrl0080/ctrl0080gpu.h"
#include "ctrl/ctrl2080/ctrl2080gpu.h"
#include "ctrl/ctrl2080/ctrl2080gr.h"
#define S(t,n) printf(n " %zu\n", sizeof(t))
#define O(t,f,n) printf(n " %zu\n", offsetof(t,f))
int main(void) {
S(NVOS21_PARAMETERS,"alloc"); O(NVOS21_PARAMETERS,pAllocParms,"alloc.ptr");O(NVOS21_PARAMETERS,paramsSize,"alloc.size");O(NVOS21_PARAMETERS,status,"alloc.status");
S(NVOS54_PARAMETERS,"control");O(NVOS54_PARAMETERS,params,"control.ptr");O(NVOS54_PARAMETERS,paramsSize,"control.size");O(NVOS54_PARAMETERS,status,"control.status");
S(NVOS00_PARAMETERS,"free");O(NVOS00_PARAMETERS,status,"free.status");
S(nv_ioctl_nvos33_parameters_with_fd,"map");O(nv_ioctl_nvos33_parameters_with_fd,fd,"map.fd");O(NVOS33_PARAMETERS,status,"map.status");
S(NVOS34_PARAMETERS,"unmap");O(NVOS34_PARAMETERS,status,"unmap.status");
S(NVOS46_PARAMETERS,"mapdma");O(NVOS46_PARAMETERS,status,"mapdma.status");
S(NVOS47_PARAMETERS,"unmapdma");O(NVOS47_PARAMETERS,status,"unmapdma.status");
S(NVOS32_PARAMETERS,"heap");O(NVOS32_PARAMETERS,status,"heap.status");
S(nv_ioctl_card_info_t,"card");S(nv_ioctl_register_fd_t,"register");
S(nv_ioctl_alloc_os_event_t,"event");O(nv_ioctl_alloc_os_event_t,Status,"event.status");
S(nv_ioctl_rm_api_version_t,"version");S(nv_ioctl_xfer_t,"xfer");
S(NV2080_CTRL_GR_GET_INFO_PARAMS,"gr");O(NV2080_CTRL_GR_GET_INFO_PARAMS,grInfoList,"gr.ptr");
S(NV0080_CTRL_GPU_GET_CLASSLIST_PARAMS,"classes");S(NV2080_CTRL_GPU_GET_GID_INFO_PARAMS,"gid");S(NV0000_CTRL_GPU_GET_ID_INFO_V2_PARAMS,"idv2");
printf("escapes %u %u %u %u %u %u %u %u %u %u %u %u\n", NV_ESC_RM_ALLOC,NV_ESC_RM_CONTROL,NV_ESC_RM_FREE,NV_ESC_RM_MAP_MEMORY,NV_ESC_RM_UNMAP_MEMORY,NV_ESC_RM_MAP_MEMORY_DMA,NV_ESC_RM_UNMAP_MEMORY_DMA,NV_ESC_RM_VID_HEAP_CONTROL,NV_ESC_CARD_INFO,NV_ESC_REGISTER_FD,NV_ESC_ALLOC_OS_EVENT,NV_ESC_CHECK_VERSION_STR);
printf("status %u %u %u %u %u %u\n",NV_ERR_INVALID_ARGUMENT,NV_ERR_INVALID_OBJECT_HANDLE,NV_ERR_INVALID_OBJECT_PARENT,NV_ERR_INVALID_OBJECT_NEW,NV_ERR_NO_MEMORY,NV_ERR_NOT_SUPPORTED);
return 0;
}
