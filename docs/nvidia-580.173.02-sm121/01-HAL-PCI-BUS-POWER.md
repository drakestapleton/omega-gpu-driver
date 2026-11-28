# 01 — NVOC HAL Resolution, PCIe/Bus/BAR0, `nvidia.ko` OS/IOCTL Path, and Power/HFRP/Reset (`SM121` / `GB20B`)

**Target Silicon & Driver:** NVIDIA GB10 Grace Blackwell Superchip (`SM121` / `GB20B`, PCI `10de:2e12` at `000f:01:00.0`, `subsys=10de:0000`, `BOOT_0=0x1bb000a1`, `BOOT_42=0x1bba1000`, `HalVarIdx 74`, single `64 MiB` BAR0 @ `0x24000000`, IOMMU group 20, `arm-smmu-v3` `oas 40-bit`) on NVIDIA Open Kernel Modules `580.173.02` (`aarch64`).

---

## Citation Roots & Hardware/Runtime Evidence Legend

Per `PROJECT.md § Cross-Document Citation & Clean-Room Contract`, every claim below distinguishes source root and runtime state:

- **`KO:/<relpath>:<line>`** — `/usr/src/nvidia-580.173.02/<relpath>` (`nvidia-kernel-source-580-open` DKMS `kernel-open` tree, `470` files; verified identical to `EXT:/kernel-open/<relpath>`).
- **`EXT:/<relpath>:<line>`** — `~/workspace/_ext/open-gpu-kernel-modules-580.173.02/<relpath>` (full `580.173.02` upstream tree `20e4e6e`, `3,826` files including `src/nvidia` RM core, NVOC generated tables, and `swref/published/` headers).
- **`OMG:/<relpath>:<line>`** — `<omega-helix>/<relpath>` (pure seeded-Omega driver/runtime sources).

### Evidence Provenance on `spark` (`000f:01:00.0`)

| Evidence Category | Observed State / Facts | Provenance |
|---|---|---|
| **Static Driver Source** | `nvidia.ko` OS shim (`KO:/`), RM core + NVOC `HalVarIdx 74` + published `gb20b`/`gb10b`/`gb100`/`gh100` headers (`EXT:/`) | Direct `EXT:/` & `KO:/` source inspection on `spark` |
| **Live Unbound PCIe & Sysfs** | `000f:01:00.0` `[0300]` `10de:2e12` (rev `a1`), `Region 0` `64 MiB` @ `0x24000000` (only BAR), `MSI: Enable-`, `MSIX: Enable- Count=9`, `ATSCtl: Enable+`, `PASIDCtl: Enable+` (width `14`), `arm-smmu-v3` `oas 40-bit`, `/sys/bus/platform/drivers/nv_platform` absent (`nvidia` blacklisted via `/etc/modprobe.d/zz-window0-blacklist-nvidia.conf`) | Live `lspci -vvnn -s 000f:01:00.0`, `sysfs`, and fresh-boot `dmesg` on `spark` |
| **Pre-Reboot `nvidia.ko`-Loaded `/proc` & `dmesg`** | `BOOT_0=0x1bb000a1`, `BOOT_42=0x1bba1000`, `Model: Unknown`, `DMA Size: 41 bits`, `DMA Mask: 0x1ffffffffff`, `Runtime D3 status: Disabled by default`, `S0ix Power Management: Platform Support: Supported / Status: Disabled`, `[40353.726745] nvidia 000f:01:00.0: Using 40-bit DMA addresses` | `ORIGINAL_REQUEST.md` & Survey 1/2 pre-reboot `/proc/driver/nvidia/*` baseline, root-caused line-by-line in `KO:/` & `EXT:/` |

---

## 1. Chip Identity, Boot Registers & NVOC HAL Resolution (`GB20B`, `HalVarIdx 74`)

### 1.1 PCI Wildcard Matching, `rm_is_supported_pci_device`, and `Model: Unknown` Root Cause

`000f:01:00.0` is **not** matched by an explicit `0x2e12` entry in `nvidia.ko`'s PCI ID table. Instead, it binds via NVIDIA's PCI class wildcard:

1. **PCI Device Tables (`KO:/nvidia/nv-pci-table.c`):**
   - `nv_pci_table[]` (`KO:/nvidia/nv-pci-table.c:39-57`) defines two wildcard entries (`vendor = PCI_VENDOR_ID_NVIDIA` [`0x10de`], `device = PCI_ANY_ID`, `subvendor = PCI_ANY_ID`, `subdevice = PCI_ANY_ID`, `class_mask = ~0`):
     - `nv_pci_table[0]`: `.class = (PCI_CLASS_DISPLAY_VGA << 8)` (`0x030000`, lines `40-49`).
     - `nv_pci_table[1]`: `.class = (PCI_CLASS_DISPLAY_3D << 8)` (`0x030200`, lines `50-57`).
   - `nv_module_device_table[4]` (`KO:/nvidia/nv-pci-table.c:60-86`) adds `.class = (PCI_CLASS_BRIDGE_OTHER << 8)` (`0x068000`, lines `77-84`) and is exported via `MODULE_DEVICE_TABLE(pci, nv_module_device_table)` (`KO:/nvidia/nv-pci-table.c:89`).
   - Because `000f:01:00.0` advertises vendor `0x10de`, device `0x2e12`, and class `0x030000` (VGA controller), it matches `nv_pci_table[0]`.
2. **OS/RM PCI Pre-Filter (`EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:3651-3698`):**
   - `nv_pci_probe` (`KO:/nvidia/nv-pci.c:1357-1370`) invokes `rm_is_supported_pci_device(...)`, which accepts `pci_class == 0x03`, subclass `0x00` or `0x02`, `vendor == 0x10DE`, `device >= 0x0020`, and non-legacy IDs.
3. **Exact Root Cause of `Model: Unknown` in `/proc/driver/nvidia/gpus/000f:01:00.0/information`:**
   - `KO:/nvidia/nv-procfs.c:128-132` calls `rm_get_device_name(pci_dev->device, pci_dev->subsystem_vendor, pci_dev->subsystem_device)` and prints `"Model: \t\t %s\n"`.
   - `rm_get_device_name` (`EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:3378-3415`) iterates `sChipsReleased[]` (`EXT:/src/nvidia/generated/g_nv_name_released.h:34`, element struct `CHIPS_RELEASED` at lines `27-32`):
     - Line `3390`: requires `device == sChipsReleased[i].devID`.
     - Lines `3399-3404`: treats an entry as a subsystem wildcard **only** if `subSystemVendorID == 0 && subSystemID == 0`.
     - Lines `3406-3411`: otherwise requires exact `subsystem_vendor == subSystemVendorID && subsystem_device == subSystemID`.
     - Line `3414`: returns `(tmpName != NULL) ? tmpName : "Unknown"`.
   - In `EXT:/src/nvidia/generated/g_nv_name_released.h:5481`, the sole `0x2E12` entry is:
     `{ 0x2E12, 0x21ec, 0x10de, "NVIDIA GB10" }`
     requiring `subSystemID == 0x21ec` and `subSystemVendorID == 0x10de`, with no `0x0000/0x0000` wildcard fallback. Because `spark` exposes `subsystem_vendor = 0x10de` and `subsystem_device = 0x0000`, `rm_get_device_name` misses and returns `"Unknown"`.

### 1.2 `NV_PMC_BOOT_0` (`0x00000000`) & `NV_PMC_BOOT_42` (`0x00000A00`) Decoding

`EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_boot.h:26-42` defines only `NV_PMC_SCRATCH_RESET_PLUS_2` (`0x000005e0`), `__PRIV_LEVEL_MASK` (`0x000005e4`), and `NV_SYSCTRL_SEC_FAULT` bit positions (`2..12`); it does **not** define `NV_PMC_BOOT_0` or `NV_PMC_BOOT_42`. Both boot registers are defined in `EXT:/src/common/inc/swref/published/nv_ref.h:108-215` (read by `osinit.c:1481-1483` and `osapi.c:3537-3538`):

| Register | BAR0 Offset | `spark` Value | Bitfield (`nv_ref.h`) | Mask (`hi:lo`) | Decoded Value | Meaning | Citation |
|---|---:|---|---|---|---|---|---|
| `NV_PMC_BOOT_0` | `0x00000000` | `0x1bb000a1` | `_MINOR_REVISION` | `3:0` | `0x1` | Minor rev `1` | `EXT:/src/common/inc/swref/published/nv_ref.h:108-109` |
| `NV_PMC_BOOT_0` | `0x00000000` | `0x1bb000a1` | `_MAJOR_REVISION` | `7:4` | `0xA` | Major rev `A` (`A1` silicon) | `EXT:/src/common/inc/swref/published/nv_ref.h:110` |
| `NV_PMC_BOOT_0` | `0x00000000` | `0x1bb000a1` | `_ARCHITECTURE_1` | `8:8` | `0x0` | Architecture MSB (`0`) | `EXT:/src/common/inc/swref/published/nv_ref.h:111,198-202` |
| `NV_PMC_BOOT_0` | `0x00000000` | `0x1bb000a1` | `NV_PMC_BOOT_0_IMPLEMENTATION` | `23:20` | `0xB` | `NV_PMC_BOOT_0_IMPLEMENTATION_B` | `EXT:/src/common/inc/swref/published/nv_ref.h:112,124` |
| `NV_PMC_BOOT_0` | `0x00000000` | `0x1bb000a1` | `NV_PMC_BOOT_0_ARCHITECTURE_0` | `28:24` | `0x1B` | `NV_PMC_BOOT_0_ARCHITECTURE_GB200` | `EXT:/src/common/inc/swref/published/nv_ref.h:129,136` |
| `NV_PMC_BOOT_42` | `0x00000A00` | `0x1bba1000` | `_MINOR_EXTENDED_REVISION` | `11:8` | `0x0` | Extended minor rev `0` | `EXT:/src/common/inc/swref/published/nv_ref.h:149-150` |
| `NV_PMC_BOOT_42` | `0x00000A00` | `0x1bba1000` | `_MINOR_REVISION` | `15:12` | `0x1` | Minor rev `1` | `EXT:/src/common/inc/swref/published/nv_ref.h:151` |
| `NV_PMC_BOOT_42` | `0x00000A00` | `0x1bba1000` | `_MAJOR_REVISION` | `19:16` | `0xA` | Major rev `A` | `EXT:/src/common/inc/swref/published/nv_ref.h:152` |
| `NV_PMC_BOOT_42` | `0x00000A00` | `0x1bba1000` | `NV_PMC_BOOT_42_IMPLEMENTATION` | `23:20` | `0xB` | `NV_PMC_BOOT_42_IMPLEMENTATION_B` | `EXT:/src/common/inc/swref/published/nv_ref.h:153,165` |
| `NV_PMC_BOOT_42` | `0x00000A00` | `0x1bba1000` | `NV_PMC_BOOT_42_ARCHITECTURE` | `29:24` | `0x1B` | `NV_PMC_BOOT_42_ARCHITECTURE_GB200` | `EXT:/src/common/inc/swref/published/nv_ref.h:170,183` |
| `NV_PMC_BOOT_42` | `0x00000A00` | `0x1bba1000` | `NV_PMC_BOOT_42_CHIP_ID` | `29:20` | `0x1BB` | Combined `GB20B` ID (`(0x1B << 4) + 0xB`; `NV_PMC_BOOT_42_CHIP_ID` at `EXT:/src/common/inc/swref/published/nv_ref.h:171`); helper `decodePmcBoot42ChipId` | `EXT:/src/common/inc/swref/published/nv_ref.h:211-215` |

### 1.3 `HalVarIdx 74`, `ChipHal`, `RmVariantHal`, `chipID[]`, and `HAL_IMPL_GB20B`

- **`ChipHal` (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.h:38-43`, `EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:17`):**
  `struct ChipHal { unsigned short __nvoc_HalVarIdx; };` is initialized by `__nvoc_init_halspec_ChipHal(ChipHal*, NvU32, NvU32, NvU32)`. When `arch == 0x1B && impl == 0xB` (`GB20B`), it assigns **`pChipHal->__nvoc_HalVarIdx = 74;`** (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:154-158`).
  - NVOC bitmask lookup across `g_*_nvoc.c` tests word `74 >> 5 == 2UL` with bit `1UL << (74 & 0x1f) == 0x400UL`.
  - Neighboring Blackwell `HalVarIdx` values in `__nvoc_init_halspec_ChipHal`: `GB100 = 61` (`:104-108`), `GB102 = 62` (`:109-113`), `GB10B = 63` (`:114-118`), `GB110 = 65` (`:119-123`), `GB112 = 66` (`:124-128`), `GB202 = 69` (`:129-133`), `GB20B = 74` (`:154-158`), `GB20C = 75` (`:159-163`), `T234D = 108` (`:164-168`), `T264D = 110` (`:169-173`).
- **`RmVariantHal` (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:190-202`):**
  `__nvoc_init_halspec_RmVariantHal` maps `rmVariant == 0x1` to `VF = 0` and `rmVariant == 0x2` to **`PF_KERNEL_ONLY = 1`** (the active host CPU-RM variant on `spark`).
- **`chipID[]` (`EXT:/src/nvidia/generated/g_hal_archimpl.h:24-30`):**
  Line `96` (`EXT:/src/nvidia/generated/g_hal_archimpl.h:86-97`) binds the `GB20B` slot to `{ NV_PMC_BOOT_42_ARCHITECTURE_GB200, NV_PMC_BOOT_42_IMPLEMENTATION_B, 0x0 } // GB20B`.
- **`HAL_IMPL_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/gpu.c:4654-4658`):**
  `case HAL_IMPL_GB20B:` sets `*gpuArch = GPU_ARCHITECTURE_BLACKWELL_GB2XX` (`0x01B0`, `nv_arch.h:53`) and `*gpuImpl = GPU_IMPLEMENTATION_GB20B` (`0x0B`, `nv_arch.h:127`).

### 1.4 `OBJGPU` `PDB_PROP_GPU_*` & Data Fields (`GB20B` vs `GB10B`, `GB202`, `GB100`)

Resolved property and data-field initializations in `__nvoc_init_dataField_OBJGPU` (`EXT:/src/nvidia/generated/g_gpu_nvoc.c:123-779`, `PF_KERNEL_ONLY`):

