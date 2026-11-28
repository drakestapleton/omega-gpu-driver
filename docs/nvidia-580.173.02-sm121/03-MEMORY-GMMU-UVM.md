# 03 — Zero-FB Unified Memory, GMMU v3, `nvidia-uvm`, & `nvidia-peermem` (`SM121` / `GB20B`)

**Target Silicon & Driver:** NVIDIA GB10 Grace Blackwell Superchip (`SM121` / `GB20B`, PCI `10de:2e12` at `000f:01:00.0`, `BOOT_0=0x1bb000a1`, `BOOT_42=0x1bba1000`, `subsys=10de:0000`, single 64 MiB BAR0, IOMMU group 20) on NVIDIA Open Kernel Modules `580.173.02` (`aarch64`).

**Citation Roots:**
- `KO:/<relpath>:<line>` — `/usr/src/nvidia-580.173.02/<relpath>` (verified identical to `EXT:/kernel-open/<relpath>`).
- `EXT:/<relpath>:<line>` — `~/workspace/_ext/open-gpu-kernel-modules-580.173.02/<relpath>` (`20e4e6e`).
- `OMG:/<relpath>:<line>` — `<omega-helix>/<relpath>`.

---

## 1. Zero-FB Unified Memory, 41-bit PA vs 40-bit DMA, `MemoryManager`, & `KernelMemorySystem`

### 1.1 `GB20B` Chip Properties & `ZERO_FB` / `ATS` NVOC Wiring

On `GB20B`, NVIDIA RM wires the GPU exclusively as a **Zero-Framebuffer (`ZERO_FB`), ATS-capable integrated Blackwell GPU** using coherent system LPDDR5x rather than discrete VRAM (`ADDR_FBMEM`).

| Property / Table | Verified Setting on `GB20B` | Contrast (`GB10B` / Discrete) | Source Citation |
|---|---|---|---|
| `PDB_PROP_GPU_ATS_SUPPORTED` | `NV_TRUE` (`GB10B \| GB20B \| GB20C`) | `NV_FALSE` on other chips | `EXT:/src/nvidia/generated/g_gpu_nvoc.c:157-167` |
| `PDB_PROP_GPU_ZERO_FB` | `NV_TRUE` (`GB10B \| GB20B \| GB20C`) | `NV_FALSE` on discrete GPUs | `EXT:/src/nvidia/generated/g_gpu_nvoc.c:214-224` |
| `PDB_PROP_GPU_PREINITIALIZED_WPR_REGION` | `NV_TRUE` (`GB10B \| GB20B \| GB20C`) | `NV_FALSE` on discrete GPUs | `EXT:/src/nvidia/generated/g_gpu_nvoc.c:191-201` |
| `PDB_PROP_GPU_TRIGGER_PCIE_FLR` | `NV_FALSE` on `GB20B` | `NV_TRUE` only on `GB10B` | `EXT:/src/nvidia/generated/g_gpu_nvoc.c:169-189` |
| `PDB_PROP_GPU_CLKS_IN_TEGRA_SOC` | `NV_FALSE` on `GB20B` | `NV_TRUE` only on `GB10B` | `EXT:/src/nvidia/generated/g_gpu_nvoc.c:169-189` |
| `gpuChildrenPresent_GB20B` | 29 children (`MemoryManager`, `KernelMemorySystem`, `KernelGmmu`, `OBJUVM`, `KernelCE` x2, `KernelGraphics` x2, `KernelGsplite`, `KernelHFRP`, ...) | Defines exact `GB20B` RM object graph | `EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:56-95` |

#### `ZERO_FB` and `ATS` Branching in Core RM

1. **`MemoryManager` (`EXT:/src/nvidia/src/kernel/gpu/mem_mgr/mem_mgr.c`)**:
   - `:442-454`: Selects `ADDR_SYSMEM` instead of `ADDR_FBMEM` when `PDB_PROP_GPU_ZERO_FB` is set.
   - `:489-497` (`memmgrInitInternalChannels_IMPL`): Skips global `CeUtils` creation on CPU-RM when `ZERO_FB` is set.
   - `:2678-2679`: Skips MIG partitionable BAR1 setup when `ZERO_FB` is set.
2. **`KernelMemorySystem` (`EXT:/src/nvidia/src/kernel/gpu/mem_sys/kern_mem_sys.c`)**:
   - `:179-207`: When `IS_GSP_CLIENT(pGpu)` and `pGSCI->bAtsSupported` are true, sets `PDB_PROP_GPU_ATS_SUPPORTED = NV_TRUE`, sets `PDB_PROP_GPU_C2C_SYSMEM = NV_TRUE` (`:199`), and invokes `kmemsysSetupCoherentCpuLink` (`:207`).
   - `:237-267` (`kmemsysStatePreLoad_IMPL`): Calls `kmemsysProgramSysmemFlushBuffer_HAL` and `kmemsysAssertSysmemFlushBufferValid_HAL`.
   - `:430-439`: `ZERO_FB` exempts compressible surface allocations from requiring `bScrubOnFreeEnabled`.
   - `:556-566`: Skips the `Insufficient memory` FB-size check when `ZERO_FB` is active.
   - `:628-630` (`kmemsysGetMIGGPUInstanceMemInfo_IMPL`): Returns `NV_OK` early under `ZERO_FB`.
3. **`MEMORY_DESCRIPTOR` Allocation (`EXT:/src/nvidia/src/kernel/gpu/mem_mgr/mem_desc.c`)**:
   - `memdescAlloc` (`:1074-1392`):
     - On non-`ZERO_FB` GSP (`RMCFG_FEATURE_PLATFORM_GSP`, `:1093-1105`), forces `ADDR_SYSMEM` -> `ADDR_FBMEM`.
     - On `ZERO_FB` GSP (`RMCFG_FEATURE_PLATFORM_GSP && PDB_PROP_GPU_ZERO_FB`, `:1140-1146`), redirects `ADDR_FBMEM` -> `ADDR_SYSMEM` (`WARNING FB alloc on GSP Firmware moved to sysmem`).
     - At **`mem_desc.c:1359`**: executes `NV_CHECK_OK(status, LEVEL_ERROR, _memdescAllocInternal(pMemDesc));` — the exact site of `NV_ERR_NO_MEMORY` (`0x00000051`) seen in Spark `dmesg`.
   - `_memdescAllocInternal` (`:777-1063`):
     - `ADDR_SYSMEM` / `ADDR_EGM` (`:801-871`): Calls `osAllocPages(pMemDesc)` (`:804`), sets `Allocated = 1` (`:822`), and calls `memdescMapIommu(pMemDesc, pGpu->busInfo.iovaspaceId)` (`:833`), freeing pages and propagating failure if IOMMU/DMA mapping fails.
     - `ADDR_FBMEM` (`:872-1040`): Returns `NV_ERR_BROKEN_FB` if `PDB_PROP_GPU_BROKEN_FB && !gpuIsCacheOnlyModeEnabled`; allocates `pFbAllocInfo` / `pFbAllocPageFormat` via `portMemAllocNonPaged` (`:990-994`, returning `NV_ERR_NO_MEMORY` on NULL); calls `memmgrAllocResources` (`:1002`) + `vidmemAllocResources` (`:1006`).

---

### 1.2 41-bit System Physical Address vs 40-bit Inst-Block DMA Mask & `mem_desc.c:1359` OOM

`GB20B` inherits `GB10B`'s split between its **41-bit system physical address width (`2 TiB`)** and its **40-bit early/instance-block DMA mask (`1 TiB`)**:

- `EXT:/src/common/inc/swref/published/blackwell/gb10b/hwproject.h:27`:
  `#define NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS 41`
- `EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_arch_gb10b.c:27-42` (42 lines total; bound via `EXT:/src/nvidia/generated/g_gpu_arch_nvoc.c:141-169`):
  - `gpuarchGetSystemPhysAddrWidth_GB10B` (`:27-31`) returns `41` (`NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS`).
  - `gpuarchGetDmaAddrWidth_GB10B` (`:32-42`) returns `40` (`NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS - 1`), explicitly documented: *"This is to make sure that the Instance Block allocations happen within the 40-bit range."*

#### Two-Stage PCI DMA Mask Transition

1. **Stage 1 — Early Probe (40-bit, `0xFFFFFFFFFF`)**:
   - `EXT:/src/nvidia/arch/nvalloc/unix/src/osinit.c:1525-1530` reads `dmaAddrWidth = gpuarchGetDmaAddrWidth(pGpuArch)` (`40`, falling back to `gpuarchGetSystemPhysAddrWidth` only if `0`) and calls `nv_set_dma_address_size(pNv, dmaAddrWidth)`.
   - `KO:/nvidia/nv.c:3168-3189` (`nv_set_dma_address_size`): computes `new_mask = (((NvU64)1) << phys_addr_bits) - 1` (`0xFFFFFFFFFF`), sets `nvl->dma_dev.addressable_range.limit = new_mask`, and when `!nvl->tce_bypass_enabled`, calls `dma_set_mask(&nvl->pci_dev->dev, new_mask)` and `dma_set_coherent_mask(&nvl->pci_dev->dev, new_mask)`.
   - This produces the `dmesg` line `nvidia 000f:01:00.0: Using 40-bit DMA addresses`.
2. **Stage 2 — Post-GSP RPC Widening (41-bit, `0x1FFFFFFFFFF`)**:
   - `EXT:/src/nvidia/src/kernel/vgpu/rpc.c:1500` restores `osDmaSetAddressSize(pGpu->pOsGpuInfo, gpuarchGetSystemPhysAddrWidth_HAL(gpuGetArch(pGpu)))` (`41` bits).
   - This drives `/proc/driver/nvidia/gpus/000f:01:00.0/information` reporting `DMA Size: 41 bits` / `DMA Mask: 0x1ffffffffff` (`nv_count_bits(pci_dev->dma_mask)`, `KO:/nvidia/nv-procfs.c:154-156`).
3. **Sysmem Flush Buffer Narrowing Quirk**:
   - `EXT:/src/nvidia/src/kernel/gpu/mem_sys/arch/maxwell/kern_mem_sys_gm107.c:309-325` temporarily narrows `osDmaSetAddressSize` to `flushBufferDmaAddressSize` while allocating the sysmem flush buffer, then restores `gpuSysPhysAddrWidth`.

#### Linux DMA Enforcement & Root Cause of `NV_ERR_NO_MEMORY` (`0x51`) at `mem_desc.c:1359`

- `KO:/nvidia/nv-dma.c:53-64` (`nv_dma_is_addressable`): enforces `start >= addressable_range.start && limit <= addressable_range.limit && limit >= start`.
- `KO:/nvidia/nv-dma.c:66-99` (`nv_dma_map_contig`) and `:326-369` (`nv_dma_map_scatterlist`): call `dma_map_page_attrs` (passing `DMA_ATTR_SKIP_CPU_SYNC` iff `cache_type == NV_MEMORY_UNCACHED`) or `dma_map_sg`, then check `nv_dma_is_addressable`; failure logs `"DMA address not in addressable range of device (0x%llx-0x%llx, 0x%llx-0x%llx)"` and returns `NV_ERR_INVALID_ADDRESS`.
- `KO:/nvidia/nv-dma.c:394,477,548`: reject `page_count > get_num_physpages()` with `NV_ERR_INVALID_REQUEST`.
- `KO:/nvidia/nv-dma.c:877-907` (`nv_dma_cache_invalidate`): on `NVCPU_AARCH64`, calls `dma_sync_single_for_device(..., DMA_FROM_DEVICE)` / `dma_sync_sg_for_device`.

