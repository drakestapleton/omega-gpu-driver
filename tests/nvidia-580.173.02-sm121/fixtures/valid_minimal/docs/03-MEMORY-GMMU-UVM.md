# 03 — Zero-FB Memory, GMMU, UVM & Peermem

## Zero-FB Memory & GMMU

- `PDB_PROP_GPU_ZERO_FB` and `PDB_PROP_GPU_ATS_SUPPORTED` govern unified LPDDR5x memory (`EXT:/src/nvidia/src/kernel/gpu/mem_mgr/arch/blackwell/mem_mgr_gb10b_phys.c:1-3`).
- `gpuarchGetSystemPhysAddrWidth` returns 41-bit PA and `gpuarchGetDmaAddrWidth` returns 40-bit DMA (`EXT:/src/nvidia/src/kernel/gpu/mmu/arch/blackwell/kern_gmmu_gb100.c:2-3`).
- `kern_mem_sys_gb10b.c` initializes memory system config via `kmemsysInitStaticConfig_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/mem_sys/arch/blackwell/kern_mem_sys_gb10b.c:1`).
- `kern_gmmu_gb100.c` configures MMU page levels via `kgmmuFmtInitLevels_GB100` (`EXT:/src/nvidia/src/kernel/gpu/mmu/arch/blackwell/kern_gmmu_gb100.c:1`).
- DMA-BUF export is handled in `nv-dmabuf.c` (`KO:/nvidia/nv-dmabuf.c:2`).

## nvidia-uvm & nvidia-peermem

- `uvm_blackwell` and `uvm_hal_mmu_mode_blackwell_integrated` implement Blackwell integrated MMU (`KO:/nvidia-uvm/uvm_blackwell.c:2-3`).
- Replayable faults (`replayable_faults`) are handled by `uvm_gpu_replayable_faults_isr_lock` (`KO:/nvidia-uvm/uvm_gpu_isr.c:2-3`).
- `uvm_ats` exposes `uvm_ats_mode` (`KO:/nvidia-uvm/uvm_ats.c:2-3`).
- `nvidia-peermem` registers RDMA peer memory via `ib_register_peer_memory_client` (`KO:/nvidia-peermem/nvidia-peermem.c:2`).
- `nv_gpu_ops.c` bridges RM and UVM (`EXT:/src/nvidia/src/kernel/gpu/uvm/nv_gpu_ops.c:1`).
- Cross-reference [Master Map](README.md#source-tree--module-inventory).

## Verification Notes

- Zero-FB ATS and GMMU mappings derive directly from `EXT:/src/nvidia/src/kernel/gpu/mmu/arch/blackwell/kern_gmmu_gb100.c:1-3`.