| Property / Field (`OBJGPU`) | `GB20B` (74) | `GB10B` (63) | `GB202` (69) | `GB100` (61) | `g_gpu_nvoc.c` Line (`GB20B`) |
|---|---|---|---|---|---|
| `PDB_PROP_GPU_IS_CONNECTED` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `133` |
| `PDB_PROP_GPU_KEEP_WPR_ACROSS_GC6_SUPPORTED` | `NV_TRUE` | `NV_FALSE` | `NV_TRUE` | `NV_FALSE` | `138` |
| `PDB_PROP_GPU_TEGRA_SOC_NVDISPLAY` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `154` |
| `PDB_PROP_GPU_ATS_SUPPORTED` | `NV_TRUE` | `NV_TRUE` | `NV_FALSE` | `NV_FALSE` | `161` |
| `PDB_PROP_GPU_TRIGGER_PCIE_FLR` | **`NV_FALSE`** | `NV_TRUE` | `NV_FALSE` | `NV_FALSE` | `177` |
| `PDB_PROP_GPU_CLKS_IN_TEGRA_SOC` | **`NV_FALSE`** | `NV_TRUE` | `NV_FALSE` | `NV_FALSE` | `188` |
| `PDB_PROP_GPU_PREINITIALIZED_WPR_REGION` | `NV_TRUE` | `NV_TRUE` | `NV_FALSE` | `NV_FALSE` | `195` |
| `PDB_PROP_GPU_BUG_3007008_EMULATE_VF_MMU_TLB_INVALIDATE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `211` |
| `PDB_PROP_GPU_ZERO_FB` | `NV_TRUE` | `NV_TRUE` | `NV_FALSE` | `NV_FALSE` | `218` |
| `PDB_PROP_GPU_CAN_OPTIMIZE_COMPUTE_USE_CASE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `229` |
| `PDB_PROP_GPU_MIG_SUPPORTED` | **`NV_FALSE`** | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `241` |
| `PDB_PROP_GPU_MIG_MIRROR_HOST_CI_ON_GUEST` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `248` |
| `PDB_PROP_GPU_MIG_SUPPORTS_SPLIT_CE_RANGES` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `260` |
| `PDB_PROP_GPU_MIG_GFX_SUPPORTED` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_FALSE` | `272` |
| `PDB_PROP_GPU_MIG_TIMESLICING_SUPPORTED` | `NV_TRUE` | `NV_FALSE` | `NV_TRUE` | `NV_FALSE` | `283` |
| `PDB_PROP_GPU_VC_CAPABILITY_SUPPORTED` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `299` |
| `PDB_PROP_GPU_RESETLESS_MIG_SUPPORTED` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `306` |
| `PDB_PROP_GPU_IS_COT_ENABLED` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `318` |
| `PDB_PROP_GPU_FW_WPR_OFFSET_SET_BY_ACR` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `330` |
| `PDB_PROP_GPU_TOGGLE_DYNAMIC_THROTTLE_WINDOW_SIZE_SUPPORTED` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `341` |
| `PDB_PROP_GPU_UNIX_HDMI_FRL_COMPLIANCE_ENABLED` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `350` |
| `PDB_PROP_GPU_SRIOV_SYSMEM_DIRTY_PAGE_TRACKING_ENABLED` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `368` |
| `PDB_PROP_GPU_VGPU_OFFLOAD_CAPABLE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `380` |
| `PDB_PROP_GPU_POWER_MANAGEMENT_UNSUPPORTED` (`VF`, `PF_KERNEL_ONLY`) | **`NV_TRUE`** | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `393` |
| `PDB_PROP_GPU_UNIX_DYNAMIC_POWER_SUPPORTED` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `406` |
| `PDB_PROP_GPU_SKIP_CE_MAPPINGS_NO_NVLINK` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `418` |
| `PDB_PROP_GPU_OPTIMUS_GOLD_CFG_SPACE_RESTORE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `425` |
| `PDB_PROP_GPU_CC_FEATURE_CAPABLE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `431` |
| `PDB_PROP_GPU_APM_FEATURE_CAPABLE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `447` |
| `PDB_PROP_GPU_EXTENDED_GSP_RM_INITIALIZATION_TIMEOUT_FOR_VGX` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `454` |
| `PDB_PROP_GPU_CHIP_SUPPORTS_RTD3_DEF` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `467` |
| `PDB_PROP_GPU_IS_SOC_SDM` | **`NV_TRUE`** | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `473` |
| `PDB_PROP_GPU_DISP_PB_REQUIRES_SMMU_BYPASS` | `NV_FALSE` | `NV_FALSE` | `NV_TRUE` | `NV_TRUE` | `485` |
| `PDB_PROP_GPU_FASTPATH_SEQ_ENABLED` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `492` |
| `PDB_PROP_GPU_RECOVERY_DRAIN_P2P_REQUIRED` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `493` |
| `PDB_PROP_GPU_RECOVERY_REBOOT_REQUIRED` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `494` |
| `PDB_PROP_GPU_RECOVERY_SQUASH_XID154` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `495` |
| `PDB_PROP_GPU_REUSE_INIT_CONTING_MEM` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `501` |
| `PDB_PROP_GPU_RUSD_POLLING_SUPPORT_MONOLITHIC` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `513` |
| `PDB_PROP_GPU_ALLOC_ISO_SYS_MEM_FROM_CARVEOUT` | **`NV_TRUE`** | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `524` |
| `PDB_PROP_GPU_WAR_5656465_SUPPORTED` | `NV_FALSE` | `NV_FALSE` | `NV_TRUE` | `NV_FALSE` | `540` |
| `bUnifiedMemorySpaceEnabled` | `NV_TRUE` | `NV_TRUE` | `NV_FALSE` | `NV_FALSE` | `618` |
| `bInstLoc47bitPaWar` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `657` |
| `bIsBarPteInSysmemSupported` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `673` |
| `bClientRmAllocatedCtxBuffer` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `680` |
| `bInstanceMemoryAlwaysCached` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `NV_FALSE` | `696` |
| `bGpuNvEncAv1Supported` | `NV_TRUE` | `NV_TRUE` | `NV_TRUE` | `NV_FALSE` | `735` |
| `isGspClient` / `isDceClient` / `isVirtual` | `TRUE` / `FALSE` / `FALSE` | `TRUE` / `FALSE` / `FALSE` | `TRUE` / `FALSE` / `FALSE` | `TRUE` / `FALSE` / `FALSE` | `565` / `583` / `552` |

`OBJGPU` also binds four `GB20B`-specific implementations in `EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c`:
- `gpuGetChildrenPresent_GB20B` (`kern_gpu_gb20b.c:90-95`, wired `g_gpu_nvoc.c:1499`)
- `gpuHandleSecFault_GB20B` (`kern_gpu_gb20b.c:103-182`, wired `g_gpu_nvoc.c:1411`)
- `gpuPowerOn_GB20B` (`kern_gpu_gb20b.c:196-236`, wired `g_gpu_nvoc.c:1114`)
- `gpuPowerOff_GB20B` (`kern_gpu_gb20b.c:249-288`, wired `g_gpu_nvoc.c:1096`)
Plus generated class tables `gpuGetEngClassDescriptorList_GB20B` (`EXT:/src/nvidia/generated/g_gpu_class_list.c:3620`, wired `g_gpu_nvoc.c:1570`) and `gpuGetNoEngClassList_GB20B` (`EXT:/src/nvidia/generated/g_gpu_class_list.c:3563`, wired `g_gpu_nvoc.c:1633`).

### 1.5 Complete 29-Entry `gpuChildrenPresent_GB20B` Topology

Defined at `EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:56-95` and contrasted against `GB10B` (`kern_gpu_gb10b.c:54-84`) and `GB202` (`kern_gpu_gb202.c:58-91`):

| # | Class ID | Instances (`GB20B`) | `kern_gpu_gb20b.c` Line | `GB10B` | `GB202` | Architectural Role / Difference |
|---:|---|---:|---:|---:|---:|---|
| 1 | `OBJTMR` | 1 | `58` | 1 | 1 | PTIMER / virtual timer + OS delta |
| 2 | `KernelMIGManager` | 1 | `59` | 1 | 1 | Present, but `PDB_PROP_GPU_MIG_SUPPORTED = NV_FALSE` on `GB20B` |
| 3 | `KernelGraphicsManager` | 1 | `60` | 1 | 1 | GR instance coordinator |
| 4 | `KernelRc` | 1 | `61` | 1 | 1 | Robust Channels / watchdog recovery |
| 5 | `Intr` | 1 | `62` | 1 | 1 | Interrupt tree (`intr_gb202.c`) |
| 6 | `NvDebugDump` | 1 | `63` | 1 | 1 | Telemetry & debug dump |
| 7 | `OBJSWENG` | 1 | `64` | 1 | 1 | Software engine |
| 8 | `OBJUVM` | 1 | `65` | 1 | 1 | Kernel-RM UVM interface |
| 9 | `KernelBif` | 1 | `66` | 1 | 1 | PCIe / BIF / XTL config & reset |
| 10 | `KernelBus` | 1 | `67` | 1 | 1 | Single-BAR0 aperture (`bBar1Disabled=TRUE`, `bCpuVisibleBar2Disabled=TRUE`) |
| 11 | `KernelCE` | **2** | `68` | 4 | 10 | Reduced to 2 Copy Engines (vs 4 on `GB10B`, 10 on `GB202`) |
| 12 | `KernelDisplay` | 1 | `69` | 1 | 1 | Constructed; `nvDisplay` / KAPI |
| 13 | `VirtMemAllocator` | 1 | `70` | 1 | 1 | GPU VA space allocator |
| 14 | `KernelMemorySystem` | 1 | `71` | 1 | 1 | Coherent sysmem / L2 / flush buffer |
| 15 | `MemoryManager` | 1 | `72` | 1 | 1 | `ZERO_FB` physical/carveout memory manager |
| 16 | `KernelFifo` | 1 | `73` | 1 | 1 | Host / runlist / channel FIFO |
| 17 | `KernelGmmu` | 1 | `74` | 1 | 1 | GPU MMU page tables |
| 18 | `KernelGraphics` | **2** | `75` | 2 | 4 | 2 GR contexts/instances (vs 4 on `GB202`) |
| 19 | `KernelHwpm` | 1 | `76` | 1 | 1 | Hardware perf monitor |
| 20 | `KernelMc` | 1 | `77` | 1 | 1 | Master controller |
| 21 | `SwIntr` | 1 | `78` | 1 | 1 | Software-triggered interrupts |
| 22 | `KernelPerf` | 1 | `79` | 1 | 1 | Perf / Pstates |
| 23 | `KernelPmu` | 1 | `80` | 1 | 1 | PMU client |
| 24 | `KernelSec2` | 1 | `81` | 1 | 1 | SEC2 COT / GSP image setup |
| 25 | `Spdm` | 1 | `82` | 1 | 1 | SPDM attestation |
| 26 | `ConfidentialCompute` | 1 | `83` | 1 | 1 | Confidential compute state |
| 27 | `KernelGsp` | 1 | `84` | 1 | 1 | GSP-RM boot & RPC host |
| 28 | `KernelGsplite` | **1** | `85` | absent | 4 | 1 instance on `GB20B` (absent on `GB10B`, 4 on `GB202`) |
| 29 | `KernelHFRP` | **1** | `86` | absent | absent | **`GB20B`-unique** Host Firmware Request Protocol engine |
| — | *Omitted vs `GB10B`/`GB202`* | **0** | — | `KernelFsp` (1) | `KernelFsp` (1), `KernelNvlink` (1), `KernelCcu` (1) | `KernelFsp`, `KernelNvlink`, and `KernelCcu` are all **omitted** on `GB20B` |

### 1.6 Complete NVOC HAL Inheritance Matrix (`GB20B` vs `GB10B`, `GB202`, `GB100`/`GB102`)

In NVOC, `GB10X` spans `GB100 | GB102 | GB10B | GB110 | GB112`; thus `GB100` (`61`) and `GB102` (`62`) represent discrete `GB10X` alongside `GB10B` (`63`), `GB202` (`69`), and `GB20B` (`74`).

#### A. `OBJGPU` (`EXT:/src/nvidia/generated/g_gpu_nvoc.c`, `PF_KERNEL_ONLY`)

| Method Slot (`OBJGPU`) | `GB20B` (74) | `GB10B` (63) | `GB202` (69) | `GB100` (61) / `GB102` (62) | `g_gpu_nvoc.c` Line (`GB20B`) |
|---|---|---|---|---|---|
| `__gpuPowerOn__` | **`gpuPowerOn_GB20B`** | `gpuPowerOn_KERNEL` | `gpuPowerOn_KERNEL` | `gpuPowerOn_KERNEL` | `1114` |
| `__gpuPowerOff__` | **`gpuPowerOff_GB20B`** | `gpuPowerOff_KERNEL` | `gpuPowerOff_KERNEL` | `gpuPowerOff_KERNEL` | `1096` |
| `__gpuHandleSecFault__` | **`gpuHandleSecFault_GB20B`** | `gpuHandleSecFault_GB10B` | `gpuHandleSecFault_GB202` | `gpuHandleSecFault_GB100` | `1411` |
| `__gpuGetChildrenPresent__` | **`gpuGetChildrenPresent_GB20B`** | `_GB10B` | `_GB202` | `_GB100` / `_GB102` | `1499` |
| `__gpuGetEngClassDescriptorList__` | **`gpuGetEngClassDescriptorList_GB20B`** | `_GB10B` | `_GB202` | `_GB100` / `_GB102` | `1570` |
| `__gpuGetNoEngClassList__` | **`gpuGetNoEngClassList_GB20B`** | `_GB10B` | `_GB202` | `_GB100` / `_GB102` | `1633` |
| `__gpuGetFirstAsyncLce__` | `gpuGetFirstAsyncLce_GB202` | `_54c809` (stub) | `_GB202` | `_54c809` (stub) | `2403` |
| `__gpuGetIdInfo__` | `gpuGetIdInfo_GB100` | `_GH100` | `_GH100` | `_GB100` | `1308` |
| `__gpuIsCCEnabledInHw__` | `gpuIsCCEnabledInHw_GB100` | `_3dd2c9` (false) | `_GB100` | `_GB100` | `2186` |
| `__gpuIsMultiGpuNvleEnabledInHw__` | `gpuIsMultiGpuNvleEnabledInHw_GB100` | `_GB100` | `_GB100` | `_GB100` | `2281` |
| `__gpuIsNvleModeEnabledInHw__` | `_3dd2c9` (false) | `_3dd2c9` | `_3dd2c9` | `gpuIsNvleModeEnabledInHw_GB100` | `2305` |
| `__gpuFuseSupportsDisplay__` | `gpuFuseSupportsDisplay_88bc07` (true) | `_GA100` | `_GA100` | `_3dd2c9` | `1839` |
| `__gpuIsGspToBootInInstInSysMode__` | `_3dd2c9` (false) | `_3dd2c9` | `_GB202` | `_GH100` | `1921` |
| `__gpuIsInternalSkuFuseEnabled__` | `_3dd2c9` (false) | `_3dd2c9` | `_GB202` | `_3dd2c9` | `2419` |
| `__gpuReadPcieConfigCycle__` / `__gpuWritePcieConfigCycle__` | `_46f6a7` (stub) | `_46f6a7` | `_GB202` | `_46f6a7` | `1267` / `1278` |
| `__gpuReadBusConfigCycle__` / `__gpuWriteBusConfigCycle__` | **`_GM107`** | `_GM107` | `_GM107` | `_GB100` | `1245` / `1256` |
| `__gpuReadBusConfigReg__` / `__gpuWriteBusConfigReg__` | `_GH100` | `_GH100` | `_GH100` | `_GH100` | `1165` / `1151` |
| `__gpuReadPassThruConfigReg__` | `_GH100` | `_GB100` | `_GH100` | `_GB100` | `1217` |
| `__gpuGetErrorContStateTableAndSize__` | `_GB100` | `_GB100` | `_GB100` | `_GB100` | `2333` |
| `__gpuUpdateErrorContainmentState__` | `_GA100` | `_GA100` | `_GA100` | `_GA100` | `2344` |
| `__gpuGetDrainAndResetScratchBit__` / `__gpuSetDrainAndResetScratchBit__` | `_GA100` | `_GA100` | `_GA100` | `_GA100` | `1053` / `1035` |
| `__gpuGetResetScratchBit__` / `__gpuSetResetScratchBit__` | `_GP100` | `_GP100` | `_GP100` | `_GP100` | `977` / `960` |
| `__gpuHandleSanityCheckRegReadError__` | `_GH100` | `_GH100` | `_GH100` | `_GH100` | `1396` |
| `__gpuConfigAccessSanityCheck__` | `_56cd7a` (stub `NV_OK`) | `_56cd7a` | `_56cd7a` | `_GB100` | `1234` |
| `__gpuDetermineSelfHostedMode__` / `SocType` | `_b3696a` (stub) / `_GH100` | `_b3696a` / `_GH100` | `_b3696a` / `_GH100` | `_KERNEL_GH100` / `_GH100` | `2111` / `2118` |
| `__gpuVerifyExistence__` / `__gpuMarkDeviceForReset__` | `_IMPL` / `_IMPL` | `_IMPL` / `_IMPL` | `_IMPL` / `_IMPL` | `_IMPL` / `_IMPL` | `2031` / `998` |

#### B. `KernelBif` (`EXT:/src/nvidia/generated/g_kernel_bif_nvoc.c`, `PF_KERNEL_ONLY`)

`PDB_PROP_KBIF_ALLOW_REARM_MSI_FOR_VF` is `NV_FALSE` on `GB20B`, `GB202`, `GB100`, `GB102` (`:281`), vs `NV_TRUE` on `GB10B` (`:276`). Static vtable entries (`:84-110`) bind `kbifConstructEngine_IMPL`, `kbifStateInitLocked_IMPL`, `kbifStateLoad_IMPL`, `kbifStateUnload_IMPL`, and `OBJENGSTATE` up-thunks. Additional `GB20B` properties: `CHECK_IF_GPU_EXISTS_DEF=NV_TRUE` (`:242`), `USE_CONFIG_SPACE_TO_REARM_MSI=NV_FALSE` (`:265`), `UPSTREAM_LTR_SUPPORT_WAR_BUG_200634944=NV_TRUE` (`:310`), `SECONDARY_BUS_RESET_ENABLED=NV_TRUE` (`:323`), `FLR_PRE_CONDITIONING_REQUIRED=NV_FALSE` (`:339`), `FLR_HANDLED_BY_OS=NV_TRUE` (`:346`).

| Method Slot (`KernelBif`) | `GB20B` (74) | `GB10B` (63) | `GB202` (69) | `GB100` / `GB102` | `g_kernel_bif_nvoc.c` Line (`GB20B`) |
|---|---|---|---|---|---|
| `__kbifReadPcieCplCapsFromConfigSpace__` | **`kbifReadPcieCplCapsFromConfigSpace_GB100`** | `_GB10B` | `_GB10B` | `_GB100` | `866` |
| `__kbifIsPciIoAccessEnabled__` | `kbifIsPciIoAccessEnabled_GB202` | `_GB202` | `_GB202` | `_3dd2c9` (false) | `648` |
| `__kbifAllowGpuReqPcieAtomics__` | `_88bc07` (true) | `_88bc07` | `_GB202` | `_88bc07` | `1387` |
| `__kbifAllowGpuCplPcieAtomics__` | `_88bc07` (true) | `_88bc07` | `_88bc07` | `_88bc07` | `1399` |
| `__kbifProbePcieCplAtomicCaps__` | `kbifProbePcieCplAtomicCaps_GB100` | `_GB100` | `_GB100` | `_GB100` | `853` |
| `__kbifProbePcieReqAtomicCaps__` / `__kbifEnablePcieAtomics__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GB100` | `817` / `835` |
| `__kbifGetPciConfigSpacePriMirror__` / `BusOptionsAddr` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GB100` | `968` / `992` |
| `__kbifCache64bBar0Support__` / `__kbifCacheFlrSupport__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GB100` / `_GB100` | `1122` / `1100` |
| `__kbifClearXveAer__` / `__kbifClearXveStatus__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GB100` / `_GB100` | `569` / `531` |
| `__kbifGetXveAerBits__` / `__kbifGetXveStatusBits__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GB100` / `_GB100` | `550` / `512` |
| `__kbifIsMSIEnabledInHW__` / `__kbifIsMSIXEnabledInHW__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_3dd2c9` / `_GB100` | `614` / `637` |
| `__kbifEnableExtendedTagSupport__` / `RelaxedOrdering` / `NoSnoop` | `_GH100` / `_GH100` / `_GH100` | `_GH100` | `_GH100` | `_GH100` | `694` / `718` / `774` |
| `__kbifDoFunctionLevelReset__` / `__kbifTriggerFlr__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GB100` | `887` / `1073` |
| `__kbifDoFullChipReset__` / `__kbifDoSecondaryBusHotReset__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `1315` / `1438` |
| `__kbifDoSecondaryBusResetOrFunctionLevelReset__` | `_TU102` | `_TU102` | `_TU102` | `_TU102` | `1424` |
| `__kbifPrepareForFullChipReset__` / `__kbifConfigAccessWait__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GB100` | `1274` / `947` |
| `__kbifStopSysMemRequests__` / `__kbifWaitForTransactionsComplete__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `1025` / `1052` |
| `__kbifSavePcieConfigRegisters__` / `__kbifRestorePcieConfigRegisters__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `435` / `449` |
| `__kbifCacheVFInfo__` / `__kbifRestoreBarsAndCommand__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `1168` / `1226` |
| `__kbifGetMSIXTableVectorControlSize__` | `_GH100` | `_GH100` | `_GH100` | `_GB100` | `935` |
| `__kbifInitLtr__` / `__kbifPollBarFirewallDisengage__` / `_War5656465_` / `_ExecC73War_` | `_b3696a` / `_56cd7a` / `_b3696a` / `_b3696a` (stubs) | stubs | `_GB202` (first 3) / stub | stubs | `411` / `482` / `493` / `682` |
| `__kbifInitXveRegMap__` / `__kbifAnyBarsAreValid__` / `__kbifRestoreBar0__` | `_GA102` / `_GA100` / `_GA100` | `_GA102` / `_GA100` / `_GA100` | `_GA102` / `_GA100` / `_GA100` | `_GA102` / `_GA100` / `_b3696a` | `911` / `1201` / `1185` |
| `__kbifInitDmaCaps__` / `__kbifStatePostLoad__` | `_IMPL` / `_IMPL` | `_IMPL` / `_IMPL` | `_IMPL` / `_IMPL` | `_IMPL` / `_IMPL` | `421` / `390` |