**Why `mem_desc.c:1359` returns `NV_ERR_NO_MEMORY` (`0x51`)**: Under `ADDR_SYSMEM`, `memdescAlloc` (`mem_desc.c:1074-1392`, call site `:1359`) calls `_memdescAllocInternal` -> `osAllocPages` (`mem_desc.c:804`) -> `nv_alloc_contig_pages` (`KO:/nvidia/nv-vm.c:358-480`, failure at `:411`) / `nv_alloc_system_pages` (`KO:/nvidia/nv-vm.c:482-578`, failure at `:535`) -> `os_alloc_pages_node` (`KO:/nvidia/os-interface.c:1662-1755`, calling `alloc_pages_node` at `:1740` and setting `NV_ERR_NO_MEMORY` at `:1746`), followed by `memdescMapIommu` (`mem_desc.c:833`). When `000f:01:00.0` sits behind `arm-smmu-v3` (`iommu.passthrough=0`, IOMMU group 20 `type=DMA`) or experiences 40-bit/contiguous DMA-zone/IOVA exhaustion (note `MemTotal ~127.9 GiB` with `SwapTotal: 0 kB`, plus IOMMU reserved regions `0xa1600000..0xb97fffff` and `0x280000000..0x302ffffff` fragmenting low physical space before the 41-bit mask transition or during large contiguous/pinned allocations), `osAllocPages` or IOMMU/DMA resource allocation fails and bubbles `NV_ERR_NO_MEMORY` (`0x51`) out of `mem_desc.c:1359` (or `NV_ERR_INVALID_ADDRESS` if an address exceeds the active `40-bit` window).

---

### 1.3 `MemoryManager` (`GB20B` / `GB10B`): Carveouts, Regions, & PTE Kinds

#### NVOC `MemoryManager` Properties & Bindings (`EXT:/src/nvidia/generated/g_mem_mgr_nvoc.c`)

- **Key `GB20B` properties**:
  - `bFbRegionsSupported = TRUE` (`:232`), `bPmaEnabled = TRUE` (`:244`), `bClientPageTablesPmaManaged = TRUE` (`:257`), `bScanoutSysmem = TRUE` (`:265`), `bSmallPageCompression = TRUE` (`:288`), `bSysmemCompressionSupportDef = TRUE` (`:301`), `bPlatformFullyCoherent = TRUE` (`:351`), `bAllowNoncontiguousAllocation = TRUE` (`:366`), `bFastScrubberSupportsSysmem = TRUE` (`:409`), `bSysmemPageSizeDefaultAllowLargePages = TRUE` (`:421`).
- **Explicit `GB20B` HAL bindings**:
  - Zero-FB / carveout regions (`_GB10B`): `memmgrAllocateConsoleRegion_GB10B` (`:566`), `memmgrInitZeroFbRegionsHal_GB10B` (`:1367`), `memmgrAllocScanoutCarveoutRegionResources_GB10B` (`:1379`), `memmgrAllocFromScanoutCarveoutRegion_GB10B` (`:1391`), `memmgrFreeScanoutCarveoutRegionResources_GB10B` (`:1403`), `memmgrFreeFromScanoutCarveoutRegion_GB10B` (`:1415`), `memmgrCreateScanoutCarveoutHeap_GB10B` (`:1427`), `memmgrDestroyScanoutCarveoutHeap_GB10B` (`:1439`), `memmgrDuplicateFromScanoutCarveoutRegion_GB10B` (`:1451`).
  - Z-kinds, compression & coherence (`_GB20B`): `memmgrChooseKindZ_GB20B` (`:894`), `memmgrChooseKindCompressZ_GB20B` (`:912`), `memmgrGetUncompressedKind_GB20B` (`:940`), `memmgrGetCompressedKind_GB20B` (`:958`), `memmgrIsKind_GB20B` (`:986`), `memmgrIsMemoryIoCoherent_GB20B` (`:1462`).
  - Inherited Blackwell/Hopper helpers: `memmgrMemUtilsSec2CtxInit_GH100` (`:624`), `memmgrMemUtilsCheckMemoryFastScrubEnable_GH100` (`:656`), `memmgrGetMaxContextSize_GB202` (`:746`), `memmgrIsMemDescSupportedByFla_GB100` (`:1032`), `memmgrGetFBEndReserveSizeEstimate_GB100` (`:1355`).

#### Zero-FB Carveout Regions (`EXT:/src/nvidia/src/kernel/gpu/mem_mgr/arch/blackwell/mem_mgr_gb10b_phys.c`)

- `memmgrInitZeroFbRegionsHal_GB10B` (`:86-121`): Initializes Zero-FB memory region tracking and calls `memmgrCreateScanoutCarveoutHeap` (`:101`).
- `memmgrCreateScanoutCarveoutHeap_GB10B` (`:124-148`): Calls `_memmgrSocGetScanoutCarveout` (`:32-66`) -> `memmgrGetCarveoutRegionInfo` (`:404-420`), which issues `NV2080_CTRL_CMD_FB_GET_CARVEOUT_REGION_INFO` (`:416`) for `CARVEOUT_TYPE_DISPLAY_FRM` (`:57`) to build `pMemoryManager->pScanoutHeap` (`OBJEHEAP`); clears `PDB_PROP_GPU_ALLOC_ISO_SYS_MEM_FROM_CARVEOUT` if no scanout carveout exists (file is `484` lines total).
- `memmgrAllocFromScanoutCarveoutRegion_GB10B` (`:223-285`): Allocates an `ADDR_SYSMEM` + `NV_MEMORY_UNCACHED` `MEMORY_DESCRIPTOR` flagged `MEMDESC_FLAGS_ALLOC_FROM_SCANOUT_CARVEOUT`.
- `memmgrAllocateConsoleRegion_GB10B` (`:425-484`): Queries `CARVEOUT_TYPE_UEFI` (`:452`) and builds an `ADDR_SYSMEM` + `NV_MEMORY_UNCACHED` `MEMORY_DESCRIPTOR` (`RM_PAGE_SIZE_64K` alignment, `MEMDESC_FLAGS_SKIP_RESOURCE_COMPUTE | MEMDESC_FLAGS_ALLOC_FROM_UEFI_CARVEOUT`).

#### `GB20B` PTE Kinds & IO-Coherence (`mem_mgr_gb20b.c`, `mem_mgr_gb20b_base.c`, `gb20b/dev_mmu.h`, `kind_macros.h`)

Define the 4-bit `NV_MMU_VER3_PTE_KIND` space (`0x0..0xF`): `NV_MMU_PTE_KIND_PITCH`..`NV_MMU_PTE_KIND_SMSKED_MESSAGE` (`EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_mmu.h:26-49`) and `PTEKIND_PITCH`..`PTEKIND_GENERIC_MEMORY` (`EXT:/src/common/inc/swref/published/blackwell/gb20b/kind_macros.h:27-35`):

| Kind Hex | Symbol (`gb20b/dev_mmu.h:26-49`) | Category |
|---|---|---|
| `0x0` | `NV_MMU_PTE_KIND_PITCH` | Linear pitch sysmem/surface |
| `0x1` | `NV_MMU_PTE_KIND_Z16` | Depth 16-bit |
| `0x2` | `NV_MMU_PTE_KIND_S8` | Stencil 8-bit |
| `0x3` | `NV_MMU_PTE_KIND_S8Z24` | Depth/Stencil 24+8 |
| `0x4` | `NV_MMU_PTE_KIND_ZF32_X24S8` | Float depth + stencil |
| `0x5` | `NV_MMU_PTE_KIND_Z24S8` | Depth/Stencil |
| `0x6` | `NV_MMU_PTE_KIND_GENERIC_MEMORY` | Default block-linear / generic |
| `0x7` | `NV_MMU_PTE_KIND_INVALID` | Invalid kind |
| `0x8` | `NV_MMU_PTE_KIND_GENERIC_MEMORY_COMPRESSIBLE` | Compressed generic |
| `0x9` | `NV_MMU_PTE_KIND_GENERIC_MEMORY_COMPRESSIBLE_DISABLE_PLC` | Compressed generic, PLC disabled |
| `0xA` | `NV_MMU_PTE_KIND_S8_COMPRESSIBLE_DISABLE_PLC` | Compressed S8, PLC disabled |
| `0xB` | `NV_MMU_PTE_KIND_Z16_COMPRESSIBLE_DISABLE_PLC` | Compressed Z16, PLC disabled |
| `0xC` | `NV_MMU_PTE_KIND_S8Z24_COMPRESSIBLE_DISABLE_PLC` | Compressed S8Z24, PLC disabled |
| `0xD` | `NV_MMU_PTE_KIND_ZF32_X24S8_COMPRESSIBLE_DISABLE_PLC` | Compressed ZF32_X24S8, PLC disabled |
| `0xE` | `NV_MMU_PTE_KIND_Z24S8_COMPRESSIBLE_DISABLE_PLC` | Compressed Z24S8, PLC disabled |
| `0xF` | `NV_MMU_PTE_KIND_SMSKED_MESSAGE` | SMSKED message kind |

- **`mem_mgr_gb20b.c`**:
  - `memmgrChooseKindZ_GB20B` (`:47-67`): Restricts Z kinds to `S8` (`0x2`), `Z16` (`0x1`), else `GENERIC_MEMORY` (`0x6`).
  - `memmgrChooseKindCompressZ_GB20B` (`:79-99`): Restricts compressed Z kinds to `0xA`, `0xB`, else `0x8`.
  - `memmgrGetUncompressedKind_GB20B` (`:114-140`) & `memmgrGetCompressedKind_GB20B` (`:143-169`): Map `PITCH`/`S8`/`Z16`/`GENERIC_MEMORY` <-> compressible / disable-PLC variants (`0x8..0xB`).
  - `memmgrIsMemoryIoCoherent_GB20B` (`:179-187`): Returns `!FLD_TEST_DRF(OS32, _ATTR2, _ISO, _YES, pAllocData->attr2)` — **ISO display scanout allocations are NOT IO-coherent**, whereas normal compute/render allocations are IO-coherent.
- **`mem_mgr_gb20b_base.c`**:
  - `memmgrIsKind_GB20B` (`:41`): Classifies compressible, Z, and pitch kinds against the `GB20B` kind table.

---

### 1.4 `KernelMemorySystem` (`GB20B` / `GB10B` / `GH100`) & L2 Cache Coherence

#### NVOC Configuration (`EXT:/src/nvidia/generated/g_kern_mem_sys_nvoc.c`)

