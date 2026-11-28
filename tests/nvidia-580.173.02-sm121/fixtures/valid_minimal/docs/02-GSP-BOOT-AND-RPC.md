# 02 — GSP-RM Boot, SEC2 COT, SPDM & RPC ABI

## GSP-RM Boot & SEC2 COT

- `KernelSec2` constructs on `GB20B` via `ksec2ConstructEngine_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/sec2/arch/blackwell/kernel_sec2_gb20b.c:1`).
- `KernelGsp` populates `WPR2` / `PREINITIALIZED_WPR_REGION` via `kgspPopulateWprMeta_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/gsp/arch/blackwell/kernel_gsp_gb10b.c:1-3`), selecting `NV_FIRMWARE_CHIP_FAMILY_GB20Y` (`gsp_ga10x` container lineage).
- `KernelFalcon` resets hardware via `kflcnResetHw_GB202` (`EXT:/src/nvidia/src/kernel/gpu/falcon/arch/blackwell/kernel_falcon_gb202.c:1`).
- `Spdm` and `ConfidentialCompute` engines appear in `gpuChildrenPresent_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:1-3`).
- `KernelHFRP` cooperates with SEC2 (`EXT:/src/nvidia/src/kernel/gpu/hfrp/kernel_hfrp.c:1`).
- `EnableGpuFirmware` registry option is defined in `nv-reg.h` (`KO:/nvidia/nv-reg.h:2-3`).

## CPU Message Queue & RPC ABI

- CPU-to-GSP command submission uses `GspMsgQueueSendCommand` in `message_queue_cpu.c` (`EXT:/src/nvidia/src/kernel/gpu/gsp/message_queue_cpu.c:1`).
- GSP log buffers `LOGINIT`, `LOGRM`, `LOGKRNL`, and `crashcat` are processed alongside `message_queue_cpu.c` (`EXT:/src/nvidia/src/kernel/gpu/gsp/message_queue_cpu.c:2`).
- RPC transport uses `rpcSendMessage_IMPL` in `rpc.c` (`EXT:/src/nvidia/src/kernel/vgpu/rpc.c:1`).
- PCI probe and BAR0 init precede GSP boot (`KO:/nvidia/nv-pci.c:2`, `EXT:/src/nvidia/src/kernel/gpu/bus/arch/blackwell/kern_bus_gb10b.c:1`).
- RM ioctl paths can forward control RPCs (`KO:/nvidia/nv.c:3-4`).
- Cross-reference [Master Map](README.md#source-tree--module-inventory) and [HAL & Power](01-HAL-PCI-BUS-POWER.md#power-clock-timer--hfrp).

## Verification Notes

- Every GSP boot and RPC claim maps back to `KO:/` and `EXT:/` source symbols (`EXT:/src/nvidia/src/kernel/gpu/gsp/message_queue_cpu.c:1-2`).