#### C. `KernelBus` (`EXT:/src/nvidia/generated/g_kern_bus_nvoc.c`, `PF_KERNEL_ONLY`)

Data fields: `bBar1Disabled = NV_TRUE` (`:337`, vs `NV_FALSE` on `GB202`/`GB100`/`GB102`), `bCpuVisibleBar2Disabled = NV_TRUE` (`:349`, vs `NV_FALSE` on `GB202`/`GB100`/`GB102`). Static vtable (`:84-105`) binds `kbusConstructEngine_IMPL`, `kbusStateInitLocked_IMPL`, `kbusStatePostLoad_GM107`, `kbusStateDestroy_GM107`.

| Method Slot (`KernelBus`) | `GB20B` (74) | `GB10B` (63) | `GB202` (69) | `GB100` / `GB102` | `g_kern_bus_nvoc.c` Line (`GB20B`) |
|---|---|---|---|---|---|
| `__kbusWriteBAR0WindowBase__` | **`kbusWriteBAR0WindowBase_GB10B`** | `_GB10B` | `_GB100` | `_GB100` | `1465` |
| `__kbusReadBAR0WindowBase__` | **`kbusReadBAR0WindowBase_GB10B`** | `_GB10B` | `_GB100` | `_GB100` | `1486` |
| `__kbusValidateBAR0WindowBase__` | **`kbusValidateBAR0WindowBase_GB10B`** | `_GB10B` | `_GB100` | `_GB100` | `1507` |
| `__kbusFlush__` | **`kbusFlush_GB10B`** | `_GB10B` | `_GM107` | `_GM107` | `1876` |
| `__kbusFlushPcieForBar0Doorbell__` / `__kbusFlushSingle__` | `_GH100` / `_GV100` | `_GH100` / `_GV100` | `_GH100` / `_GV100` | `_GH100` / `_GV100` | `1861` / `1354` |
| `__kbusGetBAR0WindowVidOffset__` / `__kbusSetBAR0WindowVidOffset__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `1542` / `1530` |
| `__kbusGetBar1VASpace__` | `_80f438` (NULL stub) | `_80f438` | `_GM107` | `_GM107` | `1840` |
| `__kbusGetPFBar1Spa__` | `_GB100` | `_GB100` | `_GB100` | `_GB100` | `1970` |
| `__kbusCreateCoherentCpuMapping__` / `Map` / `Unmap` / `Teardown` | `_46f6a7` / `_395e98` / `_d44104` / `_b3696a` (stubs) | `_GH100` / `_GH100` / `_GH100` / `_GV100` | stubs | `_GH100` / `_GH100` / `_GH100` / `_GV100` | `1892` / `1904` / `1916` / `1928` |
| `__kbusSendSysmembarSingle__` | `_GH100` | `_GH100` | `_GH100` | `_KERNEL` | `1367` |
| `__kbusVerifyBar2__` / `__kbusVerifyCoherentLink__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GB202` / `_GH100` | `_GH100` / `_GH100` | `1613` / `1792` |
| `__kbusInitBarsSize__` / `__kbusCommitBar2__` | `_KERNEL` / `_KERNEL` | `_KERNEL` / `_KERNEL` | `_KERNEL` / `_KERNEL` | `_KERNEL` / `_KERNEL` | `405` / `603` |
| `__kbusInitPciBars__` / `__kbusInitBar1__` / `__kbusInitBar2__` | `_GM107` / `_GM107` / `_GM107` | `_GM107` | `_GM107` | `_GM107` | `1383` / `1807` / `1576` |

#### D. `KernelHFRP` (`EXT:/src/nvidia/generated/g_kernel_hfrp_nvoc.c`)

`KernelHFRP` is **not** chip-halified (`__nvoc_init_funcTable_KernelHFRP_1` at `:234-236` is empty), and is instantiated **only on `GB20B`** via `gpuChildrenPresent_GB20B`. Its static vtable (`:73-112`) binds `khfrpStatePreInitLocked_IMPL` (`:84`), `khfrpConstructEngine_IMPL` (`:86`), and inherited `OBJENGSTATE` up-thunks (`khfrpInitMissing`, `khfrpStatePreInitUnlocked`, `khfrpStateInitLocked`, `khfrpStateInitUnlocked`, `khfrpStatePreLoad`, `khfrpStateLoad`, `khfrpStatePostLoad`, `khfrpStatePreUnload`, `khfrpStateUnload`, `khfrpStatePostUnload`, `khfrpStateDestroy`, `khfrpIsPresent` at `:88-111`).

#### E. `OBJTMR` (`EXT:/src/nvidia/generated/g_objtmr_nvoc.c`, `PF_KERNEL_ONLY`)

Note that `EXT:/src/nvidia/generated/g_tmr_nvoc.c` is `TimerApi` (client RM resource `0x0004`, empty `__nvoc_init_funcTable_TimerApi_1` at `:513-515`), whereas the hardware timer engine is **`OBJTMR`** (`g_objtmr_nvoc.c`). Static vtable (`:93-128`) binds `tmrRegisterIntrService_IMPL`, `tmrClearInterrupt_IMPL`, `tmrConstructEngine_IMPL`, `tmrStatePreInitLocked_IMPL`, `tmrStateInitLocked_IMPL`, `tmrStateInitUnlocked_IMPL`, `tmrStateLoad_IMPL`, `tmrStateUnload_IMPL`, `tmrStateDestroy_IMPL`, and `OBJENGSTATE`/`IntrService` thunks.

| Method Slot (`OBJTMR`) | `GB20B` (74) | `GB10B` (63) | `GB202` (69) | `GB100` / `GB102` | `g_objtmr_nvoc.c` Line (`GB20B`) |
|---|---|---|---|---|---|
| `__tmrSetCurrentTime__` | **`tmrSetCurrentTime_GB10B`** | `_GB10B` | `_GH100` | `_GH100` | `421` |
| `__tmrGetPtimerOffsetNs__` | **`tmrGetPtimerOffsetNs_GB10B`** | `_GB10B` | `_4a4dee` (0) | `_4a4dee` (0) | `505` |
| `__tmrGetTimeEx__` / `__tmrSetCountdown__` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `_GH100` / `_GH100` | `464` / `560` |
| `__tmrGetGpuPtimerOffset__` | `_GA100` | `_GA100` | `_GA100` | `_GA100` | `498` |
| `__tmrReadTimeHiReg__` / `__tmrReadTimeLoReg__` | `_TU102` / `_TU102` | `_TU102` / `_TU102` | `_TU102` / `_TU102` | `_TU102` / `_TU102` | `484` / `474` |
| `__tmrSetCountdownIntrEnable__` / `_Reset_` | `_TU102` / `_TU102` | `_TU102` / `_TU102` | `_TU102` / `_TU102` | `_TU102` / `_TU102` | `536` / `546` |
| `__tmrGetTime__` / `__tmrGetTimeLo__` / `_Pair_` | `_GM107` / `_GM107` / `_GM107` | `_GM107` | `_GM107` | `_GM107` | `450` / `440` / `590` |
| `__tmrDelay__` / `__tmrGetTimerBar0MapInfo__` | `_OSTIMER` / `_PTIMER` | `_OSTIMER` / `_PTIMER` | `_OSTIMER` / `_PTIMER` | `_OSTIMER` / `_PTIMER` | `383` / `570` |
| `__tmrServiceInterrupt__` / `_Disable_` | `_56cd7a` / `_56cd7a` | `_56cd7a` | `_56cd7a` | `_56cd7a` | `404` / `521` |

#### F. `GpuArch` (`gpuarchGetSystemPhysAddrWidth` .. `gpuarchSupportsIgpuRg`, `EXT:/src/nvidia/generated/g_gpu_arch_nvoc.c:141-192` & `g_gpu_arch_nvoc.h:181-199`)

| Method Slot (`GpuArch`) | `GB20B` (74) | `GB10B` (63) | `GB202` (69) | `GB100` / `GB102` | Citation |
|---|---|---|---|---|---|
| `__gpuarchGetSystemPhysAddrWidth__` | **`gpuarchGetSystemPhysAddrWidth_GB10B`** (`41`) | `_GB10B` (`41`) | discrete | discrete | `g_gpu_arch_nvoc.c:141-158` |
| `__gpuarchGetDmaAddrWidth__` | **`gpuarchGetDmaAddrWidth_4a4dee`** (stub `0`) | `gpuarchGetDmaAddrWidth_GB10B` (`40`) | `_4a4dee` (`0`) | `_4a4dee` (`0`) | `g_gpu_arch_nvoc.c:160-169`, `g_gpu_arch_nvoc.h:181-183` |
| `__gpuarchIsZeroFb__` | **`gpuarchIsZeroFb_cbe027`** (`NV_TRUE`) | `_cbe027` (`NV_TRUE`) | `NV_FALSE` | `NV_FALSE` | `g_gpu_arch_nvoc.c:171-180` |
| `__gpuarchSupportsIgpuRg__` | **`gpuarchSupportsIgpuRg_491d52`** (`NV_FALSE`) | `NV_TRUE` | `NV_FALSE` | `NV_FALSE` | `g_gpu_arch_nvoc.c:183-192`, `g_gpu_arch_nvoc.h:193-199` |

---

## 2. `nvidia.ko` OS Interface, IOCTL Dispatch & DMA Width Split

### 2.1 Module Init -> PCI Probe -> First Open -> Adapter Init & Teardown Lifecycle

1. **Module Load (`KO:/nvidia/nv.c:824-999, 6311`):**
   - `module_init(nvidia_init_module)` (`:6311`) executes `nvidia_init_module()` (`:824-999`):
     1. Initializes memory debugger, procfs, and capability nodes: `nv_memdbg_init()` (`:833`), `nv_procfs_init()` (`:835`), `nv_caps_root_init()` (`:842`), `nv_caps_imex_init()` (`:849`).
     2. Calls `nv_module_init(&sp)` (`:856`, defined `:678-731`): `nv_module_resources_init` (`:682`), `nv_cap_drv_init` (`:688`), `nvlink_drivers_init` (`:695`), `rm_init_rm(*sp)` (`:704` -> `EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:2548-2562` calling `RmInitRm()`), and `nv_module_state_init(*sp)` (`:711`, defined `:540-593`, setting up `nv_ctl_device`, `nv_kthread_q`, `nv_deferred_close_kthread_q`, `nv_linux_devices_lock`, `nv_system_pm_lock`).
     3. Calls `nv_drivers_init()` (`:871`, defined `:636-660`) -> `nv_pci_register_driver()` (`KO:/nvidia/nv-pci.c:2222-2229`) -> `pci_register_driver(&nv_pci_driver)` (`nv_pci_driver` at `KO:/nvidia/nv-pci.c:2198-2211` with `.id_table = nv_pci_table`, `.probe = nv_pci_probe`, `.remove = nv_pci_remove`, `.driver.pm = &nv_pm_ops`).
     4. Calls `nv_uvm_init()` (`:943`), then registers two character devices sharing `nvidia_fops` (`KO:/nvidia/nv.c:236-246`):
        - `nv_register_chrdev(0, NV_MINOR_DEVICE_NUMBER_REGULAR_MAX + 1, &nv_linux_devices_cdev, "nvidia", &nvidia_fops)` (`:956-957`, `/dev/nvidia0`..N).
        - `nv_register_chrdev(NV_MINOR_DEVICE_NUMBER_CONTROL_DEVICE, 1, &nv_linux_control_device_cdev, "nvidiactl", &nvidia_fops)` (`:963-964`, `/dev/nvidiactl`, minor `255`).
2. **PCI Probe & BAR0 Registration (`KO:/nvidia/nv-pci.c:1302-1946`):**
   - `nv_pci_probe`:
     1. Rejects VFs unless KVM vGPU (`:1324-1350`); calls `rm_is_supported_pci_device` (`:1357-1370`).
     2. Calls `pci_enable_device(pci_dev)` (`:1374`) and `nv_pci_validate_bars(pci_dev, /* only_bar0 = */ NV_TRUE)` (`:1392`, defined `:1249-1299`).
     3. Reserves BAR0 MMIO via `request_mem_region(NV_PCI_RESOURCE_START(pci_dev, regs_bar_index), NV_PCI_RESOURCE_SIZE(pci_dev, regs_bar_index), nv_device_name)` (`:1395-1397`, with `regs_bar_index = nv_bar_index_to_os_bar_index(pci_dev, NV_GPU_BAR_INDEX_REGS)` at `:1316-1317`, i.e., `0x24000000`, `64 MiB`).
     4. Allocates `nv_linux_state_t *nvl` (`:1410`), sets `nv = NV_STATE_PTR(nvl)` (`:1417`), populates `nv->bars[NV_GPU_BAR_INDEX_REGS]` (`offset = 0x10`, `cpu_address`, `size`, `:1419-1431`), sets `nv->regs = &nv->bars[NV_GPU_BAR_INDEX_REGS]` (`:1432`), and binds `nv->dma_dev = &nvl->dma_dev` (`:1448`).
     5. Calls `rm_is_supported_device(sp, nv)` (`:1460` -> `EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:3504-3569`, temporarily mapping `os_page_size` via `osMapKernelSpace` to read `NV_PMC_BOOT_0`, `NV_PMC_BOOT_1`, `NV_PMC_BOOT_42` and resolve `halmgrGetHalForGpu`).
     6. Calls `rm_init_private_state(sp, nv)` (`:1464` -> `RmInitPrivateState` at `EXT:/src/nvidia/arch/nvalloc/unix/src/osinit.c:1453-1546`, body `:1471-1545`: maps BAR0 page via `os_map_kernel_space`, reads boot registers, calls `gpumgrGetGpuArch` + `nv_set_dma_address_size`, sets `pNv->is_tegra_pci_igpu = !NV_IS_SOC_DISPLAY_DEVICE(pNv) && gpuarchIsZeroFb(pGpuArch)` at `:1532`).
     7. Because `nv->is_tegra_pci_igpu == NV_TRUE`, `:1470-1473` and `:1486-1506` skip full-BAR validation and BAR1/BAR2 aperture setup; `nv->fb = &nv->bars[NV_GPU_BAR_INDEX_FB]` (`:1508`, zeroed).
     8. Checks `nv->ats_support = pci_ats_supported(nvl->pci_dev)` (`:1515`) and enables `iommu_dev_enable_feature(nvl->dev, IOMMU_DEV_FEAT_SVA)` (`:1529`).
     9. Calls `pci_set_master(pci_dev)` (`:1557`), `nv_clk_get_handles(nv)` (`:1555`, unchecked return), `nv_linux_add_device_locked(nvl)` (`:1604`), procfs registration (`:1617`), firmware setup (`:1622`), `nv_pci_tegra_register_devfreq` (`:1651`), dynamic PM init (`:1664`), `rm_notify_gpu_addition` (`:1669`), and `nvidia_modeset_probe` (`:1673`).
   - Kernel MMIO mapping primitive: `os_map_kernel_space` (`KO:/nvidia/os-interface.c:975-1024`) calls `nv_ioremap_nocache` / `nv_ioremap_wc` / `nv_ioremap_cache` (`KO:/common/inc/nv-linux.h:390-431` wrapping Linux `ioremap` / `ioremap_wc` / `ioremap_cache`); `nv_pci_tegra_register_devfreq` uses `devm_ioremap` (`nv-pci.c:856`).
3. **First Open -> `nv_start_device` -> `rm_init_adapter` & Teardown (`KO:/nvidia/nv.c`, `KO:/nvidia/nv-pci.c`):**
   - First `open("/dev/nvidia0")` (`nvidia_open`, `KO:/nvidia/nv.c:1816`) -> `nv_open_device_for_nvlfp` (`:1650-1665`) -> `nv_start_device(nv, sp)` (`:1329-1514`): allocates device stacks (`:1380`), configures MSI-X (`:1393-1396`, `nv_request_msix_irq` at `:1431`), sets up `bottom_half_q` & `nvl->queue.nvk` (`:1455-1464`), calls `rm_init_adapter(sp, nv)` (`:1476` -> `EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:1638-1675`, acquiring `rmapiLockAcquire` and invoking `RmInitAdapter(pNv)`), notifies UVM via `nv_uvm_notify_start_device(uuid)` (`:1491`), and sets `NV_FLAG_OPEN` (`:1501`).
   - Last close teardown: `nvidia_close` (`nv.c:2208`) -> `nvidia_close_callback` (`nv.c:2123`) -> `nv_close_device` (`nv.c:2099`) -> `nv_stop_device` (`nv.c:2028`): notifies UVM (`nv_uvm_notify_stop_device`, `:2047`), calls `nv_shutdown_adapter` (`nv.c:1951-2022` -> `rm_disable_adapter` `:1955`, stops kthread queues, frees MSI-X IRQs, calls `rm_shutdown_adapter` `:2004` -> `osapi.c:1711-1733` -> `RmShutdownAdapter(pNv)`).
   - PCI removal (`nv_pci_remove`, `KO:/nvidia/nv-pci.c:1711-1903`): disables SVA (`:1755`), `nv_linux_stop_open_q` (`:1772`), `rm_notify_gpu_removal` (`:1780`), waits for `usage_count == 0`, runs `nv_shutdown_adapter` (`:1866`) if open/persistent, `rm_free_private_state` (`:1886`), `release_mem_region` (`:1887-1888`), `NV_PCI_DISABLE_DEVICE` (`:1894`), `NV_KFREE(nvl)` (`:1895`).

### 2.2 Core OS-Layer Structures (`KO:/common/inc/nv.h`, `KO:/common/inc/nv-linux.h`)

| Struct | Definition Site | Key Fields & Role |
|---|---|---|
| `nv_aperture_t` | `KO:/common/inc/nv.h:289-296` | `NvU64 cpu_address`, `NvU64 size`, `NvU32 offset`, `NvU32 *map`, `nv_phwreg_t map_u` |
| `nv_state_t` | `KO:/common/inc/nv.h:432-601` | `priv`, `os_state`, `flags`, `pci_info`, `subsystem_id`, `subsystem_vendor`, `gpu_id`, `iovaspace_id`, `bars[NV_GPU_NUM_BARS]` (`3`: `REGS=0`, `FB=1`, `IMEM=2`, `nv.h:284-287`), `regs`, `fb`, `ud`, `interrupt_line`, `soc_is_hfrp_supported`, `dma_mask`, `dma_dev` |
| `nv_linux_state_t` | `KO:/common/inc/nv-linux.h:1306-1487` | Embeds `nv_state_t nv_state` at offset 0 (`:1307`), `atomic64_t usage_count`, `struct device *dev`, `struct pci_dev *pci_dev`, `sp[NV_DEV_STACK_COUNT]`, `ldata_lock`, `minor_num`, `bottom_half_q`, `msix_entries`, `struct nv_dma_device dma_dev` (`:1449`) |
| `nv_dma_device_t` | `KO:/common/inc/nv-linux.h:1253-1260` | `addressable_range.{start, limit}` and `struct device *dev` |
| *`nv_io_device_t` (absent)* | — | **Does not exist** in `580.173.02` `KO:/` sources; `nv_linux_state_t` + `nv_dma_device_t` carry device & DMA state |

### 2.3 Character Devices, `mmap`, and IOCTL Dispatch Path

- **`nvidia_fops` (`KO:/nvidia/nv.c:236-246`):** `.poll = nvidia_poll`, `.unlocked_ioctl = nvidia_unlocked_ioctl`, `.compat_ioctl = nvidia_unlocked_ioctl`, `.mmap = nvidia_mmap`, `.open = nvidia_open`, `.release = nvidia_close`.
- **Node Split:**
  - `/dev/nvidiactl` (minor `255`): `nv_is_control_device(inode)` -> `nvidia_ctl_open` (`nv.c:3068-3093`, sets `NV_FLAG_OPEN | NV_FLAG_CONTROL`; does **not** power on or initialize GPU hardware) / `nvidia_ctl_close` (`KO:/nvidia/nv.c:3099-3164`).
  - `/dev/nvidia0` (minor `0`): `nvidia_open` (`nv.c:1816-1949`) -> `nv_open_device_for_nvlfp` (`nv.c:1711`, synchronous or deferred `open_q`) -> `nv_start_device` on first open.
- **`mmap` (`KO:/nvidia/nv-mmap.c:506-770`):** `nvidia_mmap` (`:738`) -> `nvidia_mmap_helper` (`:506`) requires `nvlfp->mmap_context.valid` (populated by `NV_ESC_RM_MAP_MEMORY` / `NV_ESC_RM_ALLOC_MEMORY` via `rm_create_mmap_context`):
  - `/dev/nvidia0`: maps BAR/MMIO pages (`VM_IO | VM_PFNMAP | VM_DONTEXPAND`, `:641`) via `nv_io_remap_page_range` (`:627`), using `NV_MEMORY_UNCACHED` for `IS_REG_OFFSET` (`:567-573`) or `IS_UD_OFFSET` (`:577-584`).
  - `/dev/nvidiactl`: maps system memory pages via `nvidia_mmap_sysmem` (`:708`, `VM_SHARED | VM_DONTEXPAND | VM_DONTDUMP`).
- **IOCTL Dispatch Chain:**
  1. `nvidia_unlocked_ioctl` (`KO:/nvidia/nv.c:2787-2794`) -> `nvidia_ioctl` (`KO:/nvidia/nv.c:2376-2785`).
  2. Extracts `arg_cmd = _IOC_NR(cmd)` and `arg_size = _IOC_SIZE(cmd)` (`nv.c:2404-2405`).
  3. **`NV_ESC_IOCTL_XFER_CMD` trampoline (`nv.c:2407-2435`):** if `arg_cmd == NV_ESC_IOCTL_XFER_CMD` (`211`), reads `nv_ioctl_xfer_t { cmd, size, ptr }` (`KO:/common/inc/nv-ioctl.h:47-52`) to allow payloads exceeding `_IOC_SIZE` up to `NV_ABSOLUTE_MAX_IOCTL_SIZE`.
  4. `switch (arg_cmd)` (`nv.c:2501-2762`) handles OS escapes directly; all others take `default:` (`nv.c:2758-2760`) -> `rm_ioctl(sp, nv, &nvlfp->nvfp, arg_cmd, arg_copy, arg_size)` (`EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:2762-2836`).
  5. `rm_ioctl` handles OS events (`NV_ESC_ALLOC_OS_EVENT`, `NV_ESC_FREE_OS_EVENT`, `NV_ESC_RM_GET_EVENT_DATA` at `osapi.c:2783-2823`), and forwards `default:` (`:2824-2830`) to `RmIoctl(pNv, nvfp, Command, pData, dataSize)` (`EXT:/src/nvidia/arch/nvalloc/unix/src/escape.c:293`).

| Escape Symbol | `_IOC_NR` | Allowed Node | Handler & Parameter Struct | Citation |
|---|---:|---|---|---|
| `NV_ESC_CARD_INFO` | `200` (`0xC8`) | ctl only | `nvidia_read_card_info` (`nv_ioctl_card_info_t`) | `KO:/common/inc/nv-ioctl-numbers.h:30-31`, `KO:/nvidia/nv.c:2523-2530` |
| `NV_ESC_REGISTER_FD` | `201` (`0xC9`) | any (`ctl_fd` must be ctl FD) | `RmIoctl` (`nv_ioctl_register_fd_t`) | `KO:/common/inc/nv-ioctl-numbers.h:32`, `KO:/common/inc/nv-ioctl.h:124-127`, `EXT:/src/nvidia/arch/nvalloc/unix/src/escape.c:844-927` (`:871-878`) |
| `NV_ESC_ALLOC_OS_EVENT` | `206` (`0xCE`) | any | `rm_ioctl` -> `allocate_os_event` (`nv_ioctl_alloc_os_event_t`) | `KO:/common/inc/nv-ioctl-numbers.h:33`, `EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:2783-2800` |
| `NV_ESC_FREE_OS_EVENT` | `207` (`0xCF`) | any | `rm_ioctl` -> `free_os_event` (`nv_ioctl_free_os_event_t`) | `KO:/common/inc/nv-ioctl-numbers.h:34`, `osapi.c:2802-2814` |
| `NV_ESC_STATUS_CODE` | `209` (`0xD1`) | ctl only (`NV_CTL_DEVICE_ONLY`) | `RmIoctl` (`nv_ioctl_status_code_t`) | `KO:/common/inc/nv-ioctl-numbers.h:35`, `KO:/common/inc/nv-ioctl.h:93`, `escape.c:688-714` (`:699`) |
| `NV_ESC_CHECK_VERSION_STR` | `210` (`0xD2`) | ctl only | `rm_perform_version_check` (`nv_ioctl_rm_api_version_t`) | `KO:/common/inc/nv-ioctl-numbers.h:36`, `KO:/nvidia/nv.c:2599-2606` |
| `NV_ESC_IOCTL_XFER_CMD` | `211` (`0xD3`) | any | Unwraps `nv_ioctl_xfer_t` in `nvidia_ioctl` | `KO:/common/inc/nv-ioctl-numbers.h:37`, `KO:/nvidia/nv.c:2407-2435` |
| `NV_ESC_ATTACH_GPUS_TO_FD` | `212` (`0xD4`) | ctl only | Pins GPU fds via `nvidia_dev_get` (`NvU32[]`) | `KO:/common/inc/nv-ioctl-numbers.h:38`, `KO:/nvidia/nv.c:2533-2597` |
| `NV_ESC_QUERY_DEVICE_INTR` | `213` (`0xD5`) | dev only | Reads `*(nv->regs->map + (NV_RM_DEVICE_INTR_ADDRESS >> 2))` | `KO:/common/inc/nv-ioctl-numbers.h:39`, `KO:/nvidia/nv.c:2503-2520` |
| `NV_ESC_SYS_PARAMS` | `214` (`0xD6`) | ctl only | Sets `numa_memblock_size` (`nv_ioctl_sys_params_t`) | `KO:/common/inc/nv-ioctl-numbers.h:40`, `KO:/nvidia/nv.c:2608-2632` |
| `NV_ESC_NUMA_INFO` / `SET_NUMA_STATUS` | `215` / `216` | dev only | `rm_get_gpu_numa_info` / `nv_set_numa_status` | `KO:/common/inc/nv-ioctl-numa.h:44-45`, `KO:/nvidia/nv.c:2634-2739` |
| `NV_ESC_EXPORT_TO_DMABUF_FD` | `217` (`0xD9`) | dev only | `nv_dma_buf_export` (`nv_ioctl_export_to_dma_buf_fd_t`) | `KO:/common/inc/nv-ioctl-numbers.h:41`, `KO:/nvidia/nv.c:2741-2756` |
| `NV_ESC_WAIT_OPEN_COMPLETE` | `218` (`0xDA`) | any | Returns `nvlfp->open_rc` / `adapter_status` | `KO:/common/inc/nv-ioctl-numbers.h:42`, `KO:/nvidia/nv.c:2456-2469` |
| `NV_ESC_RM_ALLOC_MEMORY` | `0x27` (`39`) | dev only | `Nv01AllocMemoryWithSecInfo` / `RmAllocOsDescriptor` (`nv_ioctl_nvos02_parameters_with_fd`) | `EXT:/src/nvidia/arch/nvalloc/unix/include/nv_escape.h:27`, `escape.c:314-363` |
| `NV_ESC_RM_ALLOC_OBJECT` | `0x28` (`40`) | ctl only | `Nv01AllocObjectWithSecInfo` (`NVOS05_PARAMETERS`) | `nv_escape.h:28`, `escape.c:365-379` |
| `NV_ESC_RM_FREE` | `0x29` (`41`) | ctl only | `Nv01FreeWithSecInfo` (`NVOS00_PARAMETERS`) | `nv_escape.h:29`, `escape.c:432-453`, `nvos.h:160-166` |
| `NV_ESC_RM_CONTROL` | `0x2A` (`42`) | ctl only | `Nv04ControlWithSecInfo` (`NVOS54_PARAMETERS`, **`32 B`**) | `nv_escape.h:30`, `escape.c:716-778`, `EXT:/src/common/sdk/nvidia/inc/nvos.h:2229-2238` |
| `NV_ESC_RM_ALLOC` | `0x2B` (`43`) | ctl (except events) | `Nv04AllocWithSecInfo` (`NVOS21_PARAMETERS`) / `Nv04AllocWithAccessSecInfo` (`NVOS64_PARAMETERS`, `44 B` fields / `48 B` aligned w/ 8-byte `NV_ALIGN_BYTES(8)` tail padding) | `nv_escape.h:31`, `escape.c:381-430`, `EXT:/src/common/sdk/nvidia/inc/nvos.h:462-488` (`:477-488`) |
| `NV_ESC_RM_DUP_OBJECT` | `0x34` (`52`) | ctl only (`NV_CTL_DEVICE_ONLY`) | `Nv04DupObjectWithSecInfo` (`NVOS55_PARAMETERS`) | `nv_escape.h:34`, `escape.c:656-670` (`:666`) |
| `NV_ESC_RM_SHARE` | `0x35` (`53`) | ctl only (`NV_CTL_DEVICE_ONLY`) | `Nv04ShareWithSecInfo` (`NVOS57_PARAMETERS`) | `nv_escape.h:35`, `escape.c:672-686` (`:682`) |
| `NV_ESC_RM_I2C_ACCESS` | `0x39` (`57`) | dev only (`NV_ACTUAL_DEVICE_ONLY`) | `Nv04I2CAccessWithSecInfo` (`NVOS_I2C_ACCESS_PARAMS`) | `nv_escape.h:38`, `escape.c:475-489` (`:485`) |
| `NV_ESC_RM_IDLE_CHANNELS` | `0x41` (`65`) | ctl only (`NV_CTL_DEVICE_ONLY`) | `Nv04IdleChannelsWithSecInfo` (`NVOS30_PARAMETERS`) | `nv_escape.h:39`, `escape.c:491-505` (`:501`) |
| `NV_ESC_RM_VID_HEAP_CONTROL` | `0x4A` (`74`) | ctl only | `NVOS32_PARAMETERS` | `nv_escape.h:40`, `escape.c:455` |
| `NV_ESC_RM_ACCESS_REGISTRY` | `0x4D` (`77`) | ctl only (`NV_CTL_DEVICE_ONLY`) | `rm_access_registry` (`NVOS38_PARAMETERS`) | `nv_escape.h:41`, `escape.c:566-590` (`:576`) |
| `NV_ESC_RM_MAP_MEMORY` | `0x4E` (`78`) | ctl only | `Nv04MapMemoryWithSecInfo` + `rm_create_mmap_context` (`nv_ioctl_nvos33_parameters_with_fd`) | `nv_escape.h:42`, `escape.c:507-548`, `nvos.h:1844-1854` |
| `NV_ESC_RM_UNMAP_MEMORY` | `0x4F` (`79`) | ctl only | `Nv04UnmapMemoryWithSecInfo` (`NVOS34_PARAMETERS`) | `nv_escape.h:43`, `escape.c:550-564`, `nvos.h:1861-1869` |
| `NV_ESC_RM_GET_EVENT_DATA` | `0x52` (`82`) | any | `rm_ioctl` -> `get_os_event_data` (`NVOS41_PARAMETERS`) | `nv_escape.h:44`, `osapi.c:2809-2823` |
| `NV_ESC_RM_ALLOC_CONTEXT_DMA2` | `0x54` (`84`) | ctl only (`NV_CTL_DEVICE_ONLY`) | `Nv04AllocContextDmaWithSecInfo` (`NVOS39_PARAMETERS`) | `nv_escape.h:45`, `escape.c:592-606` (`:602`) |
| `NV_ESC_RM_MAP_MEMORY_DMA` / `UNMAP` | `0x57` / `0x58` | ctl only | `Nv04MapMemoryDmaWithSecInfo` (`NVOS46`) / `Unmap` (`NVOS47`) | `nv_escape.h:47-48`, `escape.c:624-654` |
| `NV_ESC_RM_BIND_CONTEXT_DMA` | `0x59` (`89`) | ctl only (`NV_CTL_DEVICE_ONLY`) | `Nv04BindContextDmaWithSecInfo` (`NVOS49_PARAMETERS`) | `nv_escape.h:49`, `escape.c:608-622` (`:618`) |
| `NV_ESC_RM_UPDATE_DEVICE_MAPPING_INFO` | `0x5E` (`94`) | ctl only (`NV_CTL_DEVICE_ONLY`) | `rm_update_device_mapping_info` (`NVOS56_PARAMETERS`) | `nv_escape.h:52`, `escape.c:780-803` (`:792`) |
| `NV_ESC_RM_LOCKLESS_DIAGNOSTIC` | `0x5F` (`95`) | ctl only (`NV_CTL_DEVICE_ONLY` `:815`, root `:817-821`) | `cliresCtrlCmdNvdGetNvlog{Info,BufferInfo,}_IMPL` (`NV_LOCKLESS_DIAGNOSTIC_PARAMS`) | `nv_escape.h:53`, `escape.c:805-842`, `EXT:/src/nvidia/arch/nvalloc/unix/include/nv-ioctl-lockless-diag.h:40` |

  - **Header-only unhandled RM escapes (`NV_ESC_RM_CONFIG_GET`, `NV_ESC_RM_CONFIG_SET`, `NV_ESC_RM_CONFIG_GET_EX`, `NV_ESC_RM_CONFIG_SET_EX`, `NV_ESC_RM_ADD_VBLANK_CALLBACK`, `NV_ESC_RM_EXPORT_OBJECT_TO_FD`, `NV_ESC_RM_IMPORT_OBJECT_FROM_FD`, `EXT:/src/nvidia/arch/nvalloc/unix/include/nv_escape.h:32-33,36-37,46,50-51`):** `7` escapes are declared in `nv_escape.h` with no switch `case` in `osapi.c:2781-2831` or `escape.c:312-934`, falling through to `default:` (`escape.c:929-933` -> `goto done;`, returning `rmStatus = NV_ERR_GENERIC` initialized at `escape.c:301`): `NV_ESC_RM_CONFIG_GET` (`0x32` / `50`, `:32`), `NV_ESC_RM_CONFIG_SET` (`0x33` / `51`, `:33`), `NV_ESC_RM_CONFIG_GET_EX` (`0x37` / `55`, `:36`), `NV_ESC_RM_CONFIG_SET_EX` (`0x38` / `56`, `:37`), `NV_ESC_RM_ADD_VBLANK_CALLBACK` (`0x56` / `86`, `:46`), `NV_ESC_RM_EXPORT_OBJECT_TO_FD` (`0x5C` / `92`, `:50`), and `NV_ESC_RM_IMPORT_OBJECT_FROM_FD` (`0x5D` / `93`, `:51`).

### 2.4 41-Bit vs 40-Bit DMA Address Width Split

1. **Hardware Constant & `GB10B` Functions:**
   - `EXT:/src/common/inc/swref/published/blackwell/gb10b/hwproject.h:27`: `#define NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS 41`.
   - `EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_arch_gb10b.c:27-42`:
     - `gpuarchGetSystemPhysAddrWidth_GB10B()` returns `41`.
     - `gpuarchGetDmaAddrWidth_GB10B()` returns `41 - 1 = 40` (`"to make sure that the Instance Block allocations happen within the 40-bit range"`).