- **Properties**: `bGpuCacheEnable = NV_TRUE` (`:250`), `bL2CleanFbPull = NV_TRUE` (`:260`), **`l2WriteMode = FB_CACHE_WRITE_MODE_WRITEBACK`** (`:278`, on `GB10B | GB20B | GB20C | T234D | T264D` — discrete dGPUs use `WRITETHROUGH`).
- **HAL bindings**: `kmemsysReadUsableFbSize_GA102` (`:357`), `kmemsysCacheOp_GH100` (`:391`), `kmemsysDoCacheOp_GH100` (`:402`), `kmemsysReadL2SysmemInvalidateReg_68b109` (`:413`), `kmemsysWriteL2SysmemInvalidateReg_f2d351` (`:424`), `kmemsysInitHshub0Aperture_GB100` (`:457`), `kmemsysDestroyHshub0Aperture_GB100` (`:469`), `kmemsysProgramSysmemFlushBuffer_GB10B` (`:528`), `kmemsysGetFlushSysmemBufferAddrShift_GB10B` (`:554`), `kmemsysNeedInvalidateGpuCacheOnUnmap_T194` (`:691`), `kmemsysIsNonPasidAtsSupported_88bc07` (`:853`).

#### Sysmem Flush Buffer & `FBHUB0` vs `HSHUB0` Split

| Register / Function | `GB20B` (`_GB10B`) Path | Discrete `GB100` Path | Citation |
|---|---|---|---|
| Sysmem flush buffer LO | `NV_PFB_FBHUB0_PCIE_FLUSH_SYSMEM_ADDR_LO` = `0x008a1d58` (mask `0xffffff00`, shift `8`, 256B aligned) | `NV_PFB_HSHUB0` (`0x00870000..0x00870fff`) | `EXT:/src/common/inc/swref/published/blackwell/gb10b/dev_fbhub.h:27-34`, `kern_mem_sys_gb100.c:49-203` |
| Sysmem flush buffer HI | `NV_PFB_FBHUB0_PCIE_FLUSH_SYSMEM_ADDR_HI` = `0x008a1d5c` (mask `0x000fffff`, up to 52-bit PA) | `HSHUB0` | `EXT:/src/common/inc/swref/published/blackwell/gb10b/dev_fbhub.h:27-34` |
| HAL implementation | `kmemsysProgramSysmemFlushBuffer_GB10B`, `kmemsysAssertSysmemFlushBufferValid_GB10B`, `kmemsysGetFlushSysmemBufferAddrShift_GB10B` | `kern_mem_sys_gb100.c` | `EXT:/src/nvidia/src/kernel/gpu/mem_sys/arch/blackwell/kern_mem_sys_gb10b.c:40-108` |

#### L2 Sysmem Flush & Invalidation Sequence (`kmemsysCacheOp_GH100`)

In `EXT:/src/nvidia/src/kernel/gpu/mem_sys/arch/hopper/kern_mem_sys_gh100.c:230-371` paired with `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:42-59`:
1. **Mandatory sysmembar prerequisite (`:259`)**: Calls `kbusSendSysmembarSingle_HAL(pGpu, pKernelBus)` **before** issuing L2 cache operations (GK20A LTC IAS section 5.5 ordering quirk).
2. **Writeback flush (`:267-277`)**: For `FB_CACHE_SYSTEM_MEMORY`, promotes `FB_CACHE_INVALIDATE` -> `FB_CACHE_EVICT` (`:267-273`) and writes `NV_XAL_EP_UFLUSH_L2_FLUSH_DIRTY` (`:277`).
3. **Sysmem L2 invalidate (`dev_vm.h:42-59`)**: Triggers `NV_VIRTUAL_FUNCTION_PRIV_FUNC_L2_SYSMEM_INVALIDATE` (`0x00000F10`, token `[30:0]`) and polls `NV_VIRTUAL_FUNCTION_PRIV_FUNC_L2_SYSMEM_INVALIDATE_COMPLETED` (`0x00000F14`, `_STATUS` `[31:31]` `BUSY=1`/`IDLE=0`, bounded by `NV_XAL_EP_MEMOP_MAX_OUTSTANDING`). (`PEERMEM_INVALIDATE` is at `0x00000F18` / `_COMPLETED` `0x00000F1C`.)

---

### 1.5 Linux Cache Attributes, ARM64 `MT_NORMAL_NC` vs `MT_DEVICE_nGnRnE`, & `OMG:/native/gpu/` Crosswalk

#### Kernel Cache Attribute & AArch64 `pgprot` Mapping

| Layer | Mechanism / Value | Critical Detail | Citation |
|---|---|---|---|
| RM cache enums | `NV_MEMORY_CACHED=0`, `NV_MEMORY_UNCACHED=1`, `NV_MEMORY_WRITECOMBINED=2`, `NV_MEMORY_UNCACHED_WEAK=7` | Passed across RM / `nvcpumap` / `nv_alloc_*` | `KO:/common/inc/os/nv_memory_type.h:30-35` |
| AArch64 `NV_PGPROT_UNCACHED` | `__pgprot_modify(old_prot, PTE_ATTRINDX_MASK, PTE_ATTRINDX(MT_NORMAL_NC))` | Normal Non-Cacheable (used for uncached/WC sysmem) | `KO:/common/inc/nv-pgprot.h:69-70,81` |
| AArch64 `NV_PGPROT_UNCACHED_DEVICE` | `pgprot_noncached(old_prot)` -> `MT_DEVICE_nGnRnE` | **Strictly** for `NV_MEMORY_TYPE_REGISTERS` / BAR0 MMIO | `KO:/common/inc/nv-pgprot.h:75` |
| AArch64 `NV_PGPROT_WRITE_COMBINED_DEVICE` | `PROT_DEFAULT \| PTE_PXN \| PTE_UXN \| PTE_ATTRINDX(MT_DEVICE_nGnRE)` | Device gathering/reordering for device MMIO | `KO:/common/inc/nv-pgprot.h:77-80` |
| Caching policy macro | `#define NV_ALLOW_CACHING(mt) ((mt) != NV_MEMORY_TYPE_REGISTERS)` | Allows CPU WB (`MT_NORMAL`) for all non-MMIO on ARM64 | `KO:/common/inc/nv-linux.h:958` |
| `mmap` encoding | `nv_encode_caching`; `IS_REG_OFFSET` forces `NV_MEMORY_UNCACHED` + `NV_MEMORY_TYPE_REGISTERS` | `nvidia_mmap_sysmem` uses `nv_remap_page_range` (carveout/guest/import_sgt) or `vm_insert_page`; `/dev/nvidiactl` uses `NV_MEMORY_TYPE_SYSTEM` | `KO:/nvidia/nv-mmap.c:328-394,417-470,567-597,699-724` |
| Backing page allocator | `nv_alloc_contig_pages`, `nv_alloc_system_pages` (`alloc_pages_node` / `__get_free_pages`) | Calls `nv_set_*_memory_type(..., NV_MEMORY_UNCACHED)` when `!= CACHED`; restores `NV_MEMORY_WRITEBACK` on free | `KO:/nvidia/nv-vm.c:358-625`, `KO:/nvidia/os-interface.c:1662-1755` (`:1740,1746`) |
| Kernel space & barriers | `os_map_kernel_space` (`nv_ioremap_cache`/`wc`/`nocache`); `os_flush_cpu_write_combine_buffer` (`dsb st`) | `os_flush_cpu_cache_all` skips when `nvos_is_chipset_io_coherent()` | `KO:/nvidia/os-interface.c:975-1097` |
| DMA-BUF export | `nv_dma_buf_map` uses `nv_dma_buf_map_pages` if `priv->nv->coherent && DEFAULT`, else `nv_dma_buf_map_pfns` | `acquire_release_all_gpu_lock_on_dup` enabled only for `ZERO_FB` chips | `KO:/nvidia/nv-dmabuf.c:139,343,359,369,484,1066-1130,1454-1458,1530` |

#### Crosswalk to `OMG:/native/gpu/` (`context.om`, `batch.om`, `ring.om`, `gg.om`)

1. **Coherence attribute pairing (`OMG:/native/gpu/context.om:930-950`, `EXT:/src/common/sdk/nvidia/inc/nvos.h:1067-1126,1444-1460,1608-1642`)**:
   - `nvalloc_ex` populates `NV_MEMORY_ALLOCATION_PARAMS` (`128` bytes, `cls = 62` `NV01_MEMORY_SYSTEM`): `flags = 49409 (0xC101)` at offset `8` (`:930`), `attr = 436207616 (0x1A000000)` at offset `24` (`:931`, with `[31:29]` `NVOS32_ATTR_COHERENCY = 0 = NVOS32_ATTR_COHERENCY_UNCACHED`), `attr2 = 9` (`ZBC_PREFER_NO_ZBC=1` + `GPU_CACHEABLE_NO=2` when `cached == false`) vs `5` (`GPU_CACHEABLE_YES=1` when `cached == true`) at offset `28` (`:932-936`), and `format = 6` at offset `32` (`:937`).
   - It then maps via `nvcpumap(h, size, true, 0)` on `/dev/nvidiactl` (`:950`). Because `attr` specifies `NVOS32_ATTR_COHERENCY_UNCACHED`, `system_mem.c` (`EXT:/src/nvidia/src/kernel/mem_mgr/system_mem.c:254-270`) calls `memSetSysmemCacheAttrib` (`EXT:/src/nvidia/src/kernel/mem_mgr/mem.c:1268-1308`, specifically `:1285-1308`), which sets `cpuCacheAttrib = NV_MEMORY_UNCACHED` (`1`); `/dev/nvidiactl` `mmap` then calls `nv_encode_caching(&vma->vm_page_prot, at->cache_type, NV_MEMORY_TYPE_SYSTEM)` (`KO:/nvidia/nv-mmap.c:699-701` -> `:350-351`), applying `NV_PGPROT_UNCACHED` — so Grace CPU maps these buffers as **`MT_NORMAL_NC`**, **not** `MT_NORMAL` WB (obtaining `MT_NORMAL` WB via `/dev/nvidiactl` `mmap` would require `NVOS32_ATTR_COHERENCY_WRITE_BACK = 5` at `[31:29]` of `attr`, setting `cpuCacheAttrib = NV_MEMORY_CACHED`). `nvalloc_ex` next registers the external range in UVM (`uvmctl 73` = `UVM_CREATE_EXTERNAL_RANGE` at `:968`), maps GPU VA (`:983`), and binds via `UVM_MAP_EXTERNAL_ALLOCATION` (`uvmctl 33` at `:1006`).
   - Shared pushbuffers (`nvfifo` at `context.om:1219`), batch packet buffers (`gbpkt` at `OMG:/native/gpu/batch.om:29`), and lock-free Grace<->Blackwell split rings (`RING_NVALLOC_CACHED = 0` at `OMG:/native/gpu/ring.om:6-22`) intentionally pass `cached = false` (`attr2 = 9`, `GPU_CACHEABLE_NO`), bracketing transitions with GPU `MEMBAR.SC.SYS` + CPU `DSB SY` (`cpufence`). Meanwhile `nvnotify` (`context.om:1224`) uses `cached = true` (`attr2 = 5`, `GPU_CACHEABLE_YES`).
   - **Coherence pitfall**: On `GB20B`, GPU L2 is writeback (`FB_CACHE_WRITE_MODE_WRITEBACK`) and `APERTURE=2` (`SYSTEM_COHERENT_MEMORY`) is IO-coherent. When writing a standalone pure-`.om` VFIO/bare-metal driver without `nvidia.ko`, either pair CPU `MT_NORMAL` WB with `APERTURE=2` + `PCF` `CACHED` (`ACE`), **or** pair CPU `MT_NORMAL_NC` with `APERTURE=3` (`SYSTEM_NON_COHERENT_MEMORY`) + `PCF` `UNCACHED`. Never map GPU buffers with Linux `pgprot_noncached()` (`MT_DEVICE_nGnRnE`, which triggers alignment faults on unaligned/SIMD accesses), and never mix CPU `MT_NORMAL` WB with GPU `APERTURE=3` / uncached without explicit `L2_SYSMEM_INVALIDATE` + CPU cache maintenance.
