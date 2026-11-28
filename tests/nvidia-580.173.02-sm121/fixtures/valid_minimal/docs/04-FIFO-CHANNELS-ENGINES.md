# 04 — FIFO, Channels, Runlists & Engines

## FIFO, Runlists & Channels

- `KernelFifo` initializes via `kfifoConstructHal_GB10B` with `USERD`, `GPFIFO`, and `WorkSubmitToken` doorbell (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb10b.c:1-3`).
- `dev_runlist.h` defines runlist doorbell and submission structures.
- `nv_gpu_ops.c` exposes channel and memory operations to UVM (`EXT:/src/nvidia/src/kernel/gpu/uvm/nv_gpu_ops.c:1`).
- `KernelCE` initializes copy engines via `kceStateInitLocked_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/ce/arch/blackwell/kernel_ce_gb20b.c:1`).
- `KernelGraphics` initializes via `kgraphicsConstructEngine_GB100` (`EXT:/src/nvidia/src/kernel/gpu/gr/arch/blackwell/kgraphics_gb100.c:1`).
- `KernelHwpm` initializes via `khwpmStateInitLocked_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/hwpm/arch/blackwell/kern_hwpm_gb20b.c:1`).

## omega-helix/native/gpu Crosswalk

- `OMG:/native/gpu/context.om:2` defines `fn nvstart` for device bootstrap.
- `OMG:/native/gpu/context.om:3` defines `fn nvchan` for channel/USERD/GPFIFO creation.
- `OMG:/native/gpu/context.om:4` defines `fn nvsend` for command packet submission.
- `OMG:/native/gpu/context.om:5` defines `fn nvpush` for doorbell write (`WorkSubmitToken`).
- `OMG:/native/gpu/context.om:6` defines `fn nvwait` for completion polling.
- Cross-reference [Memory & UVM](03-MEMORY-GMMU-UVM.md#zero-fb-memory--gmmu).

## Verification Notes

- Channel and engine submission paths map cleanly to `OMG:/native/gpu/context.om:2-6`.
