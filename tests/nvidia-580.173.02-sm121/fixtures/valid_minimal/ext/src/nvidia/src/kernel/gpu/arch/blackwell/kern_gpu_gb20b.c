static const GPUCHILDPRESENT gpuChildrenPresent_GB20B[] = {
    GPU_CHILD_PRESENT(KernelSec2, 1),
    GPU_CHILD_PRESENT(KernelHFRP, 1),
};
const GPUCHILDPRESENT *gpuGetChildrenPresent_GB20B(void) { return gpuChildrenPresent_GB20B; }
NV_STATUS gpuPowerOn_GB20B(OBJGPU *pGpu) { return NV_OK; }
NV_STATUS gpuPowerOff_GB20B(OBJGPU *pGpu) { return NV_OK; }
NV_STATUS gpuHandleSecFault_GB20B(OBJGPU *pGpu) { return NV_OK; }