2. **40-bit VA ceiling & 49-bit cap (`OMG:/native/gpu/context.om:175,269,584,756,959,1069,1078,1269,1331`)**:
   - On the `/dev/aien-gpu` path (`agfull`/`agalloc_ex` at `context.om:175,269`), `nvnext` starts at `64 GiB` (`68719476736`) with a `< 1 TiB` (`1099511627776`, 40-bit) ceiling; on the `/dev/nvidiactl` path (`nvstart` at `:584`, `nvcpumap` at `:756`, `nvchan` at `:1269`, `nvsend` at `:1331`), `context.om` likewise starts `nvnext` at `64 GiB` and enforces `< 1 TiB` (`1099511627776`), while `nvalloc_ex` (`:959`) checks a 49-bit ceiling of `562949869535232` (`2^49 - 80 MiB`, matching `0x1fffffb000000` at `:1078` vs `2^49 - 1 = 562949953421311` at `:1069`). That 40-bit VA guard keeps GPFIFO/command VAs aligned with early-stage 40-bit addressing constraints, while physical DMA allocations still depend on RM's 40->41-bit mask lifecycle.
3. **`NV_ERR_NO_MEMORY` (`0x51` = `81`) retry asymmetry (`OMG:/native/gpu/gg.om:47-55`)**:
   - `gg.om` retries `NV_ERR_NO_MEMORY` (`81`, `50 x 100 ms`) **only** at `nvstage == 35` (compute object `nvalc` in `context.om:1245-1258`, indicating another job holds the GPU). At `nvstage == 21` (`nvalloc_ex` `nvalc` in `context.om:927-945`), `gg.om` aborts immediately without retry — which is the exact user-space manifestation when `mem_desc.c:1359` fails due to sysmem/IOMMU/40-bit-DMA exhaustion.

---

## 2. GMMU Page Tables, TLB Invalidation & Fault Packet Formats (`GB20B` / `GB10X` / `GB100` / `GH100`)

### 2.1 NVOC `KernelGmmu` Capabilities & 5-PDE / 6-Level Hierarchy

- **`EXT:/src/nvidia/generated/g_kern_gmmu_nvoc.c` (`GB20B`)**:
  - `defaultBigPageSize = 64KB` (`:283`)
  - `bPageSize512mbSupported = NV_TRUE` (`:306`)
  - `bPageSize256gbSupported = NV_FALSE` (`:315-321`) — **256 GiB pages are disabled on `GB20B`**.
  - Key HALs: `kgmmuFmtFamiliesInit_GH100` (`:727`), `kgmmuTranslatePtePcfFromSw_GH100` (`:734`), `kgmmuTranslatePtePcfFromHw_GH100` (`:745`), `kgmmuTranslatePdePcfFromSw_GH100` (`:756`), `kgmmuTranslatePdePcfFromHw_GH100` (`:767`), `kgmmuInstBlkMagicValueGet_GA10B` (`:457`), `kgmmuCheckPendingInvalidates_TU102` (`:546`), `kgmmuCommitTlbInvalidate_GB100` (`:560`), `kgmmuSetPdbToInvalidate_TU102` (`:574`), `kgmmuIssueReplayableFaultBufferFlush_GH100` (`:826`), `kgmmuToggleFaultOnPrefetch_GH100` (`:837`), `kgmmuFaultBufferAllocSharedMemory_GH100` (`:948`), `kgmmuFaultBufferFreeSharedMemory_GH100` (`:959`), `kgmmuGetGraphicsEngineId_GH100` (`:1011`), `kgmmuReadShadowBufPutIndex_GH100` (`:1053`), `kgmmuIsReplayableShadowFaultBufferFull_GH100` (`:1208`), `kgmmuReadClientShadowBufPutIndex_GB100` (`:1231`), `kgmmuWriteClientShadowBufPutIndex_GB100` (`:1254`), `kgmmuInitCeMmuFaultIdRange_GA100` (`:1275`), `kgmmuGetFaultType_GB100` (`:1568`).

- **Hierarchy (`EXT:/src/nvidia/src/kernel/gpu/mmu/arch/blackwell/kern_gmmu_fmt_gb10x.c:51-61` -> `EXT:/src/nvidia/src/kernel/gpu/mmu/arch/hopper/kern_gmmu_fmt_gh10x.c:53-118`)**:
  `kgmmuFmtInitLevels_GB10X` delegates to `kgmmuFmtInitLevels_GH10X` (setting `pLevels[2].bPageTable = NV_TRUE` in format, though `GB20B` disables 256 GiB leaf pages in `g_kern_gmmu_nvoc.c:315-321`). Note terminology alignment: RM counts 5 PDE levels (`PD4..PD0`) + leaf `PT`, while `nvidia-uvm` (`uvm_blackwell_mmu.c:24-32`) calls the same tree a 6-level depth `0..5` hierarchy:

| RM `pLevels[]` | UVM Depth | VA Bits | Entry Format / Size | Supported Leaf Page Size on `GB20B` |
|---|---|---|---|---|
| `pLevels[0]` (`PD4`) | `0` (`PDE4`) | `VA[56]` | 8B `NV_MMU_VER3_PDE` | — |
| `pLevels[1]` (`PD3`) | `1` (`PDE3`) | `VA[55:47]` | 8B `NV_MMU_VER3_PDE` | — |
| `pLevels[2]` (`PD2`) | `2` (`PDE2`) | `VA[46:38]` | 8B `NV_MMU_VER3_PDE` | 256 GiB **disabled** (`bPageSize256gbSupported=NV_FALSE`) |
| `pLevels[3]` (`PD1`) | `3` (`PDE1`) | `VA[37:29]` | 8B `NV_MMU_VER3_PDE` | **512 MiB** in RM (`bPageSize512mbSupported=NV_TRUE`); **omitted in `nvidia-uvm`** |
| `pLevels[4]` (`PD0`) | `4` (`PDE0`) | `VA[28:21]` | 16B `NV_MMU_VER3_DUAL_PDE` (`numSubLevels=2`) | **2 MiB** (`bPageTable=TRUE`) |
| `pLevels[5]` (`PT_BIG`) | `5` (`PTE_64K`) | `VA[20:16]` | 8B `NV_MMU_VER3_PTE` | **64 KiB** (`defaultBigPageSize=64KB`) |
| `pLevels[6]` (`PT_SMALL`) | `5` (`PTE_4K`) | `VA[20:12]` | 8B `NV_MMU_VER3_PTE` | **4 KiB** |

### 2.2 Bit-Level `NV_MMU_VER3_*` Descriptor & Instance Block Layouts

#### `NV_MMU_VER3_PDE`, `NV_MMU_VER3_DUAL_PDE`, and `NV_MMU_VER3_PTE` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_mmu.h:52-190`)

1. **`NV_MMU_VER3_PDE` (8 bytes)**:
   - `[0:0]` `_VALID` / `_IS_PTE`
   - `[2:1]` `_APERTURE`: `0 = INVALID`, `1 = VIDEO_MEMORY`, `2 = SYSTEM_COHERENT_MEMORY`, `3 = SYSTEM_NON_COHERENT_MEMORY`
   - `[5:3]` `_PCF`: `0 = VALID_CACHED_ATS_ALLOWED` / `INVALID_ATS_ALLOWED`, `1 = VALID_UNCACHED_ATS_ALLOWED` / `SPARSE_ATS_ALLOWED`, `2 = VALID_CACHED_ATS_NOT_ALLOWED` / `INVALID_ATS_NOT_ALLOWED`, `3 = VALID_UNCACHED_ATS_NOT_ALLOWED` / `SPARSE_ATS_NOT_ALLOWED`
   - `[51:12]` `_ADDRESS` (`shift = 12`, 4 KiB-aligned next-level table PA)
2. **`NV_MMU_VER3_DUAL_PDE` (16 bytes)**:
   - **Big sub-level (`64 KiB` `PT_BIG`, low QWORD)**: `[0:0]` `_VALID`, `[2:1]` `_APERTURE_BIG`, `[5:3]` `_PCF_BIG`, `[51:8]` `_ADDRESS_BIG` (`NV_MMU_VER3_DUAL_PDE_ADDRESS_BIG_SHIFT = 8`, 256-byte aligned).
   - **Small sub-level (`4 KiB` `PT_SMALL`, high QWORD)**: `[66:65]` `_APERTURE_SMALL`, `[69:67]` `_PCF_SMALL`, `[115:76]` `_ADDRESS_SMALL` (`NV_MMU_VER3_DUAL_PDE_ADDRESS_SHIFT = 12`, 4 KiB aligned). Note: bit `64` has no `#define` / is unused in `gh100/dev_mmu.h` (`_APERTURE_SMALL` starts at `[66:65]`; `_VALID` is `[0:0]` only).
3. **`NV_MMU_VER3_PTE` (8 bytes)**:
   - `[0:0]` `_VALID` (`0 = FALSE`, `1 = TRUE`)
   - `[2:1]` `_APERTURE`: `0 = VIDEO_MEMORY`, `1 = PEER_MEMORY`, `2 = SYSTEM_COHERENT_MEMORY`, `3 = SYSTEM_NON_COHERENT_MEMORY`
   - `[7:3]` `_PCF` (5 bits):
     - When `VALID=0`: `0 = INVALID`, `1 = SPARSE`, `2 = MAPPING_NOWHERE`, `3 = NO_VALID_4KB_PAGE`
     - When `VALID=1`: encodes `[PRIVILEGE:REGULAR]`, `[RO:RW]`, `[NO_ATOMIC:ATOMIC]`, `[UNCACHED:CACHED]`, `[ACD:ACE]` across `0x00..0x1F` (e.g., `0x00 = REGULAR_RW_ATOMIC_CACHED_ACE`, `0x01 = REGULAR_RW_ATOMIC_UNCACHED_ACE`, `0x02 = PRIVILEGE_RW_ATOMIC_CACHED_ACE`, `0x10 = REGULAR_RW_ATOMIC_CACHED_ACD`, `0x11 = REGULAR_RW_ATOMIC_UNCACHED_ACD`).
   - `[11:8]` `_KIND` (`gb20b/dev_mmu.h:26-49` values `0x0..0xF`)
   - `[51:12]` `_ADDRESS` (`NV_MMU_VER3_PTE_ADDRESS_SHIFT = 12`; **no `comptagline` field** in MMU v3 PTE)
   - `[63:61]` `_PEER_ID` (`0..7`)

#### Instance Block GMMU PDB & ATS Fields (`dev_ram.h`)

