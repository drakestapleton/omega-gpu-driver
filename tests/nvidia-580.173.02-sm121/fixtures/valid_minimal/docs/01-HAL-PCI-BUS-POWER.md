# 01 — HAL, PCIe, Bus, Power & Reset (SM121 / GB20B)

## Chip Identity & NVOC HAL

- Chip registers `NV_PMC_BOOT_0` (`0x1bb000a1`) and `NV_PMC_BOOT_42` (`0x1bba1000`) are defined at `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_boot.h:1-2`.
- Released PCI ID table maps `0x2E12` (`10de:2e12`) to `NVIDIA GB10` at `EXT:/src/nvidia/generated/g_nv_name_released.h:2`.
- NVOC assigns `pChipHal->__nvoc_HalVarIdx = 74` for `GB20B` at `EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:2-3`.
- Hybrid HAL inheritance combines `GB20B`, `GB10B`, `GB202`, and `GB100` / `GB10X`.
- Child engine table `gpuChildrenPresent_GB20B` / `gpuGetChildrenPresent_GB20B` is defined at `EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:1-5`.
- Boolean properties `PDB_PROP_GPU_ZERO_FB` and `PDB_PROP_GPU_ATS_SUPPORTED` gate zero-FB and ATS paths (`EXT:/src/nvidia/src/kernel/gpu/mem_mgr/arch/blackwell/mem_mgr_gb10b_phys.c:2`).
- RM ioctl dispatch enters `nvidia_ioctl` and `NV_ESC_RM_ALLOC` (`KO:/nvidia/nv.c:3-4`).

## PCIe, BAR0, BIF & SoC Platform

- `nv_pci_probe` registers the PCI driver (`KO:/nvidia/nv-pci.c:2`) via `nv_pci_table` (`KO:/nvidia/nv-pci-table.c:2-3`).
- `KernelBif` binds via `kbifConstructHal_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/bif/arch/blackwell/kernel_bif_gb10b.c:1`).
- `KernelBus` configures the 64 MiB `BAR0` aperture via `kbusInitBars_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/bus/arch/blackwell/kern_bus_gb10b.c:1`).
- PCI config space offsets reside in `dev_xtl_ep_pcfg_gpu.h` (`EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_xtl_ep_pcfg_gpu.h:1`).
- SoC platform, BPMP, and clock hooks reside in `nv-platform.c` (`KO:/nvidia/nv-platform.c:2-3`).

## Power, Clock, Timer & HFRP

- Power sequencing runs `gpuPowerOn_GB20B` and `gpuPowerOff_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:6-7`).
- `KernelHFRP` initializes via `khfrpConstructEngine_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/hfrp/kernel_hfrp.c:1`).
- `OBJTMR` initializes via `tmrStateInitLocked_GB10B` in `timer_gb10b.c` (`EXT:/src/nvidia/src/kernel/gpu/timer/arch/blackwell/timer_gb10b.c:1`).
- Runtime PM covers `S0ix`, `DynamicPowerManagement`, and `FLR` constraints (see [Master Map](README.md#omega-driver-troubleshooting-index)).