2. **`GB20B` NVOC Stub Fallback to 41-Bit:**
   - `EXT:/src/nvidia/generated/g_gpu_arch_nvoc.c:141-158` binds `gpuarchGetSystemPhysAddrWidth_GB10B` (`41`) for `GB10B | GB20B | GB20C` (`:146-149`).
   - `EXT:/src/nvidia/generated/g_gpu_arch_nvoc.c:160-169` binds `gpuarchGetDmaAddrWidth_GB10B` (`40`) **only** for `GB10B` (`:161-163`), leaving `GB20B` on the `else` branch -> `gpuarchGetDmaAddrWidth_4a4dee` (stub returning `0`, `EXT:/src/nvidia/generated/g_gpu_arch_nvoc.h:181-183`).
   - Consequently, `EXT:/src/nvidia/arch/nvalloc/unix/src/osinit.c:1525-1530` executes:
     ```c
     dmaAddrWidth = gpuarchGetDmaAddrWidth(pGpuArch); // 0 on GB20B
     if (dmaAddrWidth == 0)
         dmaAddrWidth = gpuarchGetSystemPhysAddrWidth(pGpuArch); // 41 on GB20B
     nv_set_dma_address_size(pNv, dmaAddrWidth);
     ```
   - `nv_set_dma_address_size` (`KO:/nvidia/nv.c:3168-3189`) sets `nvl->dma_dev.addressable_range.limit = (1ULL << 41) - 1` (`0x1ffffffffff`) and updates `dma_set_mask` / `dma_set_coherent_mask`; `nv_count_bits(pci_dev->dma_mask)` (`KO:/nvidia/nv-procfs.c:154-156`) prints `DMA Size: 41 bits` / `DMA Mask: 0x1ffffffffff`.