- `EXT:/src/common/inc/swref/published/pascal/gp100/dev_ram.h:30-50`:
  - **DW128**: `[1:0]` `NV_RAMIN_PAGE_DIR_BASE_TARGET` (`0 = VID_MEM`, `2 = SYS_MEM_COHERENT`, `3 = SYS_MEM_NONCOHERENT`), `[2]` `_VOL`, `[4]` `_FAULT_REPLAY_TEX`, `[5]` `_FAULT_REPLAY_GCC`, `[31:12]` `_LO`
  - **DW129**: `[31:0]` `NV_RAMIN_PAGE_DIR_BASE_HI`
- `EXT:/src/common/inc/swref/published/volta/gv100/dev_ram.h:29-32`:
  - **DW135**: `[19:0]` `NV_RAMIN_PASID` (`(135*32+(20-1)):(135*32+0)`), `[31]` `NV_RAMIN_ENABLE_ATS`

> **Critical constraint**: Instance block physical addresses MUST fit within **40 bits** (`< 1 TiB`), enforced during Stage 1 probe by `gpuarchGetDmaAddrWidth_GB10B` (`40`).

### 2.3 TLB Invalidation MMIO & Sequence

- **Registers (`EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:327-403`)**:
  - `NV_VIRTUAL_FUNCTION_PRIV_MMU_INVALIDATE_PDB` = `0x000030A0`: `_APERTURE` `[1:1]` (`0 = VID_MEM`, `1 = SYS_MEM`), `_ADDR` `[31:4]` (alignment shift `12`).
  - `NV_VIRTUAL_FUNCTION_PRIV_MMU_INVALIDATE_UPPER_PDB` = `0x000030A4`: `_ADDR` `[19:0]`.
  - `NV_VIRTUAL_FUNCTION_PRIV_MMU_INVALIDATE` = `0x000030B0`: `_ALL_VA` `[0]`, `_ALL_PDB` `[1]`, `_HUBTLB_ONLY` `[2]`, `_REPLAY` `[5:3]` (`0 = NONE .. 5 = CANCEL_VA_GLOBAL`), `_SYS_MEMBAR` `[6]`, `_ACK` `[8:7]` (`0 = NONE_REQUIRED`, `1 = GLOBALLY`, `2 = INTRANODE`), `_CANCEL_CLIENT_ID` `[14:9]`, mode-dependent aliased fields at `[19:15]` (`NV_VIRTUAL_FUNCTION_PRIV_MMU_INVALIDATE_CANCEL_GPC_ID` `[19:15]` for cancel operations vs `NV_VIRTUAL_FUNCTION_PRIV_MMU_INVALIDATE_INVAL_SCOPE` `[16:15]` `0 = ALL_TLBS`, `1 = LINK_TLBS`, `2 = NON_LINK_TLBS` for TLB invalidations; `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:363-364`); `_CANCEL_CLIENT_TYPE` `[20]` (`0 = GPC`, `1 = HUB`), `_USE_PASID` `[21]`, `_USE_SIZE` `[22]`, `_PROP_FLUSH` `[23]`, `_CACHE_LEVEL` `[26:24]` (`0 = ALL .. 7 = UP_TO_PDE5` or cancel types), `_SKIPPED` `[30]`, `_TRIGGER` `[31]`.
- **Sequence (`EXT:/src/nvidia/src/kernel/gpu/mmu/arch/blackwell/kern_gmmu_gb100.c:40-62`, `EXT:/src/nvidia/src/kernel/gpu/mmu/arch/turing/kern_gmmu_tu102.c:50-154`)**:
  1. `kgmmuSetPdbToInvalidate_TU102` writes `0x30A0` / `0x30A4` (if not `_ALL_PDB`).
  2. `kgmmuCommitTlbInvalidate_GB100` writes `0x30B0` with `_TRIGGER = 1`.
  3. `kgmmuCheckPendingInvalidates_TU102` polls `0x30B0` until `_TRIGGER == 0`.

### 2.4 MMU Fault Buffer MMIO & 32-Byte `NVC369_BUF_ENTRY` Packet

- **MMIO Ring Registers (`EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:146-326`, `i = 0` non-replayable, `i = 1` replayable)**:
  - `LO(i)` = `0x3000 + i*32` (`_ADDR_MODE[0]`, `_PHYS_APERTURE[2:1]`, `_PHYS_VOL[3]`, `_ADDR[31:12]`)
  - `HI(i)` = `0x3004 + i*32`
  - `GET(i)` = `0x3008 + i*32` (`_PTR[19:0]`, `_GETPTR_CORRUPTED[30]`, `_OVERFLOW[31]`)
  - `PUT(i)` = `0x300C + i*32`
  - `SIZE(i)` = `0x3010 + i*32` (`_VAL[19:0]`, `_OVERFLOW_INTR[29]`, `_SET_DEFAULT[30]`, `_ENABLE[31]`)

- **32-byte `NVC369_BUF_ENTRY` (`EXT:/src/common/sdk/nvidia/inc/class/clc369.h:31-71`; `NV_PFAULT_MMU_ENG_ID_GRAPHICS` & `NV_PFAULT_FAULT_TYPE_*` in `EXT:/src/common/inc/swref/published/blackwell/gb202/dev_fault.h:27-350`)**:

| DWord | Bit Range | Field / Decoding |
|---|---|---|
| `DW0` | `[9:8]`, `[31:12]` | `_INST_APERTURE` (`0=VID_MEM, 2=SYS_MEM_COHERENT, 3=SYS_MEM_NONCOHERENT`), `_INST_LO` |
| `DW1` | `[31:0]` | `_INST_HI` |
| `DW2` | `[1:0]`, `[31:12]` | `_ADDR_PHYS_APERTURE`, `_ADDR_LO` |
| `DW3` | `[31:0]` | `_ADDR_HI` (57-bit sign extension on AArch64 — sign-extending from bit 56 / `VA[56]` into bits `[63:57]` via `((NvS64)va << (64 - 57)) >> (64 - 57)` in `kgmmuSignExtendFaultAddress_GH100` at `EXT:/src/nvidia/src/kernel/gpu/mmu/arch/hopper/kern_gmmu_gh100.c:938-971`, specifically `:956-957`) |
| `DW4..5` | `[31:0]` each | `_TIMESTAMP_LO`, `_TIMESTAMP_HI` |
| `DW6` | `[8:0]` | `_ENGINE_ID` (`gb202/dev_fault.h:28-274`: `GRAPHICS=384`, `DISPLAY=1`, `GSP=2`, `CE0..CE19=65..84`, `BAR1=256..319`, `BAR2=320..383`) |
| `DW7` | `[4:0]` | `_FAULT_TYPE` (`gb202/dev_fault.h:275-290`: `0x0=PDE`, `0x1=PDE_SIZE`, `0x2=PTE`, `0x3=VA_LIMIT_VIOLATION`, `0x4=UNBOUND_INST_BLOCK`, `0x5=PRIV_VIOLATION`, `0x6=RO_VIOLATION`, `0x7=WO_VIOLATION`, `0x8=PITCH_MASK_VIOLATION`, `0x9=WORK_CREATION`, `0xA=UNSUPPORTED_APERTURE`, `0xB=CC_VIOLATION`, `0xC=UNSUPPORTED_KIND`, `0xD=REGION_VIOLATION`, `0xE=POISONED`, `0xF=ATOMIC_VIOLATION`) |
| `DW7` | `[7]`, `[14:8]` | `_REPLAYABLE_FAULT`, `_CLIENT` |
| `DW7` | `[19:16]` | `_ACCESS_TYPE` (`gb202/dev_fault.h:334-347`: `0=READ`, `1=WRITE`, `2=ATOMIC_STRONG`, `3=PREFETCH`, `4=ATOMIC_WEAK`, `8..B=PHYS_*`) |
| `DW7` | `[20]`, `[28:24]`, `[29]`, `[30]`, `[31]` | `_MMU_CLIENT_TYPE` (`0=GPC`, `1=HUB`), `_GPC_ID`, `_PROTECTED_MODE`, `_REPLAYABLE_FAULT_EN`, `_VALID` |

---

## 3. Full `nvidia-uvm.ko` Architecture for `GB20B`

### 3.1 Char Device, `mmap`, CPU Faults, & IOCTLs (`KO:/nvidia-uvm/uvm.c`, `uvm_ioctl.h`)

- **Init**: `uvm_init()` (`KO:/nvidia-uvm/uvm.c:1165-1207`) invokes `uvm_global_init()` (`:1171`), `uvm_chardev_create()` (`:1134-1157`: `alloc_chrdev_region(..., NVIDIA_UVM_NUM_MINOR_DEVICES, NVIDIA_UVM_DEVICE_NAME)` + `cdev_add(&g_uvm_cdev, uvm_dev, 1)` with `&uvm_fops`), and `uvm_tools_init(g_uvm_base_dev)` (`:1186`).
- **`uvm_fops` (`KO:/nvidia-uvm/uvm.c:1076-1086`)**:
  - `.open = uvm_open_entry` (`:181-184`; calls `uvm_open` at `:144-179`, which allocates a per-`struct file` `address_space` on `filp->f_mapping` at `:175-179` so `unmap_mapping_range` stays process-isolated)
  - `.release = uvm_release_entry` (`:279-282`; calls `uvm_release` ending at `:277`)
  - `.mmap = uvm_mmap_entry` (`uvm_mmap()` at `:759-913` enforces `vma->vm_start == vma->vm_pgoff << PAGE_SHIFT` and `VM_SHARED | VM_READ | VM_WRITE`, sets `VM_MIXEDMAP | VM_DONTEXPAND | VM_DONTCOPY`, and attaches `uvm_vm_ops_managed` -> `uvm_vm_fault` -> `uvm_va_space_cpu_fault_managed` at `:558-562`, or handles `SEMAPHORE_POOL` / `DEVICE_P2P` ranges)
  - `.unlocked_ioctl = uvm_unlocked_ioctl_entry` (takes read lock `&g_uvm_global.pm.lock` via `uvm_down_read_trylock` at `:1055-1069` before dispatching `uvm_ioctl`)
- **IOCTL dispatch (`KO:/nvidia-uvm/uvm_linux_ioctl.h:32-40`, `KO:/nvidia-uvm/uvm_ioctl.h:40`; `uvm_ioctl` at `KO:/nvidia-uvm/uvm.c:996-1053`);** `UVM_IOCTL_BASE(i)` maps to plain integer `i` on Linux, while `UVM_INITIALIZE` / `UVM_DEINITIALIZE` use explicit `0x30000001` / `0x30000002` constants:
  - Lifecycle: `UVM_INITIALIZE` (`0x30000001` = `805306369`, `KO:/nvidia-uvm/uvm_linux_ioctl.h:32`, allocates `uvm_va_space_t` as `UVM_FD_VA_SPACE`), `UVM_DEINITIALIZE` (`0x30000002`, `KO:/nvidia-uvm/uvm_linux_ioctl.h:40`, no-op `return 0`, `uvm.c:1000-1001`), `UVM_MM_INITIALIZE` (`75`, `UVM_FD_MM`, `uvm_ioctl.h:1087`).
  - GPU / Channel registration: `UVM_REGISTER_GPU` (`37`), `UVM_UNREGISTER_GPU` (`38`), `UVM_REGISTER_GPU_VASPACE` (`25`), `UVM_UNREGISTER_GPU_VASPACE` (`26`), `UVM_REGISTER_CHANNEL` (`27`), `UVM_UNREGISTER_CHANNEL` (`28`).
  - Memory / External VA ranges: `UVM_PAGEABLE_MEM_ACCESS` (`39`), `UVM_MIGRATE` (`51`), `UVM_MAP_EXTERNAL_ALLOCATION` (`33`), `UVM_CREATE_EXTERNAL_RANGE` (`73`), `UVM_ALLOC_SEMAPHORE_POOL` (`68`), `UVM_ALLOC_DEVICE_P2P` (`78`), `UVM_DISCARD` (`80`), falling through to `uvm_test_ioctl()` (`:1052`).