3. **40-Bit Flush-Buffer WAR & `arm-smmu-v3` `oas 40-bit`:**
   - In `EXT:/src/nvidia/src/kernel/gpu/mem_sys/arch/maxwell/kern_mem_sys_gm107.c:267-323`, if a sysmem flush buffer allocates above 40 bits (`dmaWindowEndAddr`), RM temporarily drops the OS DMA mask via `osDmaSetAddressSize(pGpu->pOsGpuInfo, flushBufferDmaAddressSize)` (`:313` -> `EXT:/src/nvidia/arch/nvalloc/unix/src/os.c:859-865` -> `nv_set_dma_address_size`), allocates, and restores `gpuSysPhysAddrWidth` (`41`, `:322`; `vgpuGspSetupBuffers` at `EXT:/src/nvidia/src/kernel/vgpu/rpc.c:1500` also uses `gpuarchGetSystemPhysAddrWidth_HAL`).
   - Live `spark` `dmesg` confirms the hardware SMMU enforces a 40-bit Output Address Size: `arm-smmu-v3 arm-smmu-v3.{0,1,2}.auto: oas 40-bit (features 0x0196dfbf)`. Direct `grep` and `strings` across `KO:/`, `EXT:/`, `nvidia.ko`, `nvidia-uvm.ko`, and `nv-kernel.o_binary` prove `"Using 40-bit DMA addresses"` (pre-reboot `dmesg` `[40353.726745]`) is **not** emitted by NVIDIA driver sources/objects, but by the Linux kernel DMA/IOMMU layer (`dma-iommu` / `arm-smmu-v3` 40-bit OAS).