### 3.2 `GB20B` HAL Selection & Full Inheritance Table (`KO:/nvidia-uvm/uvm_hal.c`)

`uvm_hal_init_gpu()` (`KO:/nvidia-uvm/uvm_hal.c:830-905`; `arch_table`/`chip_table` lookup at `:855-870`) resolves `arch_table` by architecture and then overlays `chip_table` by `gpu_info->gpuArch | gpu_info->gpuImplementation`:

| Subsystem Table | `KO:/nvidia-uvm/uvm_hal.c` Lines | Resolved Inheritance & Key Functions for `GB20B` |
|---|---|---|
| `arch_table` (`GB100`, `GB200`) | `403-419` | `GB200` (`412-419`, parent `GB100`) sets `.mmu_mode_hal = uvm_hal_mmu_mode_hopper` (*"GB20x MMU behaves as Hopper MMU, so it inherits from Hopper's MMU, not from GB10x"*). Inherits from `GB100` (`403-410`, parent `GH100`): `.init_properties = uvm_hal_blackwell_arch_init_properties`, `.mmu_client_id_to_utlb_id = uvm_hal_blackwell_mmu_client_id_to_utlb_id`, and `enable/disable_prefetch_faults = uvm_hal_pascal_mmu_*` via `GH100`->`GP100`. |
| `chip_table` (`GB200 \| GB20B`) | `430-446` (`440-445`) | Matches `NV2080_CTRL_MC_ARCH_INFO_ARCHITECTURE_GB200 \| NV2080_CTRL_MC_ARCH_INFO_IMPLEMENTATION_GB20B` (parent `GB200`) and **overrides `.mmu_mode_hal = uvm_hal_mmu_mode_blackwell_integrated`** (`444`). (`GB100 \| GB10B` at `433-438` also selects `uvm_hal_mmu_mode_blackwell_integrated`.) |
| `ce_table` | `103-182` | `BLACKWELL_DMA_COPY_B` -> `BLACKWELL_DMA_COPY_A` (`{}`) -> `HOPPER_DMA_COPY_A` (`154-170`, `uvm_hal_hopper_ce_*`) -> `AMPERE_DMA_COPY_B` (`143-151`, `uvm_hal_ampere_ce_plc_mode_c7b5`) -> `AMPERE_DMA_COPY_A` (`uvm_hal_ampere_ce_phys_mode`). |
| `host_table` | `185-330` | `BLACKWELL_CHANNEL_GPFIFO_B` (`324-329`: `.access_counter_query_clear_op = uvm_hal_blackwell_access_counter_query_clear_op_gb20x`) -> `BLACKWELL_CHANNEL_GPFIFO_A` (`311-322`: `uvm_hal_blackwell_host_tlb_invalidate_{all,va,phys,test}`, `tlb_flush_prefetch`, `l2_invalidate`) -> `HOPPER_CHANNEL_GPFIFO_A` (`294-308`: semaphore, `cancel_faults_va`, `set_gpfifo_entry`, `set_gpfifo_pushbuffer_segment_base`) -> `AMPERE` (`clear_faulted_channel_*`) -> `TURING` (`access_counter_clear_*`) -> `VOLTA` (`replay_faults`, `write_gpu_put`) -> `PASCAL`/`MAXWELL` (`wait_for_idle`, `membar_sys`, `membar_gpu`). |
| `fault_buffer_table` | `448-547` | `GB200` -> `GB100` (`uvm_hal_blackwell_fault_buffer_get_fault_type`, `get_mmu_engine_type`) -> `GH100` (`get_ve_id`) -> `AD100` -> `GA100` -> `TU100` (`disable_replayable_faults`, `clear_replayable_faults`) -> `GV100` (`read_put`/`get`, `write_get`, `parse_*_entry`) -> `GP100` (`enable_replayable_faults`, `entry_is_valid`, `entry_clear_valid`, `entry_size`). |
| `access_counter_buffer_table` | `549-616` | `GB200` -> `GB100` -> `GH100` -> `TU100` (`uvm_hal_turing_*`, `clc365.h` / `NVC365_NOTIFY_BUF_SIZE` in `KO:/nvidia-uvm/uvm_turing_access_counter_buffer.c:30-203`). |
| `sec2_table` | `618-680` | `GB200` -> `GB100` -> `GH100` (`KO:/nvidia-uvm/uvm_hopper_sec2.c:1-218`: `init`, `semaphore_release`, `semaphore_timestamp_unsupported`, `decrypt` via `CBA2`). |

### 3.3 Integrated Blackwell UVM Specifics (`uvm_blackwell*.c`, `hwref/blackwell/gb100/dev_fault.h`)

- **Properties (`KO:/nvidia-uvm/uvm_blackwell.c:30-157`, `157` lines total)**:
  - `GB200 | GB20B` (`:153-156`): sets `parent_gpu->is_integrated_gpu = true` while leaving `sticky_l2_coherent_cache_lines = false`. Contrast `GB100 | GB10B` (`:144-152`), which sets `is_integrated_gpu = true` (`:147`) and `sticky_l2_coherent_cache_lines = true` (`:151`) for Bug 4577236 (cross-context L2 coherent cache line interference, documented at `KO:/nvidia-uvm/uvm_gpu.h:1128-1142` as fixed on `GB20B`/`GB20C`).
  - `uvm_hal_blackwell_arch_init_properties` (`:30-157`) also sets `ce_phys_vidmem_write_supported = true` (`:61`), `ats.no_ats_range_required = true` (`:100`), `dma_map_invalidation` (`:113-138`: `FLUSH` if `non_pasid_ats_enabled`, `FULL` if `ats.enabled && PAGE_SIZE == 64K`, else `NONE` for 4K), and `conf_computing.per_channel_key_rotation = true` (`:140`).
- **UVM Page Size Restriction (`KO:/nvidia-uvm/uvm_blackwell_mmu.c:24-126`)**:
  - `page_table_depth_blackwell` (`:24-32`) defines the 6-level tree (`PDE4` -> `PDE3` -> `PDE2` -> `PDE1` -> `PDE0` -> `PTE_64K`/`PTE_4K`).
  - `uvm_hal_mmu_mode_blackwell` (`:58-66,88-106`) supports `256G | 512M | 2M | 64K | 4K`.
  - **`uvm_hal_mmu_mode_blackwell_integrated` (`:108-126`)** restricts `page_sizes = page_sizes_blackwell_integrated` to **`UVM_PAGE_SIZE_2M | UVM_PAGE_SIZE_64K | UVM_PAGE_SIZE_4K`**, dropping both `256G` and `512M`.
  - **RM vs UVM Contrast**: Hardware/RM GMMU reports `bPageSize512mbSupported = NV_TRUE` (`g_kern_gmmu_nvoc.c:306`), whereas `nvidia-uvm` (`uvm_blackwell_mmu.c:108-126`) deliberately omits `512M` from UVM-managed mappings on `GB20B`, keeping UVM PTE leaves at `2M | 64K | 4K` using `make_pte_hopper` / `make_pde_hopper` and `SYS_MEM_COHERENT` (`NV_MMU_VER3_PTE_APERTURE_SYSTEM_COHERENT_MEMORY`).
- **Host L2 Flush & Access Counter Clear (`KO:/nvidia-uvm/uvm_blackwell_host.c:342-382`)**:
  - `uvm_hal_blackwell_host_l2_invalidate()` (`:350-382`): when `gpu->parent->is_integrated_gpu` (`GB20B`), asserts `aperture == UVM_APERTURE_SYS` and emits `MEMBAR_SYS` -> `C96F` `MEM_OP_D` (`OPERATION = L2_FLUSH_DIRTY`) -> `MEM_OP_D` (`OPERATION = L2_SYSMEM_NCOH_INVALIDATE`) -> `MEMBAR_SYS`. (Discrete `!is_integrated_gpu` delegates to `uvm_hal_ampere_host_l2_invalidate()`.)
  - `uvm_hal_blackwell_access_counter_query_clear_op_gb20x()` (`:342-348`) unconditionally returns `UVM_ACCESS_COUNTER_CLEAR_OP_TARGETED` (unlike `gb100`, which falls back to `_ALL` when `accessCntrBufferCount > 1 && (entry->tag & 0x1) == 1`).
- **Fault Buffer Decoding (`KO:/nvidia-uvm/uvm_blackwell_fault_buffer.c:32-122`, `.h:31-90`, `KO:/nvidia-uvm/hwref/blackwell/gb100/dev_fault.h:269-416`)**:
  - `uvm_hal_blackwell_fault_buffer_get_fault_type()` (`:34-77`) decodes `NV_PFAULT_FAULT_TYPE_*`; compression failure faults are deprecated on Blackwell (`:32-33`, omitted from `dev_fault.h` where `0x0b = CC_VIOLATION` and `0x0c = UNSUPPORTED_KIND`).
  - `uvm_hal_blackwell_fault_buffer_get_mmu_engine_type()` (`:95-122`) decodes `HUB_HSCE0..7`, `CE0..3`, `ESC0..11`, `HOST0..44`, and GPC uTLBs up to 10 TPCs/GPC (`UVM_BLACKWELL_GPC_UTLB_COUNT = 21`: `RGG = 0` + `LTP0..19`, `.h:59-90`). Note `KO:/nvidia-uvm/hwref/blackwell/` contains only `gb100/dev_fault.h`.

### 3.4 ATS/PASID, Why `uvm_disable_hmm=Y`, VA Spaces/Blocks, ISR, & Channel Pools