---

## 3. Bus, PCIe, BAR0, XTL & SoC Platform Paths

### 3.1 `KernelBif` & XTL PCIe Configuration Space (`000f:01:00.0`)

- **BAR0 Config-Space PRI Mirror (`NV_EP_PCFGM`):**
  - `kbifGetPciConfigSpacePriMirror_GH100` (`EXT:/src/nvidia/src/kernel/gpu/bif/arch/hopper/kernel_bif_gh100.c:593-604`) returns `DEVICE_BASE(NV_EP_PCFGM)` and span `DEVICE_EXTENT - DEVICE_BASE + 1`.
  - `EXT:/src/common/inc/swref/published/hopper/gh100/dev_xtl_ep_pri.h:26` defines `#define NV_EP_PCFGM 0x92FFF:0x92000` (4 KiB mirror at BAR0 `+ 0x92000`, also read by `gpuReadPassThruConfigReg_GH100` at `EXT:/src/nvidia/src/kernel/gpu/arch/hopper/kern_gpu_gh100.c:99-109`, read at `:106`).
- **Live `lspci -vvnn -s 000f:01:00.0` Capability Map vs Source Headers:**

| Config Offset | Capability / Register | Live `000f:01:00.0` Value | Source Definition & Notes |
|---|---|---|---|
| `0x000` | Vendor / Device | `10de:2e12` (rev `a1`), `subsys=10de:0000`, class `0x0300` | `NV_EP_PCFG_GPU_ID = 0x00000000` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_xtl_ep_pcfg_gpu.h:26-28`) |
| `0x010` | `BAR0` | `Memory at 24000000 (64-bit, prefetchable) [size=64M]` | Sole BAR (`BAR1`/`BAR2` absent) |
| `0x040` | Power Management v3 | `PMv3` | Standard PCI PM cap |
| `0x048` | MSI | `Enable- Count=1/16 Maskable+ 64bit+` | Inactive when driver unbound |
| `0x060` | PCI Express (v2) Endpoint | `MaxPayload 256 B`, `ExtTag+`, `FLReset+`, `LnkCap: 2.5GT/s x16 ASPM L1`, `LnkSta: 2.5GT/s x1` | `NV_EP_PCFG_GPU_DEVICE_CAPABILITIES = 0x00000064` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_xtl_ep_pcfg_gpu.h:53-57`), `NV_EP_PCFG_GPU_DEVICE_CONTROL_STATUS = 0x00000068` (`:58-69`), `NV_EP_PCFG_GPU_LINK_CAPABILITIES = 0x0000006C` (`:73`), `NV_EP_PCFG_GPU_LINK_CONTROL_STATUS = 0x00000070` (`:74-75`), `NV_EP_PCFG_GPU_DEVICE_CONTROL_STATUS_2 = 0x00000088` (`:70-72`), `NV_EP_PCFG_GPU_DEVICE_CAPABILITIES_2 = 0x00000084` (`EXT:/src/common/inc/swref/published/blackwell/gb10b/dev_xtl_ep_pcfg_gpu.h:28-120`, `EXT:/src/common/inc/swref/published/blackwell/gb202/dev_xtl_ep_pcfg_gpu.h:35-47`) |
| `0x09C` | Vendor Specific | `Len=14` | — |
| `0x0B0` | MSI-X | `Enable- Count=9 Masked-` | `NV_EP_PCFG_GPU_MSIX_CAP_HEADER = 0x000000B0` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_xtl_ep_pcfg_gpu.h:76-78`); `kbifInitXveRegMap_GA102` (`kernel_bif_ga102.c:47-85`) allocates `bufMsixTable` using `kbifGetMSIXTableVectorControlSize_GH100` (`kernel_bif_gb100.c:1092-1098`) |
| `0x100`–`0x188` | Extended Caps | `Secondary PCIe` (`0x100`), `LTR` (`0x12c`), `DLF` (`0x14c`), `16.0 GT/s` (`0x158`), `Cap 0x2a` (`0x188`) | — |
| `0x1B8` | AER (v2) | `UESta=0x1BC`, `CESta=0x1C8` | `NV_EP_PCFG_GPU_UNCORRECTABLE_ERROR_STATUS = 0x000001BC` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_xtl_ep_pcfg_gpu.h:82-88`), `NV_EP_PCFG_GPU_CORRECTABLE_ERROR_STATUS = 0x000001C8` (`:89-95`) |
| `0x200`–`0x290` | Extended Caps | `Lane Margining` (`0x200`), `ARI` (`0x248`), `L1 PM Substates` (`0x290`) | — |
| `0x2A4` (`+0x10=0x2B4`) | VSEC (`ID=0001 Rev=1 Len=014`) | `NV_EP_PCFG_GPU_VSEC_DEBUG_SEC = 0x000002B4` | `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_xtl_ep_pcfg_gpu.h:27-34` (`NV_EP_PCFG_GPU_VSEC_DEBUG_SEC_FAULT_ERROR` `15:0`, `NV_EP_PCFG_GPU_VSEC_DEBUG_SEC_IFF_POS` `22:16`) |
| `0x2E0` | ATS (v1) | `ATSCtl: Enable+`, Invalidate Queue Depth `00` | Required for coherent SVA/ATS |
| `0x2E8` | PASID (v1) | `Max PASID Width: 14`, `PASIDCtl: Enable+` | 14-bit PASID space |
| `0x2F0` | DSN | `00-00-00-00-00-2d-b0-48` | Device Serial Number |

- **Critical Config-Offset Relocation Subtlety (`0x64` vs `0x84`):**
  `kbifReadPcieCplCapsFromConfigSpace_GB100` (`EXT:/src/nvidia/src/kernel/gpu/bif/arch/blackwell/kernel_bif_gb100.c:1126-1160`) reads `GPU_BUS_CFG_CYCLE_RD32(pGpu, NV_PF0_DEVICE_CAPABILITIES_2, &deviceCaps2)` (`0x64` in `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_pcfg_pf0.h:188`), assuming `gpuReadBusConfigCycle_GB100` (`kern_gpu_gb100.c:359-395`) will relocate PCIe capability offsets dynamically via `_gpuFindPcieRegAddr_GB100` (`kern_gpu_gb100.c:239-295`). However, `GB20B` binds `gpuReadBusConfigCycle_GM107` (`EXT:/src/nvidia/generated/g_gpu_nvoc.c:1245`), which passes `hwDefAddr` straight to `osPciReadDword(pGpu->hPci, hwDefAddr)` (`kern_gpu_gm107.c:114`) **without** capability relocation. On live `000f:01:00.0`, the PCIe capability starts at `0x60`, so `0x64` is `DevCap` while **`DevCap2`** (`NV_EP_PCFG_GPU_DEVICE_CAPABILITIES_2` at `0x84`, `EXT:/src/common/inc/swref/published/blackwell/gb10b/dev_xtl_ep_pcfg_gpu.h:28`, `EXT:/src/common/inc/swref/published/blackwell/gb202/dev_xtl_ep_pcfg_gpu.h:35`; note `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_xtl_ep_pcfg_gpu.h:27-34` defines only `NV_EP_PCFG_GPU_VSEC_DEBUG_SEC = 0x2B4`). Independent drivers **must** walk the PCIe capability list dynamically from `0x34` rather than hardcoding `dev_pcfg_pf0.h` offsets.

### 3.2 `KernelBus`, Single-BAR0 `is_tegra_pci_igpu`, `NV_PRAMIN` & Sysmembar Flush

- **Single `64 MiB` BAR0 & IOMMU SVA (`osinit.c` -> `nv-pci.c`):**
  - `EXT:/src/nvidia/arch/nvalloc/unix/src/osinit.c:1532-1533`:
    `pNv->is_tegra_pci_igpu = !NV_IS_SOC_DISPLAY_DEVICE(pNv) && gpuarchIsZeroFb(pGpuArch);` (`NV_TRUE` on `GB20B`)
    `pNv->supports_tegra_igpu_rg = pNv->is_tegra_pci_igpu && gpuarchSupportsIgpuRg(pGpuArch);` (`NV_FALSE` on `GB20B`).
  - `KO:/nvidia/nv-pci.c:1470-1508`: because `nv->is_tegra_pci_igpu` is true, RM skips `nv_pci_validate_bars(pci_dev, NV_FALSE)` (`:1470-1473`) and skips BAR1/BAR2/BAR3 population (`:1486-1506`), leaving only `nv->bars[NV_GPU_BAR_INDEX_REGS]` (`64 MiB` @ `0x24000000`, `:1419-1432`) and zeroing `nv->fb` (`:1508`).
  - `KO:/nvidia/nv-pci.c:1514-1546`: probes `pci_ats_supported(nvl->pci_dev)` and enables `iommu_dev_enable_feature(nvl->dev, IOMMU_DEV_FEAT_SVA)` under `CONFIG_IOMMU_SVA`.
- **BAR0 Windowing (`NV_XAL_EP_BAR0_WINDOW` -> `NV_PRAMIN`):**
  - `EXT:/src/common/inc/swref/published/blackwell/gb10b/pri_nv_xal_ep.h:27-30`: `NV_XAL_EP_BAR0_WINDOW = 0x0010fd40` (`BASE` bits `24:0`, `SHIFT = 0x10`, i.e., `64 KiB` alignment covering 41-bit physical space via `base << 16`).
  - `EXT:/src/nvidia/src/kernel/gpu/bus/arch/blackwell/kern_bus_gb10b.c:39-86`: `kbusWriteBAR0WindowBase_GB10B` / `kbusReadBAR0WindowBase_GB10B` access `0x0010fd40`; `kbusValidateBAR0WindowBase_GB10B` checks `base <= DRF_MASK(NV_XAL_EP_BAR0_WINDOW_BASE)` (`0x1ffffff`).
  - `EXT:/src/common/inc/swref/published/blackwell/gb202/dev_ram.h:27` (and `gh100/dev_ram.h:26`): `NV_PRAMIN = 0x007FFFFF:0x00700000` (1 MiB BAR0 sliding window; `kern_bus_gh100.c:379-385` writes `addr >> 16` then accesses `0x00700000 + (addr & 0xffff)`).
- **Sysmembar Flush (`bFbFlushDisabled` + `kbusFlush_GB10B`):**
  - `EXT:/src/nvidia/src/kernel/gpu/bus/arch/maxwell/kern_bus_gm107.c:116-119`: when `PDB_PROP_GPU_ZERO_FB` is true, `kbusStatePreInitLocked_GM107` sets `pKernelBus->bFbFlushDisabled = NV_TRUE` (disabling dGPU VBAR2 FB pointer flush).
  - `EXT:/src/nvidia/src/kernel/gpu/bus/arch/blackwell/kern_bus_gb10b.c:98-110` (`kbusFlush_GB10B`): adds `BUS_FLUSH_VIDEO_MEMORY` before calling `kbusFlushSingle_HAL` (*"All memory in GB10B is local but we need to pass in VIDEO_MEMORY to have the kbusFlushSingle implementation do a sysmembar flush"*).
  - `kbusFlushSingle_GV100` (`EXT:/src/nvidia/src/kernel/gpu/bus/arch/volta/kern_bus_gv100.c:331-422`) performs `portAtomicMemoryFenceFull()` (`:356,362`), `MEM_RD32(pKernelBus->pReadToFlush)` (`:394`) / `virtualBar2` (`:403`), or `GPU_REG_RD32(pGpu, DRF_BASE(NV_PRAMIN))` (`:407-419`, `:418`) when `BUS_FLUSH_VIDEO_MEMORY_VIA_PRAMIN_WINDOW` is set.
  - Separately, `kbusSendSysmembarSingle_HAL` -> `kbusSendSysmembarSingle_GH100` (`EXT:/src/nvidia/src/kernel/gpu/bus/arch/hopper/kern_bus_gh100.c:2909-2965`, invoked via `EXT:/src/nvidia/src/kernel/gpu/bus/kern_bus.c:402` and `EXT:/src/nvidia/src/kernel/gpu/bus/arch/maxwell/kern_bus_gm107.c:3352`); it reads `NV_XAL_EP_UFLUSH_FB_FLUSH` (`0x0010f800`, `EXT:/src/common/inc/swref/published/hopper/gh100/pri_nv_xal_ep.h:34`) for `startToken` and polls `NV_XAL_EP_UFLUSH_FB_FLUSH_COMPLETED` until `STATUS != BUSY` or `((startToken - completedToken) & DRF_MASK(NV_XAL_EP_UFLUSH_FB_FLUSH_TOKEN)) > NV_XAL_EP_MEMOP_MAX_OUTSTANDING`.

### 3.3 SoC / Tegra Platform Boundary Audit (`KO:/` & `EXT:/`)

| Component | File & Lines | `GB20B` (`000f:01:00.0`) Behavior |
|---|---|---|
| `nv_pci_driver` | `KO:/nvidia/nv-pci.c:2198-2211` | **Active**: binds `000f:01:00.0` via `nv_pci_table[]` |
| `nv_pci_tegra_table[]` & devfreq | `KO:/nvidia/nv-pci.c:1077-1086, 1190-1201` | Lists **only** `0x10de:0x2b00` (`GB10B`), **missing `0x2e12`** (`GB20B`); `nv_pci_tegra_register_devfreq` sees `tegra_data == NULL` and returns `0` immediately |
| `nv_clk_get_handles` | `KO:/nvidia/nv-pci.c:1555`, `KO:/nvidia/nv-clk.c:208-252` | Unchecked call in `nv_pci_probe`: `devm_clk_bulk_get_all` sees `clk_count <= 0`, returns `NV_ERR_OBJECT_NOT_FOUND` harmlessly (unlike `nv-platform.c:979-985` which aborts with `-EPERM`) |
| `nv_platform_driver` | `KO:/nvidia/nv-platform.c:1350-1417` | **Inactive**: DT `of_device_id` matches only `"nvidia,tegra234-display"` / `"nvidia,tegra264-display"`; `/sys/bus/platform/drivers/nv_platform` does not exist on `spark` |
| `nv_bpmp_send_mrq` | `KO:/nvidia/nv-bpmp.c:58-106` | **Stubbed**: returns `NV_ERR_NOT_SUPPORTED` unless `CONFIG_TEGRA_BPMP && NV_SUPPORTS_PLATFORM_DEVICE` (uncalled by PCIe `GB20B`) |
| `nv_tegra_get_rm_interface_type`, `nv_tegra_dce_register_ipc_client`, `nv_tegra_dce_client_ipc_send_recv`, `nv_tegra_dce_unregister_ipc_client` | `KO:/nvidia/nv-ipc-soc.c:31, 111-142` | **Stubbed**: return `NV_ERR_NOT_SUPPORTED` without `NV_LINUX_PLATFORM_TEGRA_DCE_DCE_CLIENT_IPC_H_PRESENT` |
| `nv_get_syncpoint_aperture` | `KO:/nvidia/nv-host1x.c:29, 62-74` | **Stubbed**: returns `NV_ERR_NOT_SUPPORTED` without `NV_LINUX_NVHOST_H_PRESENT` |
| `RmPowerManagementTegra` | `EXT:/src/nvidia/arch/nvalloc/unix/src/power-management-tegra.c:31-94` | **Unused**: Tegra SoC platform suspend/hibernate path only |

---

## 4. Power, Clock, Timer, Reset & HFRP

### 4.1 `gpuPowerOn_GB20B` / `gpuPowerOff_GB20B` & Complete `KernelHFRP` ABI

- **Comparison vs dGPU JT ACPI `_DSM`:** Discrete GPUs bind `gpuPowerOn_KERNEL` / `gpuPowerOff_KERNEL` (`EXT:/src/nvidia/src/kernel/gpu/kern_gpu_power.c:251-325`), which invoke `osGC6PowerControl` (ACPI JT `_DSM` SBIOS rail control). `GB20B` lacks a dGPU PEX rail and binds `gpuPowerOn_GB20B` (`:196-236`) / `gpuPowerOff_GB20B` (`:249-288`) (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:196-288`, invoked e.g. from `gpuGc6EntryGpuPowerOff_IMPL` at `kern_gpu_power.c:223`), dispatching `HFRP_CMD_SOC_SET_DEVICE_POWER_STATE` (`303U`) over `KernelHFRP`.
- **Registry Gate (`EXT:/src/nvidia/src/kernel/gpu/hfrp/kernel_hfrp.c:382-406`, `EXT:/src/nvidia/interface/nvrm_registry.h:2905-2907`):**
  - `khfrpConstructEngine_IMPL` reads `"RmEnableDStateHfrp"` (`NV_REG_STR_RM_ENABLE_DSTATE_HFRP`). Only if `data32 == 1` (`_TRUE`) does it set `PDB_PROP_KHFRP_IS_ENABLED = NV_TRUE`; otherwise `khfrpStatePreInitLocked_IMPL`, `gpuPowerOn_GB20B`, and `gpuPowerOff_GB20B` immediately return `NV_OK` no-ops (and `khfrpPostCommandBlocking_IMPL` returns `NV_ERR_FEATURE_NOT_ENABLED` at `kernel_hfrp.c:791-795`).
- **Dynamic BAR0 Aperture Discovery (`kernel_hfrp.c:409-448, 506-543`, `kernel_hfrp.h:40-46, 100-112`):**
  - `khfrpStatePreInitLocked_IMPL` queries Physical RM (GSP) via `NV2080_CTRL_CMD_INTERNAL_GPU_GET_HFRP_INFO` to populate `khfrpPrivBase[5]` and `khfrpIntrCtrlReg[5]` (GSP owns the physical BAR0 PRI bases).
  - `khfrpIoApertureConstruct_IMPL` maps two `IoAperture` windows of size `HFRP_MAILBOX_ACCESS_RANGE = 0x200` on `DEVICE_INDEX_GPU`: aperture `0` at `khfrpPrivBase[HFRP_COMMAND_MAILBOX_INDEX]` (`HFRP_COMMAND_MAILBOX_INDEX_DISPLAY = 3`) and aperture `1` at `khfrpPrivBase[HFRP_RESPONSE_MAILBOX_INDEX]` (`HFRP_RESPONSE_MAILBOX_INDEX_DISPLAY = 4`, `kern_hfrp_common.h:30-38`).
  - `HFRP_REG_RD32` / `HFRP_REG_WR32` (`kernel_hfrp.h:106-112`) route `virtualAddr / 0x200` to `pAperture[0]` or `pAperture[1]`.
- **Two-Mailbox Register Layout (`EXT:/src/nvidia/inc/kernel/gpu/hfrp/kern_hfrp_common.h:41-67`, `kernel_hfrp.c:463-503`):**

| Mailbox | Virtual Offset | Register / Field | Width / Bits | Purpose |
|---|---:|---|---|---|
| Command (`pAperture[0]`) | `0x100` | `HFRP_IRQ_IN_SET_ADDR` | `BIT 0=RESET`, `BIT 1=DOORBELL` (`:84-85`) | Host writes `BIT 1` to ring HFRP doorbell |
| Command (`pAperture[0]`) | `0x104` | `HFRP_IRQ_OUT_SET_ADDR` | `BIT 0=RESET`, `BIT 1=DOORBELL` | HFRP asserts `BIT 1` when response ready |
| Command (`pAperture[0]`) | `0x108` | `HFRP_IRQ_IN_CLR_ADDR` | `BIT 0=RESET`, `BIT 1=DOORBELL` | Clear inbound IRQ |
| Command (`pAperture[0]`) | `0x10C` | `HFRP_IRQ_OUT_CLR_ADDR` | `BIT 0=RESET`, `BIT 1=DOORBELL` | Host writes `BIT 1` to ack response |
| Command (`pAperture[0]`) | `0x110` | `CMD_HEAD_PTR` | 1 byte | Producer write index into command ring |
| Command (`pAperture[0]`) | `0x111` | `RESP_TAIL_PTR` | 1 byte | Host consumer index for response ring |
| Command (`pAperture[0]`) | `0x114..0x1FF` | `CMD_BUFFER` | 236-byte ring (`HFRP_MAX_PAYLOAD_SIZE = 50U` at `kernel_hfrp.h:43`) | Command header + payload |
| Response (`pAperture[1]`) | `0x110 + 0x200` | `RESP_HEAD_PTR` | 1 byte | HFRP producer index for responses |
| Response (`pAperture[1]`) | `0x111 + 0x200` | `CMD_TAIL_PTR` | 1 byte | HFRP consumer index for commands |
| Response (`pAperture[1]`) | `(0x114..0x1FF) + 0x200` | `RESP_BUFFER` | 236-byte ring | Response header + payload |

- **Message Header, `303U` Command & Polling (`kern_hfrp_common.h:69-81`, `kern_hfrp_commands_responses.h:56-72`, `kernel_hfrp.c:750-845`):**
  - 4-byte header (`HFRP_MESSAGE_HEADER_BYTE_SIZE = 4U`): `SIZE [7:0]` (header + payload bytes), `SEQUENCE_ID [17:8]` (`0..0x3FE` allocated via 1024-bit bitmap `sequenceIdState[32]`; `0x3FF = HFRP_ASYNC_NOTIFICATION_SEQUENCEID_INDEX`), `INDEX_OR_STATUS [27:18]` (opcode on TX, 10-bit status on RX where `0U` = success).
  - `HFRP_CMD_SOC_SET_DEVICE_POWER_STATE = 303U` sends packed `#pragma pack(1)` 2-byte `CMD_SOC_SET_DEVICE_POWER_STATE_PARAMS { NvU8 deviceId; NvU8 powerState; }`:
    - `deviceId`: `0U = IGPU` (iGPU + Display), `1U = DLA`, `2U = HDA`
    - `powerState`: `0U = D0` (Power up), `1U = D3` (Power down)
  - `khfrpPostCommandBlocking_IMPL` allocates `sequenceId`, writes ring entry, advances `CMD_HEAD_PTR` (`0x110`), sets `BIT 1` of `HFRP_IRQ_IN_SET_ADDR` (`0x100`), and `khfrpPollOnIrqRm_IMPL` busy-polls `BIT 1` of `HFRP_IRQ_OUT_SET_ADDR` (`0x104`) with `osSpinLoop()` up to `GPU_TIMEOUT_DEFAULT`; `khfrpServiceEvent_IMPL` drains `RESP_BUFFER`, writes `BIT 1` to `HFRP_IRQ_OUT_CLR_ADDR` (`0x10C`), and re-drains to close any race.

### 4.2 `gpuHandleSecFault_GB20B` (`0x2B4`)

`gpuHandleSecFault_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:103-182`, wired at `g_gpu_nvoc.c:1411`) reads PCI config space `NV_EP_PCFG_GPU_VSEC_DEBUG_SEC` (`0x000002B4` from `gb20b/dev_xtl_ep_pcfg_gpu.h:27-34`) via `GPU_BUS_CFG_CYCLE_RD32` (`:115`), extracts `_FAULT_ERROR` (`15:0`) and `_IFF_POS` (`22:16`), and decodes all `NV_SYSCTRL_SEC_FAULT_BIT_POSITION_*` flags (`EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_boot.h:32-42`):
- Bits `2..12`: `2` `_SEC2_DCLS`, `3` `_SEC2_L5_WDT`, `4` `_GSP_DCLS`, `5` `_GSP_L5_WDT`, `6` `_PMU_DCLS`, `7` `_PMU_L5_WDT`, `8` `_GPMVDD_VMON`, `9` `_GPCVDD_VMON`, `10` `_SOC2GPU_SEC_FAULT_FUNCTION_LOCKDOWN_REQ`, `11` `_FUNCTION_LOCKDOWN`, `12` `_DEVICE_LOCKDOWN`.
- Per `:165-166`: *"After SEC_FAULT occurs, the GPU will only return SCPM dummy values until properly reset. Only cold reset will clear SEC_FAULT, not hot reset."* It then calls `osHandleGpuLost(pGpu)` (`:170`) and emits `NV2080_NOTIFIERS_SEC_FAULT_ERROR` (`:176-181`).