1. **ATS / PASID (`KO:/nvidia-uvm/uvm_ats.c`, `uvm_ats_sva.c`, `uvm_ats_faults.c`)**:
   - `uvm_ats.c:29-43`: `uvm_ats_mode` defaults to `1`; `g_uvm_global.ats.enabled = uvm_ats_mode && g_uvm_global.ats.supported && UVM_ATS_SUPPORTED() && uvm_va_space_mm_enabled_system()`, fed by `platform_info->atsSupported = nv_ats_supported` (`KO:/nvidia/nv_uvm_interface.c:210`).
   - `uvm_ats_sva.c:323-414`: `uvm_ats_sva_bind_gpu()` calls Linux `iommu_sva_bind_device(&pci_dev->dev, mm)`; `uvm_ats_sva_register_gpu_va_space()` calls `iommu_sva_get_pasid()` -> `gpu_va_space->ats.pasid`. When `UVM_ATS_SMMU_WAR_REQUIRED()` holds, `uvm_ats_smmu_war_init()` / `uvm_ats_smmu_invalidate_tlbs()` (`:151-306`) issues `SMMU_CMDQV` invalidations for missing SMMU TLBI on RO->RW upgrades.
   - `uvm_ats_faults.c:140-154,212-213,506-683`: `ats_batch_select_residency()` pins `residency = gpu->parent->closest_cpu_numa_node` and `ats_context->residency_id = UVM_ID_CPU` whenever `gpu->parent->is_integrated_gpu || cdmm_enabled`. `uvm_ats_service_faults()` calls `uvm_migrate_pageable(..., ALLOW_SPECIAL)`, performs 4K GPU TLB invalidation (`:564-566`), and `uvm_ats_invalidate_tlbs()` pushes invalidates over `UVM_CHANNEL_TYPE_MEMOPS`.
2. **Why `uvm_disable_hmm=Y` on `spark` (`KO:/nvidia-uvm/uvm_hmm.c:28-50,141-166`)**:
   - Under `#ifndef NVCPU_X86_64`, `uvm_hmm.c:28-49` hard-defaults `static bool uvm_disable_hmm = true;` (`TODO: Bug 4103580` noting HMM is broken on `aarch64`).
   - Additionally, `uvm_hmm_is_enabled_system_wide()` (`:141-159`) returns `false` if **any** of `uvm_disable_hmm` (`:145`), `g_uvm_global.ats.enabled` (`:148`), `g_uvm_global.conf_computing_enabled` (`:155`), or `!uvm_va_space_mm_enabled_system()` (`:158`) is true — and `GB20B` has `gpu->mem_info.size == 0` (no device-private VRAM for HMM migration).
3. **VA Spaces, Ranges & 2 MiB VA Blocks (`uvm_va_space.h/.c`, `uvm_va_block.h`, `uvm_va_block_types.h`)**:
   - `KO:/nvidia-uvm/uvm_va_space.c:816-825`: `uvm_va_space_register_gpu()` enforces a **single-iGPU limit** (`if (gpu->parent->is_integrated_gpu)` and `gpu_count > 0` -> `NV_ERR_INVALID_DEVICE`, `TODO: Bug 5003533`) and asserts `UVM_ASSERT(gpu->mem_info.size == 0)` (`:823`). `uvm_va_space_register_gpu_va_space()` (`:1661-1733`) invokes `uvm_ats_register_gpu_va_space()` (`:1693`) and `uvm_gpu_va_space_set_page_dir()` (`:1700`).
   - `KO:/nvidia-uvm/uvm_va_block_types.h:42-53`, `uvm_va_block.h:48-456`: `UVM_VA_BLOCK_BITS = 21` (`UVM_VA_BLOCK_SIZE = 2 MiB`, matching one `PDE0`), holding per-GPU `uvm_va_block_gpu_state_t` (`resident`, `evicted`, `page_table_range_{2m,big,4k}`, `pte_is_2m`, `big_ptes[]`, `pte_bits[]`, `egm_pages`) and `uvm_va_block_t::cpu.ever_mapped` (triggering `pre_populate_gpu_pde1` on ATS, `uvm_va_block.h:409-412`).
4. **ISR & Bottom Halves (`KO:/nvidia-uvm/uvm_gpu_isr.h:32-128`, `uvm_gpu_isr.c:218-878`)**:
   - `uvm_parent_gpu_init_isr()` (`:353-455`) creates per-GPU `nv_kthread_q` queues (`"UVM GPU%u BH"` and `"UVM GPU%u KC"` `kill_channel_q` pinned to `closest_cpu_numa_node`), fault buffers, and access counters.
   - `uvm_isr_top_half()` (`:218-280`) disables replayable fault and access-counter interrupts (`disable_intr_ref_count`) in top-half to prevent Turing+ pulse-interrupt storms; `uvm_parent_gpu_replayable_faults_isr_unlock()` (`:760-825`) and `uvm_access_counters_isr_unlock()` (`:856-878`) re-enable and update `GET` inside `interrupts_lock`.
5. **Channel Pools (`KO:/nvidia-uvm/uvm_channel.h:49-482`, `uvm_channel.c:3112-3157,3873-3915`)**:
   - `uvm_channel_type_t`: CE-backed `CPU_TO_GPU`, `GPU_TO_CPU`, `GPU_INTERNAL`, `MEMOPS`, `GPU_TO_GPU`; non-CE `SEC2`; CC `WLC` / `LCIC` (`UVM_CHANNEL_NUM_GPFIFO_ENTRIES_DEFAULT = 1024`).
   - `uvm_channel_manager_create()` (`:3873-3915`) queries `nvUvmInterfaceQueryCopyEnginesCaps` and selects CEs via `pick_ces()` (`:3112-3127`, priority `CPU_TO_GPU`, `GPU_TO_CPU`, `GPU_INTERNAL`, `GPU_TO_GPU`, `MEMOPS`) or `pick_ces_conf_computing()` (`:3129-3157`).

### 3.5 `nvidia.ko` <-> `nvidia-uvm.ko` Bridge & `STOP_CHANNEL` Timeout Root Cause

- **Bridge path**: `KO:/common/inc/nv_uvm_interface.h` -> `KO:/nvidia/nv_uvm_interface.c` (`EXPORT_SYMBOL(nvUvmInterface*)` wrappers allocating/freeing `nvidia_stack_t *sp`) -> `EXT:/src/nvidia/arch/nvalloc/unix/src/rm-gpu-ops.c` (`NV_ENTER_RM_RUNTIME` / `NV_EXIT_RM_RUNTIME`) -> `EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c` (`nvGpuOps*`).
- **Reverse callbacks**: `nvUvmInterfaceRegisterUvmCallbacks` (`KO:/nvidia/nv_uvm_interface.c:1051-1075`) registers `struct UvmOpsUvmEvents` (`startDevice`, `stopDevice`, `isrTopHalf`, `suspend`, `resume`, `drainP2P`, `resumeP2P`), invoked locklessly in top-half by `nv_uvm_event_interrupt()` (`:1194-1222`).
- **Key `EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c` ops**:
  - `nvGpuOpsGetGpuInfo` (`:7540-7789`), `nvGpuOpsAddressSpaceCreate` (`:2509-2595`, allocates `FERMI_VASPACE_A` with `NV_VASPACE_ALLOCATION_FLAGS_SHARED_MANAGEMENT | ENABLE_NVLINK_ATS` at `:2545-2548`), `nvGpuOpsInitFaultInfo` (`:9174-9349`, registers non-replayable shadow buffer via `NVC369_CTRL_CMD_MMU_FAULT_BUFFER_REGISTER_NON_REPLAY_BUF` at `:9248-9262`), `nvGpuOpsInitAccessCntrInfo` (`:9351-9434`), `nvGpuOpsGetPmaObject` (`:11022-11087`), `nvGpuOpsGetP2PCaps` (`:3142-3270`).

#### Exact Root Cause of `NVA06F_CTRL_CMD_STOP_CHANNEL` Timeout (`nv_gpu_ops.c:10961`)

1. `nvGpuOpsStopChannel()` (`EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:10920-10992`) acquires RM locks, validates the channel resource ref, sets `stopChannelParams.bImmediate = bImmediate`, and at **`nv_gpu_ops.c:10961-10967`** executes `NV_ASSERT_OK(pRmApi->Control(pRmApi, ..., NVA06F_CTRL_CMD_STOP_CHANNEL, &stopChannelParams, sizeof(stopChannelParams)))`.
2. That control routes to `kchannelCtrlCmdStopChannel_IMPL()` (`EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:1960-1995`), where on GSP-RM platforms (`if (IS_VIRTUAL(pGpu) || IS_GSP_CLIENT(pGpu))` at **`kernel_channel.c:1971`**) CPU-RM issues a synchronous `NV_RM_RPC_CONTROL(..., NVA06F_CTRL_CMD_STOP_CHANNEL, ...)` (`:1973-1979`) to GSP-RM.
3. If GSP-RM runlist preemption or engine channel drain stalls (e.g., a wedged compute/CE channel or unacknowledged fault state), the synchronous RPC hits `NV_ERR_TIMEOUT` (`0x00000065`) and triggers the `nvAssertOkFailedNoLog` assertion at `nv_gpu_ops.c:10961` seen in `spark` `dmesg`.

---

## 4. `nvidia-peermem.ko` & GPUDirect RDMA PeerDirect

### 4.1 PeerDirect Registration & 64 KiB `nv-p2p` Constraint

- **Build gate (`MLNX_OFED_KERNEL` at `KO:/nvidia-peermem/nvidia-peermem.Kbuild:43-57`; `NV_CONFTEST_GENERIC_COMPILE_TESTS += ib_peer_memory_symbols` at `KO:/nvidia-peermem/nvidia-peermem.Kbuild:67`):** `KO:/nvidia-peermem/nvidia-peermem.c:643` guards init on `#if defined (NV_MLNX_IB_PEER_MEM_SYMBOLS_PRESENT)` (`ib_register_peer_memory_client` / `peer_mem.h`).
- **Registration (`KO:/nvidia-peermem/nvidia-peermem.c:56-70,544-682`)**:
  - `nv_mem_client_init()` (`:641-682`) reads `peerdirect_support` (`0` default -> sets `PEER_MEM_INVALIDATE_UNMAPS`) and `persistent_api_support` (`1` default -> registers only `nv_mem_client_nc` named `"nv_mem"` with `NULL` invalidate callback using `nvidia_p2p_get_pages_persistent` / `put_pages_persistent`; `0` registers both legacy `"nv_mem"` and `"nv_mem_nc"`).
- **64 KiB page requirement (`KO:/nvidia-peermem/nvidia-peermem.c:88-89,211-212,246-288,312-316`)**:
  - Hardcodes `GPU_PAGE_SHIFT 16` (`GPU_PAGE_SIZE = 64 KiB`, `:88-89`), aligns `[addr, addr+size)` to 64 KiB in `nv_mem_acquire` (`:211-212`) and `nv_mem_acquire_nc` (`:246-288`, calling `nvidia_p2p_get_pages_persistent` at `:265-267`), and `nv_dma_map()` rejects any page table where `page_size != NVIDIA_P2P_PAGE_SIZE_64KB` with `-EINVAL` (`:312-316`).
  - `KO:/nvidia/nv-p2p.c:388-683` (`nv_p2p_get_pages`) aligns to `NVRM_P2P_PAGESIZE_BIG_64K` and calls `rm_p2p_get_pages_persistent()` / `rm_p2p_get_pages()` (`EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:4577-4705`).

### 4.2 Why `nvidia-peermem.ko` is Unsupported on `GB20B` & What `mlx5_ib` Uses Instead