### 4.3 `OBJTMR` & `timer_gb10b.c`

- **Timer Registers (`EXT:/src/nvidia/src/kernel/gpu/timer/arch/turing/timer_tu102.c:135-160`, `EXT:/src/nvidia/generated/g_gpu_access_nvoc.h:258,269`, `EXT:/src/nvidia/generated/g_gpu_nvoc.c:1359`, `EXT:/src/nvidia/src/kernel/gpu/arch/turing/kern_gpu_tu102.c:92-100`, `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:39,616-619`):**
  - `tmrReadTimeLoReg_TU102` (`:142`) / `tmrReadTimeHiReg_TU102` (`:159`) call `GPU_VREG_RD32_EX` (`g_gpu_access_nvoc.h:258`), which reads `g->sriovState.virtualRegPhysOffset + a` for `NV_VIRTUAL_FUNCTION_TIME_0 = 0x30080` (`NSEC 31:5`) and `NV_VIRTUAL_FUNCTION_TIME_1 = 0x30084` (`NSEC 28:0`, `gb100/dev_vm.h:616-619`). On `GB20B`, `gpuGetVirtRegPhysOffset_TU102` (`g_gpu_nvoc.c:1359`, `kern_gpu_tu102.c:92-100`) returns `DRF_BASE(NV_VIRTUAL_FUNCTION_FULL_PHYS_OFFSET)` = **`0x00B80000`** (`gb100/dev_vm.h:39`) on non-SR-IOV PF, yielding true PF BAR0 offsets **`0x00BB0080`** and **`0x00BB0084`** (`0x00B80000 + 0x30080/0x30084`).
  - Separately, `tmrGetTimerBar0MapInfo_PTIMER` (`EXT:/src/nvidia/src/kernel/gpu/timer/timer_ptimer.c:175-188`) returns `*pBar0MapOffset = DRF_BASE(NV_PTIMER)` (`0x00009000`) and `*pBar0MapSize = DRF_SIZE(NV_PTIMER)` (`EXT:/src/common/inc/swref/published/turing/tu104/dev_timer.h:26`), distinct from `nvGpuOpsGetVaSpaceInfo` (`EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:2445-2447`), which maps `time0Offset` / `time1Offset` via `GPU_GET_VREG_OFFSET` (`g_gpu_access_nvoc.h:269`) -> **`0x00BB0080`** / **`0x00BB0084`**.
  - `NV_PTIMER_TIME_0 = 0x00009400` and `NV_PTIMER_TIME_1 = 0x00009410` are defined at `EXT:/src/common/inc/swref/published/volta/gv100/dev_timer.h:26-27`; `NV_PTIMER_TIME_0` / `NV_PTIMER_TIME_1` (`0x00009400`/`0x00009410`) and `NV_PTIMER_TIME_0_NSEC` (`31:5`) / `NV_PTIMER_TIME_1_NSEC` (`28:0`) are defined at `EXT:/src/common/inc/swref/published/maxwell/gm107/dev_timer.h:26-27,41-42` (no Blackwell `dev_timer.h` exists).
- **Read-Only Secure Timer Calibration (`EXT:/src/nvidia/src/kernel/gpu/timer/arch/blackwell/timer_gb10b.c:46-90`):**
  - `tmrSetCurrentTime_GB10B` (`:46-80`) **never writes PTIMER hardware** (*"Get the current secure timer value to calculate the offset to apply"*). It reads `osGetSystemTime` (`osTimeNs`), performs a hi-lo-hi latch read of the secure GPU timer (`gpuTimerNs`), asserts `gpuTimerNs < osTimeNs`, and stores `pTmr->sysTimerOffsetNs = osTimeNs - gpuTimerNs` in SW; `tmrGetPtimerOffsetNs_GB10B` (`:83-90`) returns that software delta.

### 4.4 Reset / FLR Hazard & Runtime D3 / S0ix Source Decision Chains

1. **Why RM Never Triggers PCIe FLR on `GB20B`:**
   - Although `000f:01:00.0` advertises `FLReset+` (`DevCap` bit 28) and `PDB_PROP_KBIF_FLR_HANDLED_BY_OS = NV_TRUE` (`g_kernel_bif_nvoc.c:346`), `kbifDoFunctionLevelReset_GH100` (`EXT:/src/nvidia/src/kernel/gpu/bif/arch/hopper/kernel_bif_gh100.c:950-959`) unconditionally skips the in-RM FLR sequence and calls `osDoFunctionLevelReset(pGpu)`, which returns `NV_ERR_NOT_SUPPORTED` (`EXT:/src/nvidia/src/kernel/os/os_stubs.c:517-522`).
   - On Linux (`KO:/nvidia/nv.c:1581-1589, 2006-2018`, `KO:/nvidia/os-pci.c:195-225`), `os_pci_trigger_flr` (`pcie_reset_flr(pdev, PCI_RESET_DO_RESET)`) runs **only** if `nv->flags & NV_FLAG_TRIGGER_FLR` is set.
   - `EXT:/src/nvidia/arch/nvalloc/unix/src/osinit.c:859-862` sets `NV_FLAG_TRIGGER_FLR` **only** when `PDB_PROP_GPU_TRIGGER_PCIE_FLR == NV_TRUE`. Per `g_gpu_nvoc.c:170-177`, that property is `NV_TRUE` on `GB10B` (`63`) and **`NV_FALSE` on `GB20B` (`74`)**. Furthermore, `nv_pci_driver` (`nv-pci.c:2198-2211`) registers no `.err_handler` or `.reset_done` callbacks. Because `GB20B` shares coherent fabric, SYSCTRL, clocks, and SMMU with the Grace CPU without an isolated discrete root switch, forced PCIe FLR risks destabilizing or rebooting the SoC.
2. **Why `/proc/driver/nvidia/gpus/000f:01:00.0/power` Reports `Runtime D3 status: Disabled by default`:**
   - `KO:/nvidia/nv-procfs.c:207-208` prints `power_info.dynamic_power_status` from `RmGetDynamicPowerManagementStatus` (`EXT:/src/nvidia/arch/nvalloc/unix/src/dynamic-power.c:2769-2799`).
   - `NV_REG_DYNAMIC_POWER_MANAGEMENT_DEFAULT = 3` (`KO:/nvidia/nv-reg.h:638`; `__NV_DYNAMIC_POWER_MANAGEMENT` entry at `KO:/nvidia/nv-reg.h:969`), parsed in `rmReadAndParseDynamicPowerRegkey` at `EXT:/src/nvidia/arch/nvalloc/unix/src/dynamic-power.c:735-775` (`:752`), `rm_is_system_notebook()` is `NV_FALSE` (`nv_is_chassis_notebook()` at `KO:/nvidia/nv.c:5981-5990` checks DMI `"9"`/`"10"`), and `nv->supports_tegra_igpu_rg` is **`NV_FALSE`** (`gpuarchSupportsIgpuRg_491d52` at `g_gpu_arch_nvoc.c:191`).
   - In `rm_init_dynamic_power_management` (`dynamic-power.c:865-873`), `(!bPr3AcpiMethodPresent && !nv->supports_tegra_igpu_rg)` is true, forcing `option = NV_REG_DYNAMIC_POWER_MANAGEMENT_NEVER` (`0`, `KO:/nvidia/nv-reg.h:635`, `dynamic-power.c:872`) while leaving `dynamic_power_regkey == NV_REG_DYNAMIC_POWER_MANAGEMENT_DEFAULT` (`3`). At `dynamic-power.c:2787-2796` (`:2791-2795`), that combination emits **`"Disabled by default"`** (and `RmGetGpuGcxSupport` at `:600-627` emits `"Not Supported"`).
3. **Why `S0ix Power Management` Reports `Platform Support: Supported / Status: Disabled`:**
   - `KO:/nvidia/nv-procfs.c:216-217` calls `nv_platform_supports_s0ix()` (`KO:/nvidia/nv.c:5800-5806`), which evaluates `(acpi_gbl_FADT.flags & ACPI_FADT_LOW_POWER_S0) != 0` -> `"Supported"` from Spark's FADT.
   - `KO:/nvidia/nv-procfs.c:218` prints `power_info.s0ix_status` (`pNvp->s0ix_pm_enabled ? "Enabled" : "Disabled"`, `dynamic-power.c:3069`).
   - `RmInitS0ixPowerManagement` (`EXT:/src/nvidia/arch/nvalloc/unix/src/dynamic-power.c:2847-2889`) returns early at `:2857` when `!nvp->b_mobile_config_enabled`, and even on mobile requires `bRtd3Support && bGC6Support && nv_platform_supports_s0ix()` plus `NV_REG_ENABLE_S0IX_POWER_MANAGEMENT == 1` (`__NV_ENABLE_S0IX_POWER_MANAGEMENT` / `NV_REG_ENABLE_S0IX_POWER_MANAGEMENT` defined at `KO:/nvidia/nv-reg.h:589-591`, defaulted to `0` via `NV_DEFINE_REG_ENTRY(__NV_ENABLE_S0IX_POWER_MANAGEMENT, 0)` at `:967` and exported via `NV_DEFINE_PARAMS_TABLE_ENTRY` at `:1035` as `NVreg_EnableS0ixPowerManagement`) -> **`"Disabled"`**.

---

## 5. Omega Driver (`vfio-pci` / Bare-Metal) Troubleshooting Takeaways

Crosswalked directly against Sections 1–4 and pure-Omega bring-up (`OMG:/native/gpu/aien_m16.om:4`, checking `GB20B BOOT_0=0x1bb000a1, BOOT_42=0x1bba1000`):

| Subsystem | Bring-Up / Troubleshooting Rule for Pure-Omega (`vfio-pci` / Bare-Metal) | Grounded Source Basis |
|---|---|---|
| **1. PCI ID & BAR Layout** | Match `10de:2e12` (ignore `subsys=0000` mismatch); map **only BAR0 (`64 MiB` @ `0x24000000`)**. Never expect BAR1/BAR2; use `NV_XAL_EP_BAR0_WINDOW` (`0x10fd40`, `base << 16`) + `NV_PRAMIN` (`0x700000..0x7FFFFF`) for windowed physical access if needed. | `g_nv_name_released.h:5481`, `osinit.c:1532`, `nv-pci.c:1470-1508`, `gb10b/pri_nv_xal_ep.h:27-30` |
| **2. DMA / SMMU Address Ceiling** | Treat **`40-bit` (`<= 0x00ffffffffff`)** as the hard safe ceiling for instance blocks, flush buffers, and SMMU mappings (`arm-smmu-v3` `oas 40-bit`), even though `NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS` is `41` and `GB20B` `osinit.c` sets `pci_dev->dma_mask = 0x1ffffffffff`. | `hwproject.h:27`, `kern_gpu_arch_gb10b.c:27-42`, `g_gpu_arch_nvoc.c:160-169`, `kern_mem_sys_gm107.c:313`, `dmesg` `oas 40-bit` |
| **3. Sysmem Coherency Barrier** | Do **not** look for dGPU FB BAR2 flushes (`bFbFlushDisabled=TRUE`). Trigger sysmem barriers via `NV_XAL_EP_UFLUSH_FB_FLUSH` (`0x10f800`) token polling (`kbusSendSysmembarSingle_GH100`). | `kern_bus_gm107.c:116-119`, `kern_bus_gb10b.c:98-110`, `kern_bus_gh100.c:2909-2965` |
| **4. PCIe Capability Discovery** | Always walk the PCIe capability list from `0x34` (live `000f:01:00.0` places PCIe cap at `0x60` -> `DevCap2` at `0x84`, `MSI-X` `9` vectors at `0xB0`, `VSEC_DEBUG_SEC` at `0x2B4`, `ATS` at `0x2E0`, `PASID` width `14` at `0x2E8`), or read BAR0 `NV_EP_PCFGM` (`0x92000..0x92FFF`). Never hardcode `gb100/dev_pcfg_pf0.h` offsets. | `kernel_bif_gb100.c:1126-1160`, `kern_gpu_gm107.c:114`, `gb10b/dev_xtl_ep_pcfg_gpu.h:28`, `gh100/dev_xtl_ep_pri.h:26` |
| **5. Zero Tegra DT / BPMP / CCF** | Ignore `nv-platform`, `nv-bpmp`, `nv-clk`, `nv-ipc-soc`, and `nv-host1x` completely; `0x2e12` is not even in `nv_pci_tegra_table[]`. | `nv-pci.c:1077-1086,1555`, `nv-platform.c:1350-1417`, `nv-bpmp.c:58-106` |
| **6. PTIMER Calibration** | Never write PTIMER registers; read PF BAR0 **`0x00BB0080`/`0x00BB0084`** (`virtualRegPhysOffset 0x00B80000` + `NV_VIRTUAL_FUNCTION_TIME_0/1` `0x30080`/`0x30084`) or `NV_PTIMER_TIME_0/1` (`0x9400`/`0x9410`) with a hi-lo-hi loop and track OS delta in SW (`sysTimerOffsetNs`). | `timer_gb10b.c:46-90`, `timer_tu102.c:135-160`, `g_gpu_access_nvoc.h:258,269`, `kern_gpu_tu102.c:92-100`, `gb100/dev_vm.h:39,616-619`, `gv100/dev_timer.h:26-27` |
| **7. Reset, `SEC_FAULT` & Power** | **Do not trigger PCIe FLR** (`PDB_PROP_GPU_TRIGGER_PCIE_FLR == NV_FALSE`; `osDoFunctionLevelReset` returns `NV_ERR_NOT_SUPPORTED`). On unexplained `0xFFFFFFFF` / SCPM dummy reads, check `NV_EP_PCFG_GPU_VSEC_DEBUG_SEC` (`0x2B4`, bits `2..12`) — a `SEC_FAULT` lockdown clears only via **cold reset**. Expect RTD3/S0ix disabled and `KernelHFRP` (`303U`) unused unless `RmEnableDStateHfrp=1`. | `g_gpu_nvoc.c:177`, `os_stubs.c:517-522`, `kern_gpu_gb20b.c:103-182`, `kernel_hfrp.c:382-406`, `dynamic-power.c:2769-2889` |