1. **CDMM exclusion (`KO:/nvidia-peermem/nv-p2p.h:160-165,208-218`)**: Documents explicitly that `nvidia_p2p_get_pages*` *"only supports pinned, GPU-resident memory, such as that provided by cudaMalloc(). This API does not support Coherent Driver-based Memory Management (CDMM) mode."*
2. **Coherent OS-managed exclusion (`EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:4663-4675`)**: `rm_p2p_get_pages()` returns `NV_ERR_NOT_SUPPORTED` (`-ENOTSUPP`) when `nv->coherent && !nv->mem_has_struct_page`.
3. **No BAR1 / Zero-FB (`EXT:/src/nvidia/src/kernel/gpu/bus/p2p.c:1374-1425`)**: `RmP2PGetPagesPersistent()` requires `pMemoryManager->hThirdPartyP2P != NV01_NULL_OBJECT` and rejects `bForcePcie` if `!PDB_PROP_GPU_COHERENT_CPU_MAPPING || pKernelBus->bBar1Disabled`, while `_rmP2PGetPages` maps vidmem through static BAR1 (`kbusMapFbAperture_HAL` at `EXT:/src/nvidia/src/kernel/gpu/bus/p2p.c:212-225`). On `GB20B` (`PDB_PROP_GPU_ZERO_FB = TRUE`, `000f:01:00.0` exposes only 64 MiB `BAR 0` and zero BAR1/vidmem aperture), `nvidia-peermem.ko` has no vidmem/BAR1 pages to pin.
4. **Architectural alternative used by `mlx5_ib` RDMA on GB10**: Because all GPU-accessible buffers live in normal `struct page`-backed coherent LPDDR5x host RAM (`127.9 GiB` sysmem) and `nvidia-peermem` / `nv-p2p` does not support `GB20B` Zero-FB / CDMM memory, ConnectX / `mlx5_ib` falls back to standard Linux InfiniBand RDMA core sysmem registration (`ib_umem_get` — standard Linux IB core behavior, not an NVIDIA driver symbol) to map and DMA GPU buffers directly as host/DMA-BUF sysmem without `nvidia-peermem.ko`.

---

## 5. Live `spark` Grounding & Omega Troubleshooting Playbook

### 5.1 Current `window0` Boot vs Survey 2 (`nvidia.ko`-Loaded) Telemetry

| Observation Axis | Current `window0` State (Explorer 1 & 2, 2026-11-28 11:30 CST) | Previously Captured `nvidia.ko`-Loaded State (Survey 2) |
|---|---|---|
| Kernel & Cmdline | `Linux spark-b87b 7.0.0-1019-nvidia aarch64`; `init_on_alloc=0 iommu.passthrough=0 initcall_blacklist=tegra234_cbb_init pci=pcie_bus_safe` | Same kernel (`7.0.0-1019-nvidia`) & cmdline (`iommu.passthrough=0`, `Default domain type: Translated`) |
| NVIDIA Kernel Modules | **Unloaded / blacklisted** by `/etc/modprobe.d/zz-window0-blacklist-nvidia.conf` (`install nvidia /bin/false`, `nvidia_uvm`, `nvidia_drm`, `nvidia_modeset`, `nouveau`); only built-in `/sys/module/nvidia-ffa-ec` present | `nvidia.ko` (`14,688,256 B`) + `nvidia_uvm.ko` (`1,912,832 B`) loaded; `nvidia_modeset`, `nvidia_drm`, `nvidia_peermem` unloaded |
| PCI Device `000f:01:00.0` | `[10de:2e12]` rev `a1`, `BAR 0` `[0x24000000-0x27ffffff 64bit pref] [size=64M]`, `BusMaster-`, no driver bound, `dma_mask_bits = 32` | Bound to `nvidia`, IRQ `341` (`MSI-X`), `DMA Size: 41 bits` (`DMA Mask: 0x1ffffffffff`) in `/proc/driver/nvidia/gpus/000f:01:00.0/information`, `dmesg`: `Using 40-bit DMA addresses` |
| `/sys/module/nvidia_uvm/parameters/*` | Unreadable (`NO_DEV_NVIDIA_OR_DRIVER`); defaults verified in `KO:` (`uvm_ats_mode=1`, `uvm_disable_hmm=true`) | Live values read: `uvm_ats_mode=1`, `uvm_disable_hmm=Y`, `uvm_enable_va_space_mm=1`, `uvm_downgrade_force_membar_sys=1`, `uvm_page_table_location=(null)`, `uvm_global_oversubscription=1`, `uvm_fault_force_sysmem=0`, `uvm_peer_copy=phys` |
| Fault / OOM Telemetry | N/A (driver unloaded) | `dmesg`: `NV_ERR_TIMEOUT (0x65)` on `NVA06F_CTRL_CMD_STOP_CHANNEL` @ `nv_gpu_ops.c:10961`; `NV_ERR_NO_MEMORY (0x51)` from `_memdescAllocInternal` @ `mem_desc.c:1359` |
| IOMMU Group 20 & `arm-smmu-v3` | `000f:01:00.0` in `/sys/kernel/iommu_groups/20` (`type=DMA`); reserved regions `0x08000000-0x080fffff` (`msi`), `0xa1600000-0xb97fffff` (`direct`), `0x280000000-0x302ffffff` (`direct`); `arm-smmu-v3.2.auto: no priq irq - PRI will be broken` | Same IOMMU group 20 (`000f:00:00.0` root port in group 19) & PCIe `ATS` + `PASID` capabilities enabled |
| Sysmem & RDMA | `MemTotal: 127,598,528 kB` (`127.9G` online, `SwapTotal: 0 kB`); `mlx5_core`, `mlx5_ib`, `ib_core`, `rdma_cm`, `rdma_ucm` loaded | Same `mlx5_ib` / RDMA stack; `nvidia-peermem.ko` (`7.8K`) present on disk, unloaded |

### 5.2 Omega (`OMG:/native/gpu/`) Troubleshooting Playbook

| Failure Symptom / Risk | Verified Root Cause in `580.173.02` | Diagnostic & Fix Checklist for Omega |
|---|---|---|
| **Stale CPU or GPU reads / silent data corruption on sysmem buffers** | `GB20B` GPU L2 is **writeback** (`FB_CACHE_WRITE_MODE_WRITEBACK`, `g_kern_mem_sys_nvoc.c:278`) and `NV_ALLOW_CACHING` allows CPU WB (`nv-linux.h:958`), while `context.om:931` (`attr=0x1A000000`, `COHERENCY_UNCACHED=0`) maps `nvcpumap` on `/dev/nvidiactl` as **`MT_NORMAL_NC`** (`mem.c:1285-1308` -> `nv-mmap.c:699-701` -> `:350`). Mixing CPU `MT_NORMAL` WB with GPU `APERTURE=3` / uncached `PCF`, or using `pgprot_noncached` (`MT_DEVICE_nGnRnE`) on sysmem buffers breaks ordering/alignment. | 1. Never use `MT_DEVICE_nGnRnE` on sysmem (use `MT_NORMAL_NC` per `nv-pgprot.h:69`).<br>2. For shared pushbuffers/rings (`batch.om:29`, `ring.om:22`, `context.om:1219`), keep `attr2=9` (`GPU_CACHEABLE_NO`) + `MEMBAR.SC.SYS` + CPU `DSB SY`.<br>3. For IO-coherent GPU-cached (`attr2=5`, `GPU_CACHEABLE_YES`) surfaces, match `NV_MMU_VER3_PTE_APERTURE=2` + `PCF=ACE/CACHED` (or `NVOS32_ATTR_COHERENCY_WRITE_BACK` if CPU `MT_NORMAL` WB is needed), and exclude ISO scanout (`memmgrIsMemoryIoCoherent_GB20B` -> uncached). |
| **`NV_ERR_NO_MEMORY` (`0x51` / `81`) during `nvalloc_ex` (stage 21)** | `_memdescAllocInternal` (`mem_desc.c:1359`) fails `osAllocPages` or `memdescMapIommu` (`:804,833`) under 40-bit probe DMA mask (`nv_set_dma_address_size` `0xFFFFFFFFFF`, `kern_gpu_arch_gb10b.c:32-42`) or IOMMU group 20 `type=DMA` / contiguous page pressure. `gg.om:47-55` retries `0x51` **only** at stage 35, not stage 21. | 1. Distinguish `nvstage == 21` (sysmem/IOMMU/DMA exhaustion; check `dmesg` for `mem_desc.c:1359` or `nv-dma.c` `"DMA address not in addressable range"`) from `nvstage == 35` (busy GPU compute object).<br>2. Ensure Stage 2 41-bit DMA transition (`rpc.c:1500`) completed before large >1 TiB PA mappings; keep instance blocks `< 1 TiB` (`40-bit`). |
| **TLB stale hits or missed invalidates in standalone driver** | `kmemsysCacheOp_GH100` (`:259`) requires `kbusSendSysmembarSingle` **before** L2 flush/invalidate, and `GB20B` programs `FBHUB0` (`0x8a1d58`/`0x8a1d5c`), not `HSHUB0`. | 1. Program `NV_PFB_FBHUB0_PCIE_FLUSH_SYSMEM_ADDR_{LO,HI}` (`0x8a1d58`/`0x8a1d5c`, 256B aligned) before L2 flush.<br>2. Sequence: `SysmembarSingle` -> `L2_FLUSH_DIRTY` -> `0x0F10` (`L2_SYSMEM_INVALIDATE`), poll `0x0F14` `[31] == 0`.<br>3. Write `0x30A0`/`0x30A4` PDB, trigger `0x30B0` bit `[31]`, poll bit `[31] == 0`. |
| **MMU fault address sign-extension or missing compression fault** | AArch64 fault VAs require 57-bit sign extension (sign-extending from bit 56 / `VA[56]` into `[63:57]` via `((NvS64)va << (64 - 57)) >> (64 - 57)` in `kern_gmmu_gh100.c:956-957`). Blackwell deprecates `COMPRESSION_FAILURE` (`uvm_blackwell_fault_buffer.c:32-33`). | 1. Parse 32-byte `NVC369_BUF_ENTRY` from `0x3000+i*32` and apply 57-bit sign extension to `DW3:DW2` from bit 56 (`VA[56]`).<br>2. Decode `DW7[4:0]` via `gb202/dev_fault.h` (`0x0B=CC_VIOLATION`, `0x0C=UNSUPPORTED_KIND`).<br>3. Remember `GB20B` UVM limits leaves to `2M \| 64K \| 4K` (no `512M`/`256G`), and does **not** need `GB10B` Bug 4577236 `sticky_l2_coherent_cache_lines` workarounds. |
| **ATS/PRI stalls & `STOP_CHANNEL` (`0x65`) timeouts** | `arm-smmu-v3.2.auto` logs `no priq irq - PRI will be broken`; UVM relies on GPU replayable fault buffers + SVA PASID (`uvm_ats_mode=1`, `uvm_disable_hmm=Y`) and `C96F` `MEM_OP_D`. Hung channels block `NVA06F_CTRL_CMD_STOP_CHANNEL` synchronous GSP RPC (`nv_gpu_ops.c:10961` -> `kernel_channel.c:1971`). | 1. Do not rely on SMMUv3 PRIQ interrupts on `000f:01:00.0`; service replayable MMU fault buffers (`i=1`, `0x3020..0x3030`) directly.<br>2. Ensure all GPFIFO/CE/compute work drains and `nvchstop` unregisters UVM cleanly before tearing down mappings (`context.om:1129-1175`), avoiding orphaned hung contexts that wedge `STOP_CHANNEL`. |
