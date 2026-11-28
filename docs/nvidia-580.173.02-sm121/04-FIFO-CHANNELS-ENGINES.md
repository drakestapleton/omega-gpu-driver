# 04 — FIFO, Channels, Engines & RMAPI Submission (`GB20B` / `SM121`)

**Scope & Target**: NVIDIA Open GPU Kernel Modules `580.173.02` (`20e4e6e`) for **`GB20B`** (`SM121` / Grace Blackwell GB10 Superchip, PCI `10de:2e12` at `000f:01:00.0`, `BOOT_0=0x1bb000a1`, `BOOT_42=0x1bba1000`, `ZERO_FB` + `ATS_SUPPORTED`), plus clean-room crosswalk against `OMG:/native/gpu/` and troubleshooting playbooks for independent pure-Omega drivers.

**Citation Roots**:
- `EXT:/<relpath>:<line>` — `~/workspace/_ext/open-gpu-kernel-modules-580.173.02/<relpath>`
- `KO:/<relpath>:<line>` — `/usr/src/nvidia-580.173.02/<relpath>` (verified identical to `EXT:/kernel-open/<relpath>`)
- `OMG:/<relpath>:<line>` — `<omega-helix>/<relpath>`

---

## 1. `GB20B` (`HalVarIdx 74`) FIFO & Channel NVOC HAL Composition

In NVOC chip-halspec dispatch (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:154-160`), **`GB20B`** (`arch == 0x1B && impl == 0xB`, `HAL_IMPL_GB20B` in `EXT:/src/nvidia/generated/g_hal.h:136,187`, `NV_PMC_BOOT_42_ARCHITECTURE_GB200` + `NV_PMC_BOOT_42_IMPLEMENTATION_B` in `EXT:/src/nvidia/generated/g_hal_archimpl.h:96`) is assigned **`pChipHal->__nvoc_HalVarIdx = 74`**.

Bitmask indexing in NVOC-generated tables (`chipHal_HalVarIdx == 74`):
- Word index: `(74 >> 5) == 2UL`
- Bit mask: `(1UL << (74 & 0x1f)) == (1UL << 10) == 0x00000400UL`
- `GB20B` matches word-2 masks `0x00000fe6UL` (`GB100..GB20C`), `0x00000fe0UL` (`GB202..GB20C`), and `0x00000c00UL` (`GB20B | GB20C`), and does **not** match `GB10B` (`HalVarIdx 63`, word `1`, bit `0x80000000UL`) unless `GB20B` is explicitly included in the `GB10B | GB20B | GB20C` mask (`0x00000c00UL` in word 2, as seen in `EXT:/src/nvidia/generated/g_kernel_channel_nvoc.c:1119-1121`).

This creates a **hybrid `GB20B` FIFO/Channel HAL profile**: `GB20B` inherits **`GB202`** host/doorbell/runlist/halt/fault-client semantics (NOT `GB10B` or `GB100`), while explicitly sharing **`GB10B`** USERD physical-address validation (`kchannelIsUserdAddrSizeValid_GB10B`) and **`GH100` / `GA10B` / `GA100` / `GV100` / `GM107`** usermode/instance-block/CHID mechanics.

### 1.1 `KernelFifo` Property Flags Initialized for `GB20B`

Source: `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:213-343`.

| Property / Field | Value on `GB20B` | Exact Citation | Operational Impact |
|---|---|---|---|
| `bUsePerRunlistChram` | `NV_TRUE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:228-230` | Disables pre-allocated USERD (`bDisablePreAllocatedUserD = NV_TRUE`), requires client-allocated USERD and explicit TSG `engineType` |
| `bIsPerRunlistChramSupportedInHw` | `NV_TRUE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:240-242` | Per-runlist CHRAM aperture (`ENGINE_INFO_TYPE_CHRAM_PRI_BASE`) |
| `bHostEngineExpansion` | `NV_TRUE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:252-254` | Ampere+ expanded host engine/runlist model |
| `bHostHasLbOverflow` | `NV_FALSE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:264-265` | No legacy LB overflow handling |
| `bSubcontextSupported` | `NV_TRUE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:270-272` | Supports VEID subcontexts (`FERMI_CONTEXT_SHARE_A` `0x9067`) |
| `bIsZombieSubctxWarEnabled` | `NV_TRUE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:282-284` | Zombie subcontext teardown WAR enabled |
| `bGuestGenenratesWorkSubmitToken` | `NV_TRUE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:294-296` | CPU-RM generates doorbell token locally without GSP-RM RPC |
| `bIsPbdmaMmuEngineIdContiguous` | `NV_FALSE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:306-308` | Non-contiguous PBDMA MMU engine IDs |
| `PDB_PROP_KFIFO_IS_MISSING` | `NV_FALSE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:324` | `KernelFifo` engine present |
| `bDoorbellsSupported` | `NV_TRUE` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:335` | `NV_VIRTUAL_FUNCTION_DOORBELL` (`0x30090`) submission active |

### 1.2 `KernelFifo` NVOC HAL Dispatch Table (`GB20B`, `HalVarIdx 74`)

Source: `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:360-1124`.

| NVOC Slot | Bound Implementation on `GB20B` | NVOC Citation | Implementation Source |
|---|---|---|---|
| `__kfifoConstructHal__` | `kfifoConstructHal_GM107` | `g_kernel_fifo_nvoc.c:380` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:46-89` |
| `__kfifoStatePostLoad__` | `kfifoStatePostLoad_GM107` | `g_kernel_fifo_nvoc.c:390` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:160-237` |
| `__kfifoStatePreUnload__` | `kfifoStatePreUnload_GM107` | `g_kernel_fifo_nvoc.c:400` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:240-288` |
| `__kfifoChannelGroupGetDefaultTimeslice__` | `kfifoChannelGroupGetDefaultTimeslice_GV100` | `g_kernel_fifo_nvoc.c:410` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/volta/kernel_fifo_gv100.c:46-52` |
| `__kfifoGetInstMemInfo__` | `kfifoGetInstMemInfo_GM107` | `g_kernel_fifo_nvoc.c:420` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:304-330` |
| `__kfifoGetInstBlkSizeAlign__` | `kfifoGetInstBlkSizeAlign_GM107` | `g_kernel_fifo_nvoc.c:430` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:334-345` |
| `__kfifoGetDefaultRunlist__` | `kfifoGetDefaultRunlist_GM107` | `g_kernel_fifo_nvoc.c:440` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:355-385` |
| `__kfifoValidateSCGTypeAndRunqueue__` | `kfifoValidateSCGTypeAndRunqueue_GB202` | `g_kernel_fifo_nvoc.c:448-450` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:239-256` |
| `__kfifoValidateEngineAndRunqueue__` | `kfifoValidateEngineAndRunqueue_GP102` | `g_kernel_fifo_nvoc.c:464` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/pascal/kernel_fifo_gp102.c:75-125` |
| `__kfifoValidateEngineAndSubctxType__` | `kfifoValidateEngineAndSubctxType_GP102` | `g_kernel_fifo_nvoc.c:474` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/pascal/kernel_fifo_gp102.c:133-179` |
| `__kfifoRmctrlGetWorkSubmitToken__` | `kfifoRmctrlGetWorkSubmitToken_GV100` | `g_kernel_fifo_nvoc.c:484` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/volta/kernel_fifo_gv100.c:66-96` |
| `__kfifoCheckChannelAllocAddrSpaces__` | `kfifoCheckChannelAllocAddrSpaces_GH100` | `g_kernel_fifo_nvoc.c:499-501` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/hopper/kernel_fifo_gh100.c:44-59` |
| `__kfifoConstructUsermodeMemdescs__` | `kfifoConstructUsermodeMemdescs_GH100` | `g_kernel_fifo_nvoc.c:525-527` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/hopper/kernel_fifo_gh100.c:91-137` |
| `__kfifoGetUsermodeMapInfo__` | `kfifoGetUsermodeMapInfo_GV100` | `g_kernel_fifo_nvoc.c:542` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/volta/kernel_fifo_gv100.c:155-174` |
| `__kfifoGetMaxSubcontext__` | `kfifoGetMaxSubcontext_GV100` | `g_kernel_fifo_nvoc.c:552` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/volta/kernel_fifo_gv100.c:181-208` |
| `__kfifoChannelGroupGetLocalMaxSubcontext__` | `kfifoChannelGroupGetLocalMaxSubcontext_GA100` | `g_kernel_fifo_nvoc.c:566` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_fifo_ga100.c:119-142` |
| `__kfifoGetMaxLowerSubcontext__` | `kfifoGetMaxLowerSubcontext_47e83d` (returns `8`) | `g_kernel_fifo_nvoc.c:570-572` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.h:2040-2042` |
| `__kfifoGetNumRunqueues__` | `kfifoGetNumRunqueues_adde13` (returns `2`) | `g_kernel_fifo_nvoc.c:587` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.h:2048-2050` |
| `__kfifoGetMaxChannelGroupSize__` | `kfifoGetMaxChannelGroupSize_GV100` (returns `128`) | `g_kernel_fifo_nvoc.c:597` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/volta/kernel_fifo_gv100.c:138-144` |
| `__kfifoGetCtxBufferMapFlags__` | `kfifoGetCtxBufferMapFlags_GH100` | `g_kernel_fifo_nvoc.c:602-604` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/hopper/kernel_fifo_gh100.c:70-82` |
| `__kfifoEngineInfoXlate__` | `kfifoEngineInfoXlate_GA100` | `g_kernel_fifo_nvoc.c:623` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_fifo_ga100.c:40-107` |
| `__kfifoGetSubctxType__` | `kfifoGetSubctxType_GV100` | `g_kernel_fifo_nvoc.c:633` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/volta/kernel_fifo_gv100.c:220-266` |
| `__kfifoGenerateWorkSubmitTokenHal__` | **`kfifoGenerateWorkSubmitTokenHal_GB202`** | `g_kernel_fifo_nvoc.c:645-647` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:50-85` |
| `__kfifoRingChannelDoorBell__` | `kfifoRingChannelDoorBell_GH100` | `g_kernel_fifo_nvoc.c:673` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/hopper/kernel_fifo_gh100.c:578-586` |
| `__kfifoUpdateUsermodeDoorbell__` | `kfifoUpdateUsermodeDoorbell_GA100` | `g_kernel_fifo_nvoc.c:687` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_fifo_ga100.c:153-165` |
| `__kfifoGetNumEngines__` | `kfifoGetNumEngines_GM107` | `g_kernel_fifo_nvoc.c:697` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:822-842` |
| `__kfifoGetEngineName__` | `kfifoGetEngineName_GM107` | `g_kernel_fifo_nvoc.c:707` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:854-878` |
| `__kfifoGetMaxNumRunlists__` | `kfifoGetMaxNumRunlists_GM107` | `g_kernel_fifo_nvoc.c:718` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:892-901` |
| `__kfifoGetEnginePbdmaIds__` | `kfifoGetEnginePbdmaIds_GM107` | `g_kernel_fifo_nvoc.c:728` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:904-931` |
| `__kfifoReservePbdmaFaultIds__` | `kfifoReservePbdmaFaultIds_GB100` | `g_kernel_fifo_nvoc.c:733-735` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb100.c:47-76` |
| `__kfifoGetEnginePartnerList__` | `kfifoGetEnginePartnerList_GM107` | `g_kernel_fifo_nvoc.c:750` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:937-1036` |
| `__kfifoRunlistIsTsgHeaderSupported__` | `kfifoRunlistIsTsgHeaderSupported_88bc07` (`NV_TRUE`) | `g_kernel_fifo_nvoc.c:760` | `EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.h:2148-2150` |
| `__kfifoRunlistGetEntrySize__` | `kfifoRunlistGetEntrySize_GV100` (`16` bytes) | `g_kernel_fifo_nvoc.c:770` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/volta/kernel_fifo_gv100.c:276-282` |
| `__kfifoRunlistGetBaseShift__` | **`kfifoRunlistGetBaseShift_GB202`** (`8`) | `g_kernel_fifo_nvoc.c:786-788` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:266-272` |
| `__kfifoGetUserdSizeAlign__` | `kfifoGetUserdSizeAlign_GM107` | `g_kernel_fifo_nvoc.c:842` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:1545-1556` |
| `__kfifoGetUserdLocation__` | `kfifoGetUserdLocation_GM107` | `g_kernel_fifo_nvoc.c:852` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:1519-1535` |
| `__kfifoGetMaxCeChannelGroups__` | `kfifoGetMaxCeChannelGroups_GA100` | `g_kernel_fifo_nvoc.c:876` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_fifo_ga100.c:259-299` |
| `__kfifoStartChannelHalt__` | **`kfifoStartChannelHalt_GB202`** | `g_kernel_fifo_nvoc.c:920-922` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:283-318` |
| `__kfifoCompleteChannelHalt__` | **`kfifoCompleteChannelHalt_GB202`** | `g_kernel_fifo_nvoc.c:936-938` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:331-361` |
| `__kfifoRunlistSetId__` | `kfifoRunlistSetId_GM107` | `g_kernel_fifo_nvoc.c:958` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:399-453` |
| `__kfifoRunlistSetIdByEngine__` | `kfifoRunlistSetIdByEngine_GM107` | `g_kernel_fifo_nvoc.c:968` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_fifo_gm107.c:467-507` |
| `__kfifoGetEnginePbdmaFaultIds__` | `kfifoGetEnginePbdmaFaultIds_GA100` | `g_kernel_fifo_nvoc.c:990` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_fifo_ga100.c:314-356` |
| `__kfifoGetNumPBDMAs__` | `kfifoGetNumPBDMAs_GA100` | `g_kernel_fifo_nvoc.c:1004` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_fifo_ga100.c:365-377` |
| `__kfifoPrintInternalEngine__` | `kfifoPrintInternalEngine_GB100` | `g_kernel_fifo_nvoc.c:1040` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb100.c:136-165` |
| `__kfifoPrintInternalEngineCheck__` | **`kfifoPrintInternalEngineCheck_GB202`** | `g_kernel_fifo_nvoc.c:1044-1046` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:97-127` |
| `__kfifoGetClientIdStringCommon__` | `kfifoGetClientIdStringCommon_GH100` | `g_kernel_fifo_nvoc.c:1060-1062` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/hopper/kernel_fifo_gh100.c:221-381+` |
| `__kfifoGetClientIdString__` | **`kfifoGetClientIdString_GB202`** | `g_kernel_fifo_nvoc.c:1095-1097` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:139-227` |
| `__kfifoGetClientIdStringCheck__` | `kfifoGetClientIdStringCheck_GA100` | `g_kernel_fifo_nvoc.c:1112` | `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_fifo_ga100.c:849-866` |

**`GB20B` vs `GB10B` Fault-Client Divergence**:
- `GB10B` (`HalVarIdx 63`) binds `kfifoGetClientIdString_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb10b.c:45-131`), whereas **`GB20B` (`HalVarIdx 74`) binds `kfifoGetClientIdString_GB202`** (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:139-227`), which additionally decodes `NV_PFAULT_CLIENT_HUB_FSP` (`"HUBCLIENT_FSP"` at `:190-191`) alongside `ESC0..11`, `GSPLITE..3`, `VPR_SCRUBBER2..4`, `NVENC3`, `PD1..3`, `RASTERTWOD1..3`, `SCC1..3`, `SCC_NB1..3`, and `SSYNC1..3`, falling back to `kfifoGetClientIdStringCommon_GH100` (`:226`).
- Similarly, `kfifoPrintInternalEngineCheck_GB202` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:97-127`) decodes `NV_PFAULT_MMU_ENG_ID_GSPLITE` through `GSPLITE7`.

### 1.3 `KernelChannel`, `KernelChannelGroup`, and `KernelCtxShare` HAL Bindings (`GB20B`)

- **`KernelChannel`** (`EXT:/src/nvidia/generated/g_kernel_channel_nvoc.c:988-1207`):
  - Memory & HW ID: `kchannelAllocMem_GM107` (`:1008`), `kchannelDestroyMem_GM107` (`:1018`), `kchannelAllocHwID_GM107` (`:1028`), `kchannelFreeHwID_GM107` (`:1038`).
  - USERD descriptors: `kchannelGetUserdInfo_GM107` (`:1048`), `kchannelGetUserdBar1MapOffset_GM107` (`:1058`), `kchannelCreateUserdMemDescBc_GV100` (`:1068`), `kchannelCreateUserdMemDesc_GV100` (`:1078`), `kchannelDestroyUserdMemDesc_GV100` (`:1088`), `kchannelCreateUserMemDesc_GA10B` (`:1102`).
  - **Explicit `GB10B | GB20B | GB20C` USERD check**: `__kchannelIsUserdAddrSizeValid__` -> **`kchannelIsUserdAddrSizeValid_GB10B`** (`EXT:/src/nvidia/generated/g_kernel_channel_nvoc.c:1119-1121`, implemented at `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_channel_gb10b.c:38-47`).
  - Engine & context: `kchannelGetEngine_GM107` (`:1135`), `kchannelGetClassEngineID_GM107` (`:1175`), `kchannelEnableVirtualContext_GM107` (`:1185`), plus non-VF Confidential Compute handlers (`kchannelCtrlCmdGetKmb_KERNEL` `:1145`, `kchannelCtrlRotateSecureChannelIv_KERNEL` `:1155`, `kchannelSetEncryptionStatsBuffer_KERNEL` `:1165`, `kchannelDeriveAndRetrieveKmb_KERNEL` `:1195`, `kchannelSetKeyRotationNotifier_KERNEL` `:1205`).
- **`KernelChannelGroup`** (`EXT:/src/nvidia/generated/g_kernel_channel_group_nvoc.c:130-182`): `kchangrpAllocFaultMethodBuffers_GV100` (`:150`), `kchangrpFreeFaultMethodBuffers_GV100` (`:160`), `kchangrpMapFaultMethodBuffers_GV100` (`:170`), `kchangrpUnmapFaultMethodBuffers_GV100` (`:180`).
- **`KernelCtxShare` / `KernelCtxShareApi`** (`EXT:/src/nvidia/generated/g_kernel_ctxshare_nvoc.c:135-391`): chip-independent on `GB20B`; exports `0x90670102` (`kctxshareapiCtrlCmdSetTpcPartitionTable_IMPL`), `0x90670201` (`kctxshareapiCtrlCmdGetCwdWatermark_IMPL`), `0x90670202` (`kctxshareapiCtrlCmdSetCwdWatermark_IMPL`).

---

## 2. Runlist, CHRAM, Instance Block, and RAMFC Architecture

### 2.1 Open-Source vs. GSP-Internal Boundary (`dev_runlist.h`)

In `EXT:/src/common/inc/swref/published/blackwell/gb202/dev_runlist.h:26-86`, **only** `NV_CHRAM_CHANNEL(i)` and `NV_RUNLIST_PREEMPT` are published. Runlist submission (`NV_RUNLIST_SUBMIT*`), doorbell config (`NV_RUNLIST_DOORBELL_CONFIG*`), channel config (`NV_RUNLIST_CHANNEL_CONFIG*`), and scheduler (`NV_RUNLIST_SCHED*`) registers are **not published** in `EXT:/src/common/inc/swref/published/`. Because `GB20B` runs with `IS_GSP_CLIENT(pGpu)`, **GSP-RM owns runlist buffer construction, channel binding in HW, and runlist submission**, while CPU-RM:
1. Queries `ENGINE_INFO_TYPE_CHRAM_PRI_BASE` and `ENGINE_INFO_TYPE_RUNLIST_PRI_BASE` via `kfifoEngineInfoXlate_GA100` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_fifo_ga100.c:40-107`).
2. Performs channel halt & runlist preemption directly over MMIO (`kernel_fifo_gb202.c:283-361`).
3. Forwards schedule, bind, and stop controls synchronously via `NV_RM_RPC_CONTROL` / `NV_RM_RPC_FREE` to GSP-RM.

#### Published `gb202/dev_runlist.h` Registers

| Register / Field | Offset / Bits | Semantics | Source |
|---|---|---|---|
| `NV_CHRAM_CHANNEL(i)` | `0x000 + (i) * 4` (`__SIZE_1 = 2048`) | Per-channel CHRAM state under `chramPriBase` | `EXT:/src/common/inc/swref/published/blackwell/gb202/dev_runlist.h:26-27` |
| `_WRITE_CONTROL` | `[0:0]` | `0x0 = ONES_SET_BITS`, `0x1 = ONES_CLEAR_BITS` | `dev_runlist.h:28-30` |
| `_ENABLE` | `[1:1]` | `0x0 = NOT_IN_USE`, `0x1 = IN_USE` | `dev_runlist.h:31-33` |
| `_NEXT` | `[2:2]` | Next channel to schedule (`FALSE=0`, `TRUE=1`) | `dev_runlist.h:34-36` |
| `_BUSY` (RO) | `[3:3]` | Channel busy indicator | `dev_runlist.h:37-39` |
| `_PBDMA_FAULTED` / `_ENG_FAULTED` | `[4:4]` / `[5:5]` | Sticky fault flags cleared via `_ONES_CLEAR_BITS` | `dev_runlist.h:40-45` |
| `_ON_PBDMA` (RO) / `_ON_ENG` (RO) | `[6:6]` / `[7:7]` | Currently resident on PBDMA / engine | `dev_runlist.h:46-51` |
| `_PENDING` / `_CTX_RELOAD` | `[8:8]` / `[9:9]` | Doorbell pending / force context reload | `dev_runlist.h:52-57` |
| `_PBDMA_BUSY` (RO) / `_ENG_BUSY` (RO) | `[10:10]` / `[11:11]` | Sub-unit busy status | `dev_runlist.h:58-63` |
| `_ACQUIRE_FAIL` | `[12:12]` | Semaphore acquire fail flag | `dev_runlist.h:64-66` |
| `_UPDATE` presets (`[31:0]`) | `0x2` / `0x3` / `0x200` / `0x11` / `0x21` / `0xFFFFFFFF` | `ENABLE_CHANNEL` (`0x2`), `DISABLE_CHANNEL` (`0x3`), `FORCE_CTX_RELOAD` (`0x200`), `RESET_PBDMA_FAULTED` (`0x11`), `RESET_ENG_FAULTED` (`0x21`), `CLEAR_CHANNEL` (`0xFFFFFFFF`) | `dev_runlist.h:67-73` |
| `NV_RUNLIST_PREEMPT` | `0x014` under `runlistPriBase` | Runlist / TSG preemption control & status | `dev_runlist.h:74` |
| `_ID` (`_ID_HW`) | `[11:0]` (`[10:0]`) | Target TSG ID when `_TYPE_TSG` (`_NULL = 0x0`) | `dev_runlist.h:75-77` |
| `_TSG_PREEMPT_PENDING` (RO) | `[20:20]` | TSG preemption in flight | `dev_runlist.h:78-80` |
| `_RUNLIST_PREEMPT_PENDING` (RO) | `[21:21]` | Runlist preemption in flight | `dev_runlist.h:81-83` |
| `_TYPE` | `[25:24]` | `0x0 = _RUNLIST`, `0x1 = _TSG` | `dev_runlist.h:84-86` |

### 2.2 Runlist Entry Parameters, `ENGINE_INFO`, and `CHID_MGR`

- **Runlist Entry Size & Shift**:
  - `kfifoRunlistGetEntrySize_GV100` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/volta/kernel_fifo_gv100.c:276-282`) returns `NV_RAMRL_ENTRY_SIZE = 16` bytes (`EXT:/src/common/inc/swref/published/volta/gv100/dev_ram.h:67`; legacy Maxwell `gm107/dev_ram.h:56` was `8`).
  - `kfifoRunlistGetBaseShift_GB202` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:266-272`) returns `NV_RAMRL_ENTRY_BASE_SHIFT = 8` (`EXT:/src/common/inc/swref/published/blackwell/gb202/dev_ram.h:29`, i.e., 256-byte runlist base alignment).
  - `kfifoRunlistIsTsgHeaderSupported_88bc07` (`EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.h:2148-2150`) returns `NV_TRUE`.
- **SCG / Runqueue Validation**:
  - `kfifoGetNumRunqueues_adde13` (`EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.h:2048-2050`) returns `2` runqueues.
  - `kfifoValidateSCGTypeAndRunqueue_GB202` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:239-256`) rejects `(scgType == NV_RAMRL_ENTRY_CHAN_RUNQUEUE_SELECTOR_RUNQUEUE1 (0x1)) && (runqueue == 0)` (`gb202/dev_ram.h:28`).
- **`ENGINE_INFO` & `CHID_MGR`** (`EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.h:216-326`; `ENGINE_INFO_TYPE` / `ENGINE_INFO_TYPE_ENG_DESC` at `EXT:/src/nvidia/inc/kernel/gpu/fifo/engine_info.h:37-115`):
  - `FIFO_ENGINE_LIST` tracks `engineData[ENGINE_INFO_TYPE_ENGINE_DATA_ARRAY_SIZE]` keyed by `ENGINE_INFO_TYPE_*` (`ENG_DESC`, `FIFO_TAG`, `RM_ENGINE_TYPE`, `RUNLIST`, `MMU_FAULT_ID`, `RC_MASK`, `RESET`, `MC`, `DEV_TYPE_ENUM`, `INSTANCE_ID`, `RUNLIST_PRI_BASE`, `IS_HOST_DRIVEN_ENGINE`, `RUNLIST_ENGINE_ID`, `CHRAM_PRI_BASE`) plus up to `FIFO_ENGINE_MAX_NUM_PBDMA = 2` entries in `pbdmaIds[]` / `pbdmaFaultIds[]`.
  - `kfifoEngineInfoXlate_GA100` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_fifo_ga100.c:40-107`) translates between any two keys (rejecting deprecated `ENGINE_INFO_TYPE_INTR` with `NV_ERR_NOT_SUPPORTED` at `:55`).
  - `kfifoReservePbdmaFaultIds_GB100` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb100.c:47-76`) reserves `NV_LITTER_NUM_SUBCTX` contiguous fault IDs for `IS_GR(...)`.
  - Because `bUsePerRunlistChram = NV_TRUE` (`g_kernel_fifo_nvoc.c:228-230`), `kernel_fifo_init.c:230` sets `pKernelFifo->bDisablePreAllocatedUserD = NV_TRUE`, forcing **client-allocated USERD** and per-runlist `CHID_MGR` allocation (`kchannelAllocHwID_GM107`, `kernel_channel_gm107.c:420-493`).

### 2.3 Instance Block, RAMFC, and 40-Bit vs. 41-Bit DMA Constraint

1. **Geometry (`dev_ram.h` & `kchannelAllocMem_GM107`)**:
   - **Instance block size & alignment**: `NV_RAMIN_ALLOC_SIZE = 4096` bytes (`4 KiB`), `NV_RAMIN_BASE_SHIFT = 12` (`4 KiB` alignment) (`EXT:/src/common/inc/swref/published/maxwell/gm107/dev_ram.h:36-37`, `volta/gv100/dev_ram.h:27-28`, `pascal/gp100/dev_ram.h:28-29`).
   - **`NV_PRAMIN` BAR0 Window**: `0x007FFFFF:0x00700000` (`1 MiB` window at `BAR0 + 0x700000`, `EXT:/src/common/inc/swref/published/blackwell/gb202/dev_ram.h:27`).
   - **RAMFC**: sub-memory descriptor at offset `0` of the instance block with size `DRF_SIZE(NV_RAMIN_RAMFC) / 8` = `(127*32 + 31 + 1) / 8 = 512` bytes (`EXT:/src/common/inc/swref/published/maxwell/gm107/dev_ram.h:38`, `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_channel_gm107.c:289-291`).
   - **Page Directory Base & ATS/Subcontexts inside Instance Block**:
     - `NV_RAMIN_PAGE_DIR_BASE_TARGET` at word 128 bits `[1:0]` (`VID_MEM=0`, `SYS_MEM_COHERENT=2`, `SYS_MEM_NONCOHERENT=3`), `VOL` `[2:2]`, `FAULT_REPLAY_TEX` `[4:4]`, `FAULT_REPLAY_GCC` `[5:5]`, `USE_NEW_PT_FORMAT` `[10:10]`, `BIG_PAGE_SIZE` `[11:11]`, `BASE_LO` `[31:12]`, `BASE_HI` word 129 `[31:0]` (`EXT:/src/common/inc/swref/published/pascal/gp100/dev_ram.h:30-50`).
     - `NV_RAMIN_ENABLE_ATS` (`word 135 [31:31]`), `NV_RAMIN_PASID` (`word 135 [19:0]`), and 64 subcontext PDB slots `NV_RAMIN_SC_PAGE_DIR_BASE_*(0..63)` at words `168 + i*4 .. 170 + i*4` (`EXT:/src/common/inc/swref/published/volta/gv100/dev_ram.h:29-63`).
   - **`ZERO_FB` Sysmem Aperture Selection**:
     - In `kchannelAllocMem_GM107` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/maxwell/kernel_channel_gm107.c:207-212`), `(IsSLIEnabled(pGpu) || IS_GSP_CLIENT(pGpu)) && !pGpu->getProperty(pGpu, PDB_PROP_GPU_ZERO_FB)` forces `ADDRLIST_FBMEM_ONLY`. Because `GB20B` sets `PDB_PROP_GPU_ZERO_FB`, it keeps `pKernelFifo->pInstAllocList` (`ADDRLIST_FBMEM_PREFERRED` -> coherent sysmem LPDDR5x), setting `NV_MEMORY_CACHED` if `gpuIsInstanceMemoryAlwaysCached(pGpu)` (`:245-249`).
     - `kchannelCreateUserMemDesc_GA10B` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/ampere/kernel_channel_ga10b.c:32-71`) creates a `4 KiB` (`RM_ATTR_PAGE_SIZE_4KB`) `pInstSubDeviceMemDesc` aliasing the instance block for UVM/user mapping.

2. **41-Bit System PA vs. 40-Bit Instance-Block DMA Constraint**:
   - `EXT:/src/common/inc/swref/published/blackwell/gb10b/hwproject.h:27` defines `NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS = 41`.
   - `gpuarchGetSystemPhysAddrWidth_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_arch_gb10b.c:27-30`, bound to `GB10B | GB20B | GB20C` at `EXT:/src/nvidia/generated/g_gpu_arch_nvoc.c:147-149`) returns `41` bits.
   - `gpuarchGetDmaAddrWidth_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_arch_gb10b.c:32-42`) explicitly caps DMA width to `NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS - 1` (**40 bits**), stating: `"This is to make sure that the Instance Block allocations happen within the 40-bit range."` Note that in `EXT:/src/nvidia/generated/g_gpu_arch_nvoc.c:160-168`, `gpuarchGetDmaAddrWidth_GB10B` is bound only to `GB10B` (`HalVarIdx 63`), while `GB20B` binds the `_4a4dee` stub (returning `0`), letting `nv_set_dma_address_size` (`KO:/nvidia/nv.c:3167-3189`) set `dma_set_mask` / `dma_set_coherent_mask` dynamically from `phys_addr_bits`. However, hardware instance-block pointer fields (`BASE_LO` `[31:12]` + `BASE_HI` shifted by `12` / `NV_RAMRL_ENTRY_BASE_SHIFT = 8`) and GPFIFO entry addresses remain bounded to 40-bit addresses unless extended-base opcodes are used (see Section 7).

---

## 3. TSG, CtxShare, VAS, USERD, GPFIFO, and Doorbell

### 3.1 Channel Hierarchy Classes & RM Controls

| Object / Class | Hex ID | Parent | Key Purpose & Source |
|---|---|---|---|
| `FERMI_VASPACE_A` | `0x000090F1` | `NV01_DEVICE_0` (`0x0080`) | GPU virtual address space (`EXT:/src/common/sdk/nvidia/inc/class/cl90f1.h:33`) |
| `KEPLER_CHANNEL_GROUP_A` | `0x0000A06C` | `NV01_DEVICE_0` (`0x0080`) | TSG container, max `128` channels (`NV_RAMRL_ENTRY_TSG_LENGTH_MAX = 0x80`, `gv100/dev_ram.h:66`), default timeslice `128 << 3 = 1024 us` (`kernel_fifo_gv100.c:46-52`); `KEPLER_CHANNEL_GROUP_A` (`EXT:/src/common/sdk/nvidia/inc/class/cla06c.h:33`); `kchangrpapiConstruct_IMPL` (`kernel_channel_group_api.c:49-209+`) |
| `FERMI_CONTEXT_SHARE_A` | `0x00009067` | `KEPLER_CHANNEL_GROUP_A` | Binds `hVASpace` and allocates VEID `subctxId`; `FERMI_CONTEXT_SHARE_A` (`EXT:/src/common/sdk/nvidia/inc/class/cl9067.h:33`); `NV_CTXSHARE_ALLOCATION_PARAMETERS` (`hVASpace`, `subctxId`, `EXT:/src/common/sdk/nvidia/inc/nvos.h:3232-3253`); `kctxshareapiConstruct_IMPL` (`kernel_ctxshare.c:43-181`) |
| `BLACKWELL_CHANNEL_GPFIFO_A` / `_B` | `0x0000C96F` / `0x0000CA6F` | TSG (`0xA06C`) or Device | GPFIFO channel (`clc96f.h:27`, `clca6f.h:33`, `kchannelConstruct_IMPL` at `kernel_channel.c:133-293+`) |
| `VOLTA_USERMODE_A` .. `BLACKWELL_USERMODE_A` | `0x0000C361` .. `0x0000C761` | `NV20_SUBDEVICE_0` (`0x2080`) | `64 KiB` BAR0 usermode doorbell/time aperture (`clc361.h:27-33`, `g_gpu_class_list.c:3628,3659,3677,3721,3723`) |

**TSG & Channel Control Commands**:
- `NVA06C_CTRL_CMD_GPFIFO_SCHEDULE` (`0xa06c0101`, `EXT:/src/common/sdk/nvidia/inc/ctrl/ctrla06c.h:97`)
- `NVA06C_CTRL_CMD_BIND` (`0xa06c0102`, `ctrla06c.h:122`)
- `NVA06C_CTRL_CMD_SET_TIMESLICE` (`0xa06c0103`, `ctrla06c.h:146`), `NVA06C_CTRL_CMD_GET_TIMESLICE` (`0xa06c0104`), `NVA06C_CTRL_CMD_PREEMPT` (`0xa06c0105`), `NVA06C_CTRL_CMD_GET_INFO` (`0xa06c0106`), `NVA06C_CTRL_CMD_SET_INTERLEAVE_LEVEL` (`0xa06c0107`)
- `NVC36F_CTRL_CMD_GPFIFO_GET_WORK_SUBMIT_TOKEN` (`0xc36f0108`, `EXT:/src/common/sdk/nvidia/inc/ctrl/ctrlc36f.h:79-85`)
- `NVA06F_CTRL_CMD_STOP_CHANNEL` (`kchannelCtrlCmdStopChannel_IMPL`, `EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:1960`); `NVA06F_CTRL_CMD_GPFIFO_SCHEDULE` (`kchannelCtrlCmdGpFifoSchedule_IMPL`, `EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:3105`); `NVA06F_CTRL_CMD_BIND` (`kchannelCtrlCmdBind_IMPL`, `EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:3191`)

**`NV_CTXSHARE_ALLOCATION_PARAMETERS` (`EXT:/src/common/sdk/nvidia/inc/nvos.h:3232-3253`)**:
- `flags` `[1:0]`: `SYNC` (`0x0`), `ASYNC` (`0x1`, VEID > 0), `SPECIFIED` (`0x2`), `ASYNC_PREFER_LOWER` (`0x3`, prefers VEID < `8` per `kfifoGetMaxLowerSubcontext_47e83d` at `g_kernel_fifo_nvoc.h:2040-2042`).
- `subctxId`: bits `[30:0]` = VEID; bit `[31:31]` = `_ASYNC_PREFER_LOWER_ALLOCATION_SUCCESS` (`1`) / `_FAIL` (`0`).

### 3.2 USERD Validation (`kchannelIsUserdAddrSizeValid_GB10B`) & 512-Byte Control Struct

1. **52-bit Physical Address Validation (`GB10B | GB20B | GB20C`)**:
   - `NV_RAMUSERD_BASE_SHIFT = 9`, `NV_RAMUSERD_CHAN_SIZE = 512` bytes (`EXT:/src/common/inc/swref/published/maxwell/gm107/dev_ram.h:49-50`).
   - `kchannelCreateUserdMemDesc_GV100` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/volta/kernel_channel_gv100.c:208-212`) computes `userdAddrLo = NvU64_LO32(userdAddr) >> userdShift` and `userdAddrHi = NvU64_HI32(userdAddr)` and invokes `kchannelIsUserdAddrSizeValid_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_channel_gb10b.c:38-47`):
     ```c
     return ((userdAddrLo & SF_MASK(NV_RAMRL_ENTRY_CHAN_USERD_PTR_LO)) == userdAddrLo) &&
            ((userdAddrHi & SF_MASK(NV_RAMRL_ENTRY_CHAN_USERD_PTR_HI_HW)) == userdAddrHi);
     ```
   - From `EXT:/src/common/inc/swref/published/blackwell/gb10b/dev_ram.h:27-28`:
     - `NV_RAMRL_ENTRY_CHAN_USERD_PTR_LO` = `(31+0*32):(8+0*32)` (24-bit mask -> minimum 256-byte/9-bit shifted alignment).
     - `NV_RAMRL_ENTRY_CHAN_USERD_PTR_HI_HW` = `(19+1*32):(0+1*32)` (20-bit mask on `userdAddrHi` -> physical address bits `[51:32]`, enforcing a **52-bit physical address ceiling**).
   - **Sysmem Address Space Consistency (`kfifoCheckChannelAllocAddrSpaces_GH100`)**: `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/hopper/kernel_fifo_gh100.c:44-59` rejects `userdAddrSpace == ADDR_SYSMEM` paired with `ADDR_FBMEM` pushbuffer or GPFIFO (`NV_ERR_NOT_SUPPORTED`). On `ZERO_FB` `GB20B`, USERD, GPFIFO, and pushbuffers must all reside in `ADDR_SYSMEM`.

2. **512-Byte USERD Control Struct Evolution**:
   - **Pre-Blackwell (`Nvc36fControl` / `Nvc56fControl` / `Nvc86fControl`)** (`EXT:/src/common/sdk/nvidia/inc/class/clc56f.h:48-64`): exposes legacy `Put` (`0x0040`), `Get` (`0x0044`), `GPGet` (`0x0088`, RO), and `GPPut` (`0x008c`, RW).
   - **Blackwell (`Nvc96fControl` / `Nvca6fControl`)** (`EXT:/src/common/sdk/nvidia/inc/class/clc96f.h:29-33`, `clca6f.h:27-31`): strips all legacy fields (`Ignored00[0x23]` across `0x0000-0x008b`) and exposes **only**:
     - `0x008c-0x008f`: `NvU32 GPPut;`
     - `0x0090-0x01ff`: `NvU32 Ignored01[0x5c];`
   - Note: `EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:6128-6129` still maps `channel->controlPage` using the `Nvc36fControl` struct layout (`&GPGet` at `0x0088`, `&GPPut` at `0x008c`).

### 3.3 64-Bit `NVC96F_GP_ENTRY` / `NVCA6F_GP_ENTRY` Layout

Verified identical across `clc56f.h:266-284`, `clc96f.h:91-111`, and `clca6f.h:52-72` (`8` bytes per GPFIFO entry):

| Word | Bit Range | Field | Encoding / Notes |
|---|---|---|---|
| **Word 0 (`GP_ENTRY0`)** | `[0:0]` | `FETCH` | `0` = `UNCONDITIONAL`, `1` = `CONDITIONAL` |
| | `[31:2]` | `GET` | Pushbuffer GPU VA bits `[31:2]` (4-byte aligned) |
| | `[31:0]` / `[24:8]` | `OPERAND` / `PB_EXTENDED_BASE_OPERAND` | Operand for `OPCODE` (e.g., bits `[56:40]` for `SET_PB_SEGMENT_EXTENDED_BASE`) |
| **Word 1 (`GP_ENTRY1`)** | `[7:0]` | `GET_HI` | Pushbuffer GPU VA bits `[39:32]` (40-bit default VA ceiling) |
| | `[9:9]` | `LEVEL` | `0` = `MAIN`, `1` = `SUBROUTINE` (bit `41` of 64-bit entry) |
| | `[30:10]` | `LENGTH` | Pushbuffer length in 32-bit words (21 bits; bits `42..62` of 64-bit entry) |
| | `[31:31]` | `SYNC` | `0` = `PROCEED`, `1` = `WAIT` |
| | `[7:0]` (when `LENGTH==0`) | `OPCODE` | `0`=`NOP`, `1`=`ILLEGAL`, `2`=`GP_CRC`, `3`=`PB_CRC`, `4`=`SET_PB_SEGMENT_EXTENDED_BASE` |

Also defined in `NVC96F` (`clc96f.h:36-88`):
- `NVC96F_MEM_OP_A..D` (`0x28..0x34`): `NVC96F_MEM_OP_D_OPERATION` (`[31:27]`) supports `MMU_TLB_INVALIDATE` (`0x09`), `MMU_TLB_INVALIDATE_TARGETED` (`0x0a`), `L2_FLUSH_DIRTY` (`0x10` -> `0x80000000`), and `L2_SYSMEM_NCOH_INVALIDATE` (`0x11` -> `0x88000000`).
- `NVC96F_SEM_ADDR_LO/HI`, `SEM_PAYLOAD_LO/HI`, `SEM_EXECUTE` (`0x5c..0x6c`): `OPERATION` (`[2:0]`: `ACQUIRE=0`, `RELEASE=1`), `RELEASE_WFI` (`[20:20]`), `PAYLOAD_SIZE` (`[24:24]`).

### 3.4 Doorbell & Work-Submit Token — Bit-30 `GB202`/`GB20B` vs. Bit-22 `GB100` Divergence

- **Usermode Doorbell MMIO**: `VOLTA_USERMODE_A` (`NVC361`, `EXT:/src/common/sdk/nvidia/inc/class/clc361.h:27-33`) defines a `64 KiB` aperture (`NVC361 = 0x0081ffff:0x00810000`, `DRF_SIZE(NVC361) = 65536`, `NVC361_NV_USERMODE__SIZE = 65536`) mapped via `kfifoGetUsermodeMapInfo_GV100` (`kernel_fifo_gv100.c:155-174`) and `kfifoConstructUsermodeMemdescs_GH100` (`kernel_fifo_gh100.c:91-137`).
  - `NVC361_TIME_0` = `0x00000080`, `NVC361_TIME_1` = `0x00000084`.
  - **`NVC361_NOTIFY_CHANNEL_PENDING` = `0x00000090`** (`clc361.h:33`), corresponding to `NV_VIRTUAL_FUNCTION_DOORBELL` = **`0x30090`** (`EXT:/src/common/inc/swref/published/blackwell/gb202/dev_vm.h:27`).
  - `kfifoUpdateUsermodeDoorbell_GA100` (`kernel_fifo_ga100.c:153-165`) rings via `GPU_VREG_WR32(pGpu, NV_VIRTUAL_FUNCTION_DOORBELL, workSubmitToken)`.

- **CRITICAL HARDWARE BIT DIFFERENCE (`gb202/dev_vm.h` vs `gb100/dev_vm.h`)**:

| Bit Field | `GB20B` / `GB202` (`gb202/dev_vm.h:27-32`) | `GB100` (`gb100/dev_vm.h:620-632`) |
|---|---|---|
| `VECTOR` (`ChID`) | `[11:0]` | `[11:0]` |
| `RUNLIST_ID` | `[22:16]` | `[22:16]` |
| `RUNLIST_DOORBELL` | **`[30:30]` (`DISABLE=0x0`, `ENABLE=0x1`)** | **`[22:22]` (`DISABLE=0x1`, `ENABLE=0x0`)** |
| `GSP_DOORBELL` | Not defined in `gb202/dev_vm.h` | `[31:31]` (`DISABLE=0x1`, `ENABLE=0x0`) |

Because `GB20B` (`HalVarIdx 74`) binds **`kfifoGenerateWorkSubmitTokenHal_GB202`** (`EXT:/src/nvidia/generated/g_kernel_fifo_nvoc.c:645-647`, `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:50-85`):
```c
val = FLD_SET_DRF_NUM(_VIRTUAL, _FUNCTION_DOORBELL, _RUNLIST_ID,       runlistId, val); // [22:16]
val = FLD_SET_DRF_NUM(_VIRTUAL, _FUNCTION_DOORBELL, _VECTOR,           chId,      val); // [11:0]
val = FLD_SET_DRF(_VIRTUAL, _FUNCTION_DOORBELL, _RUNLIST_DOORBELL, _ENABLE,   val);     // bit 30 = 1
```
**Token formula on `GB20B`**: `(chId & 0xfff) | ((runlistId & 0x7f) << 16) | (1U << 30)`.
Writing a `GB100`-formatted token (`bit 30 == 0`) to `0x30090` on `GB20B` encodes `_RUNLIST_DOORBELL_DISABLE` (`0x0`) in `gb202` hardware and silently fails to ring!

- **Control Call**: `NVC36F_CTRL_CMD_GPFIFO_GET_WORK_SUBMIT_TOKEN` (`0xc36f0108`, `ctrlc36f.h:79-85`) -> `kchannelCtrlCmdGpfifoGetWorkSubmitToken_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:3302-3368`). Because `bGuestGenenratesWorkSubmitToken == NV_TRUE` on `GB20B`, CPU-RM computes the token locally without an extra GSP RPC (`:3316-3365`) and notifies via `kchannelNotifyWorkSubmitToken` (`:3367`).

---

## 4. Channel Lifecycle & Halt / Preempt / Stop Sequences

1. **Allocate (`NV_ESC_RM_ALLOC` `0x2B`, `EXT:/src/nvidia/arch/nvalloc/unix/include/nv_escape.h:31`)**:
   - Client allocates VAS (`0x90F1`), TSG (`0xA06C` -> `kchangrpapiConstruct_IMPL`), CtxShare (`0x9067` -> `kctxshareapiConstruct_IMPL`), client-owned sysmem USERD + GPFIFO (`NV01_MEMORY_SYSTEM` `0x003E`), and Channel (`0xC96F`/`0xCA6F` -> `kchannelConstruct_IMPL`, `kernel_channel.c:133-293+`).
   - `kchannelAllocMem_GM107` allocates the `4 KiB` instance block in coherent sysmem (`ZERO_FB`), creates `pRamfcDesc` (`512 B` at offset `0`), validates client USERD via `kchannelCreateUserdMemDesc_GV100` -> `kchannelIsUserdAddrSizeValid_GB10B` (`kernel_channel_gb10b.c:38-47`), and creates `pInstSubDeviceMemDesc` (`kchannelCreateUserMemDesc_GA10B`).
   - `kchannelAllocHwID_GM107` allocates `ChID` from per-runlist `CHID_MGR`.
2. **Bind (`NVA06F_CTRL_CMD_BIND` / `NVA06C_CTRL_CMD_BIND` `0xa06c0102`)**:
   - `kchannelCtrlCmdBind_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:3191-3254`) translates `NV2080_ENGINE_TYPE` -> `RM_ENGINE_TYPE` -> `ENGDESCRIPTOR` -> `runlistId` (`kfifoRunlistSetIdByEngine_GM107`).
3. **Schedule (`NVA06F_CTRL_CMD_GPFIFO_SCHEDULE` / `NVA06C_CTRL_CMD_GPFIFO_SCHEDULE` `0xa06c0101`)**:
   - `kchannelCtrlCmdGpFifoSchedule_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:3105-3160`) checks `kchannelIsSchedulable_HAL` (requires UVM registration when externally owned, `:3117-3124`), locks runlist assignment, and on `IS_GSP_CLIENT(pGpu)` forwards via `NV_RM_RPC_CONTROL` to GSP-RM (`:3139-3149`).
4. **Fast-Path Submit**:
   - Write 8-byte `NVC96F_GP_ENTRY` entries into GPFIFO ring -> memory barrier (`DSB SY`) -> write `GPPut` at `USERD + 0x008c` -> memory barrier -> write `workSubmitToken` (with bit 30 set) to `BAR0_USERMODE + 0x0090` (`NVC361_NOTIFY_CHANNEL_PENDING`).
5. **HW Halt & Preempt (`GB202` HAL on `GB20B`)**:
   - `kfifoStartChannelHalt_GB202` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:283-318`): translates `runlistId` to `chramPriBase` and `runlistPriBase`, writes `NV_CHRAM_CHANNEL(ChID)` = `_WRITE_CONTROL_ONES_CLEAR_BITS | _ENABLE_IN_USE` (`0x3`) to disable the channel (`:311-313`), then writes `NV_RUNLIST_PREEMPT` (`runlistPriBase + 0x014`) = `_TYPE_RUNLIST` (`0x0`) (`:316-317`).
   - `kfifoCompleteChannelHalt_GB202` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:331-361`): polls `runlistPriBase + NV_RUNLIST_PREEMPT` (`0x014`) until `NV_RUNLIST_PREEMPT_RUNLIST_PREEMPT_PENDING` (bit 21) clears or `gpuCheckTimeout` returns `NV_ERR_TIMEOUT`.
6. **Stop (`NVA06F_CTRL_CMD_STOP_CHANNEL`) & Destroy**:
   - `kchannelCtrlCmdStopChannel_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:1960-1995`) forwards `NVA06F_CTRL_CMD_STOP_CHANNEL` synchronously via `NV_RM_RPC_CONTROL` to GSP-RM (`:1971-1982`), then calls `kchannelNotifyRc_HAL(pKernelChannel)` (`:1992`).
   - `kchannelDestruct_IMPL` (`kernel_channel.c:1146-1287`) sends `NV_RM_RPC_FREE`, detaches engine contexts, frees instance block/RAMFC/USERD memdescs, and releases `ChID`.

---

## 5. Engines Present on `GB20B` (`gpuChildrenPresent_GB20B`)

`gpuChildrenPresent_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:56-95`) declares 29 child engine entries, including:
- `GPU_CHILD_PRESENT(KernelMIGManager, 1)` (`:59`)
- `GPU_CHILD_PRESENT(KernelGraphicsManager, 1)` (`:60`)
- `GPU_CHILD_PRESENT(KernelCE, 2)` (`:68`)
- `GPU_CHILD_PRESENT(KernelFifo, 1)` (`:73`)
- `GPU_CHILD_PRESENT(KernelGraphics, 2)` (`:75`)
- `GPU_CHILD_PRESENT(KernelHwpm, 1)` (`:76`)
- `GPU_CHILD_PRESENT(KernelPerf, 1)` (`:79`)
- `GPU_CHILD_PRESENT(KernelPmu, 1)` (`:80`)

### 5.1 `KernelCE` (`GB20B` Copy Engines — 2 Instances)

**NVOC HAL Bindings (`EXT:/src/nvidia/generated/g_kernel_ce_nvoc.c:322-850`)**:
- `kceStateUnload_GP100` (`:322`), `kceSetShimInstance_GB100` (`:344`), `kceIsSecureCe_GH100` (`:356`), `kceIsCeNvlinkP2P_GP100` (`:405`), `kceGetP2PCes_GB100` (`:441`), `kceGetSysmemRWLCEs_GV100` (`:458`), `kceGetNvlinkAutoConfigCeValues_GB100` (`:478`), `kceGetAutoConfigTableEntry_GV100` (`:524`), **`kceGetGrceConfigSize1_GB20B`** (`:535`), **`kceGetPce2lceConfigSize1_GB20B`** (`:569`), **`kceMapPceLceForGRCE_GB20B`** (`:679`), `kceGetLceMaskForShimInstance_GB100` (`:700`), `kceGetSysmemSupportedLceMask_GA102` (`:750`), **`kceMapAsyncLceDefault_GB20B`** (`:768`), `kceGetGrceSupportedLceMask_GB202` (`:811`), `kceGetGrceMaskReg_GB202` (`:850`).

**Hardware Topology & PCE-LCE Mapping**:
- `kceConstructEngine_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/ce/kernel_ce.c:44-83`) sets `pKCe->publicID = GET_CE_IDX(engDesc)` and increments `pGpu->numCEs++` (`IS_GSP_CLIENT(pGpu)`). `gpuChildrenPresent_GB20B` (`kern_gpu_gb20b.c:68`) exposes **2** CEs (`CE(0)`, `CE(1)`).
- `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_ce_base.h:26-30`: `NV_CE_BASE_GRCE_CONFIG__SIZE_1 = 1`, `NV_CE_BASE_PCE2LCE_CONFIG__SIZE_1 = 2`, `_GRCE_CONFIG_SHARED = 30:30`, `_SHARED_LCE = 3:0`, `_SHARED_LCE_NONE = 0xf`.
- `EXT:/src/nvidia/src/kernel/gpu/ce/arch/blackwell/kernel_ce_gb20b.c:39-134`:
  - `kceGetGrceConfigSize1_GB20B` (`:39-45`): returns `1` for `shimInstance == 0`, else `0`.
  - `kceGetPce2lceConfigSize1_GB20B` (`:58-64`): returns `2`.
  - `kceMapPceLceForGRCE_GB20B` (`:77-93`): sets `pLocalGrceMap[0]` with `_SHARED=0` and `_SHARED_LCE=_NONE (0xf)` — **GRCE 0 is unshared**.
  - `kceMapAsyncLceDefault_GB20B` (`:107-134`): maps **`PCE 0 -> LCE 1`** (`:119-122`) and **`PCE 1 -> LCE 0`** (`:126-129`), exposing both `LCE 0` and `LCE 1` (`NVBIT32(0) | NVBIT32(1)`).

### 5.2 `KernelGraphics`, `KernelGraphicsManager`, `KernelMIGManager` & `GB20B` Class Matrix

**NVOC HAL Bindings**:
- **`KernelGraphics`** (`EXT:/src/nvidia/generated/g_kernel_graphics_nvoc.c:408-610`): `kgraphicsAllocGrGlobalCtxBuffers_TU102` (`:414`), `kgraphicsAllocGlobalCtxBuffers_GP100` (`:489`), `kgraphicsLoadStaticInfo_KERNEL` (`:499`), `kgraphicsClearInterrupt_GP100` (`:509`), `kgraphicsServiceInterrupt_GP100` (`:519`), `kgraphicsIsUnrestrictedAccessMapSupported_PF` (`:530`), `kgraphicsGetFecsTraceRdOffset_GA100` (`:544`), `kgraphicsSetFecsTraceRdOffset_GB100` (`:562`), `kgraphicsSetFecsTraceWrOffset_GB100` (`:580`), `kgraphicsSetFecsTraceHwEnable_GB100` (`:598`), `kgraphicsIsCtxswLoggingEnabled_FWCLIENT` (`:608`).
- **`KernelGraphicsManager`** (`EXT:/src/nvidia/generated/g_kernel_graphics_manager_nvoc.c:248-266`): binds **`kgrmgrGetVeidsFromGpcCount_GB100`** (`:259`, `EXT:/src/nvidia/src/kernel/gpu/gr/arch/blackwell/kgrmgr_gb100.c:30-78`) — unlike `GB10B` which uses `kgrmgrGetVeidsFromGpcCount_GB10B`.
- **`KernelMIGManager`** (`EXT:/src/nvidia/generated/g_kernel_mig_manager_nvoc.c:366-604`): binds `kmigmgrIsGPUInstanceCombinationValid_GB202` (`:413`), `kmigmgrIsGPUInstanceFlagValid_GB202` (`:441`), `kmigmgrGpuInstanceSupportVgpuTimeslice_GB202` (`:457`), `kmigmgrIsGfxCapabilitesRequested_GB100` (`:523`), `GA100` span/swizzId helpers (`:366,501,512,541,557,572`), and `kmigmgrIsCTSAlignmentRequired_88bc07` (`:604`, inline returning `NV_TRUE` at `EXT:/src/nvidia/generated/g_kernel_mig_manager_nvoc.h:2059-2061`).

**Why `KernelGraphics` × 2 (`GR0`, `GR1`)**: `kern_gpu_gb20b.c:75` declares `GPU_CHILD_PRESENT(KernelGraphics, 2)`, corresponding to `GR0` and `GR1` when MIG partitioning is enabled (`kmigmgrIsMIGSupported_IMPL` at `EXT:/src/nvidia/src/kernel/gpu/mig_mgr/kernel_mig_manager.c:1302-1321`, `EXT:/src/nvidia/src/kernel/gpu/mig_mgr/arch/blackwell/kmigmgr_gb10b.c:66-74`). When MIG is **not** active, only `GR0` (`ENG_GR(0)`) is used and published (`GR0` comment at `EXT:/src/nvidia/src/kernel/gpu/gr/kernel_graphics.c:1060`; `IS_MIG_IN_USE` / `grIdx` check at `EXT:/src/nvidia/src/kernel/gpu/gr/kernel_graphics.c:1070,1274`).

#### `halGB20BClassDescriptorList` Supported & Excluded Classes

Source: `EXT:/src/nvidia/generated/g_gpu_class_list.c:3563-3727` & `EXT:/src/nvidia/generated/g_allclasses.h`.

| Category | Class Name | Hex ID | Header & Line | Engine Binding in `halGB20BClassDescriptorList` |
|---|---|---|---|---|
| **Compute** | `BLACKWELL_COMPUTE_B` | `0xCEC0` | `clcec0.h:27`, `g_allclasses.h:1110` | `ENG_GR(0..7)` (`g_gpu_class_list.c:3635-3642`) |
| **3D / Graphics** | `BLACKWELL_B` | `0xCE97` | `clce97.h:27`, `g_allclasses.h:1106` | `ENG_GR(0..3)` (`g_gpu_class_list.c:3629-3632`) |
| **Inline-to-Memory** | `BLACKWELL_INLINE_TO_MEMORY_A` | `0xCD40` | `clcd40.h:27`, `g_allclasses.h:1114` | `ENG_GR(0..3)` (`g_gpu_class_list.c:3655-3658`) |
| **2D** | `FERMI_TWOD_A` | `0x902D` | `cl902d.h:27`, `g_allclasses.h:842` | `ENG_GR(0..3)` (`g_gpu_class_list.c:3662-3665`) |
| **DMA Copy** | `BLACKWELL_DMA_COPY_A` / `_B` | `0xC9B5` / `0xCAB5` | `clc9b5.h:27`, `clcab5.h:27` | `ENG_CE(0..3)` / `ENG_CE(0..7)` (`g_gpu_class_list.c:3643-3654`, 2 physical CEs) |
| **Channel GPFIFO** | `BLACKWELL_CHANNEL_GPFIFO_A` / `_B` | `0xC96F` / `0xCA6F` | `clc96f.h:27`, `clca6f.h:33` | `ENG_KERNEL_FIFO` (`:3633-3634`) + `C86F`, `C56F`, `C46F`, `C36F` |
| **Usermode** | `BLACKWELL_USERMODE_A` .. `VOLTA_USERMODE_A` | `0xC761` .. `0xC361` | `g_allclasses.h:562-578`, `clc361.h:27` | `ENG_GPU` (`:3628,3659,3677,3721,3723`) |
| **TSG / CtxShare / VAS** | `KEPLER_CHANNEL_GROUP_A` / `FERMI_CONTEXT_SHARE_A` / `FERMI_VASPACE_A` | `0xA06C` / `0x9067` / `0x90F1` | `cla06c.h:33`, `cl9067.h:33`, `cl90f1.h:33` | `ENG_KERNEL_FIFO` (`:3679,3661`), `ENG_DMA` (`:3666`) |
| **Profiler** | `GF100_PROFILER`, `MAXWELL_PROFILER_CONTEXT`, `MAXWELL_PROFILER_DEVICE`, `MAXWELL_PROFILER` | `0x90CC`, `0xB1CC`, `0xB2CC`, `0xB0CC` | `EXT:/src/nvidia/generated/g_gpu_class_list.c:3572,3576-3577,3681` | `gpuGetNoEngClassList_GB20B` (`:3572,3576-3577`, no engine) / `ENG_INVALID` (`:3681` in `gpuGetEngClassDescriptorList_GB20B` for `MAXWELL_PROFILER`) |
| **Explicitly Excluded** | `BLACKWELL_COMPUTE_A` (`0xCDC0`), `BLACKWELL_A` (`0xCD97`), `KEPLER_INLINE_TO_MEMORY_B` (`0xA140`), `HOPPER_DMA_COPY_A` (`0xC8B5`), `AMPERE_DMA_COPY_A`/`B` (`0xC6B5`/`0xC7B5`) | — | `clcdc0.h:28`, `clcd97.h:27`, `cla140.h:27`, `clc8b5.h:27` | **Absent** from `halGB20BClassDescriptorList` (`g_gpu_class_list.c:3622-3724`) |

### 5.3 `KernelHwpm`, `KernelPmu`, and `KernelPerf`

- **`KernelHwpm`**: `EXT:/src/nvidia/generated/g_kern_hwpm_nvoc.c:311` binds **`khwpmGetCblockInfo_GB20B`** (`EXT:/src/nvidia/src/kernel/gpu/hwpm/arch/blackwell/kern_hwpm_gb20b.c:36-47`). Reading `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_perf.h:27-28`:
  - `NV_PERF_PMASYS_CBLOCK_BPC_CONFIG_SECURE__SIZE_1 = 2` (CBLOCKs per SYS chiplet)
  - `NV_PERF_PMASYS_CHANNEL_OUTBASE__SIZE_2 = 2` (channels per CBLOCK)
  - `EXT:/src/nvidia/src/kernel/gpu/hwpm/kern_hwpm.c:151-154` computes `maxPmaChannels = maxCblocksPerPma * maxChannelPerCblock * numPma` (`2 * 2 * numPma`).
  - `EXT:/src/nvidia/src/kernel/gpu/hwpm/profiler_v2/kern_profiler_v2_ctrl.c:310-465` binds PMA streaming (`pmaChannelIdx`, `pNumBytesBufDesc`, `pRecordBufDesc`) and `ctxsw` PM context-switch mode (`GR_CTX_BUFFER_PM`, `EXT:/src/nvidia/src/kernel/gpu/gr/kernel_graphics.c:154`) to channels/GR contexts.
- **`KernelPmu`**: `EXT:/src/nvidia/generated/g_kern_pmu_nvoc.c:251` binds `kpmuGetIsSelfInit_88bc07` (inline returning `NV_TRUE` at `EXT:/src/nvidia/generated/g_kern_pmu_nvoc.h:367-369`), which `kpmuGetIsSelfInit` callers at `EXT:/src/nvidia/src/kernel/gpu/pmu/kern_pmu.c:84,102,116,130` check to trigger PMU reserved memory sizing (`0x900000` backing store, `PMU_RESERVED_MEMORY_SURFACES_SIZE`, and `4 KiB` misc); `kpmuConstructEngine_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/pmu/kern_pmu.c:42`); `kpmuStateInitLocked_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/pmu/kern_pmu.c:254`).
- **`KernelPerf`**: bare-metal `GB20B` (`PF_KERNEL_ONLY`) binds `kperfGpuBoostSyncStateInit_IMPL` (`EXT:/src/nvidia/generated/g_kern_perf_nvoc.c:253`), whereas `kperfGpuBoostSyncStateInit_56cd7a` (`EXT:/src/nvidia/generated/g_kern_perf_nvoc.c:248`) is `RmVariantHal: VF`-only (`EXT:/src/nvidia/generated/g_kern_perf_nvoc.c:246`); `kperfConstructEngine_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/perf/kern_perf.c:46`); `kperfStateInitLocked_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/perf/kern_perf.c:55`); `kperfStateLoad_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/perf/kern_perf.c:82`).

---

## 6. RMAPI / UVM Channel Ops (`nv_gpu_ops.c`, `rm-gpu-ops.c`, `nvidia-uvm`)

### 6.1 `rm-gpu-ops.c` & `nv_gpu_ops.c` Bridge

`EXT:/src/nvidia/arch/nvalloc/unix/src/rm-gpu-ops.c:31-1040` exports the `rm_gpu_ops_*` kernel-to-RM entrypoints (wrapping `NV_ENTER_RM_RUNTIME` / `NV_EXIT_RM_RUNTIME` around `nvGpuOps*` implementations in `EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c`):
- **Session / Device / VAS / Memory**: `rm_gpu_ops_create_session` (`:31`), `rm_gpu_ops_device_create` (`:54`), `rm_gpu_ops_address_space_create` (`:82`), `rm_gpu_ops_dup_address_space` (`:100`), `rm_gpu_ops_memory_alloc_fb`/`sys` (`:127,152`), `rm_gpu_ops_pma_alloc_pages` (`:218`), `rm_gpu_ops_tsg_allocate`/`destroy` (`:274,284`).
- **Channel Lifecycle**:
  - `rm_gpu_ops_channel_allocate` (`rm-gpu-ops.c:289-299`) -> `nvGpuOpsChannelAllocate` (`nv_gpu_ops.c:5731-6135+`): allocates GPFIFO ring (`gpFifoEntries`), error notifier, USERD physical memory (`hUserdPhysHandle`), channel object (`BLACKWELL_CHANNEL_GPFIFO_A` `0xC96F`), `GP100_UVM_SW` fault-cancel SW method class for non-SEC2 channels (`nv_gpu_ops.c:6112-6123`), maps `controlPage` (`GPGet`/`GPPut` at `:6128-6129`), and retrieves the doorbell token via **`nvGpuOpsGetWorkSubmissionInfo`** (`nv_gpu_ops.c:5600-5640`):
    - Calls `NVC36F_CTRL_CMD_GPFIFO_GET_WORK_SUBMIT_TOKEN` (`:5620`).
    - Sets `channel->workSubmissionOffset = (NvU32 *)((NvU8*)rmSubDevice->clientRegionMapping + NVC361_NOTIFY_CHANNEL_PENDING)` (`:5626`).
    - Caches `channel->workSubmissionToken = params.workSubmitToken` (`:5627`).
  - `rm_gpu_ops_retain_channel` (`rm-gpu-ops.c:732-744`), `rm_gpu_ops_bind_channel_resources` (`:750-758`), `rm_gpu_ops_release_channel` (`:764-768`).
  - **`rm_gpu_ops_stop_channel` -> `nvGpuOpsStopChannel`** (`rm-gpu-ops.c:773-779`, `EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:10920-10992`):
    - Acquires `RMAPI_LOCK_FLAGS_READ` (`:10933`), resolves `pKernelChannel` (`:10942`), validates `serverutilGetResourceRef` (`:10951`), then calls:
      ```c
      stopChannelParams.bImmediate = bImmediate;
      NV_ASSERT_OK(
          pRmApi->Control(pRmApi, RES_GET_CLIENT_HANDLE(pKernelChannel),
                          RES_GET_HANDLE(pKernelChannel),
                          NVA06F_CTRL_CMD_STOP_CHANNEL,
                          &stopChannelParams, sizeof(stopChannelParams))); // line 10961-10967
      ```
    - Clears `pKernelChannel->bIsContextBound = NV_FALSE` (`:10969`), and for `UVM_GPU_CHANNEL_ENGINE_TYPE_GR` calls **`NV2080_CTRL_CMD_GPU_EVICT_CTX`** on `NV2080_ENGINE_TYPE_GR(0)` (`:10971-10988`).
    - When a channel or GR engine is wedged, GSP-RM fails/times out the `NVA06F_CTRL_CMD_STOP_CHANNEL` RPC, triggering the `NV_ASSERT_OK` backtrace at `nv_gpu_ops.c:10961`.

### 6.2 `nvidia-uvm` Channel & Host HAL (`KO:/nvidia-uvm/`)

Verified identical between `KO:/nvidia-uvm/*` and `EXT:/kernel-open/nvidia-uvm/*` (`diff -q` rc=0):
- `KO:/nvidia-uvm/uvm_blackwell_host.c:27-350`: emits `C96F` (`BLACKWELL_CHANNEL_GPFIFO_A`) `MEM_OP_A..D` methods (`NV_PUSH_4U(C96F, MEM_OP_A, ..., MEM_OP_D, ...)` at `:188-196,248-274,308-319`) for `MMU_TLB_INVALIDATE` / `MMU_TLB_INVALIDATE_TARGETED` (up to `PDE4`, the highest page-table level on Blackwell per `:224`) and L2 invalidations.
- `KO:/nvidia-uvm/uvm_user_channel.c:92-214`: `uvm_user_channel_create` retains a user channel via `nvUvmInterfaceRetainChannel` (`:141-145`) and populates `instance_ptr` (`UVM_APERTURE_SYS` when `channel_info->sysmem`), `hw_runlist_id`, `hw_channel_id`, `subctx_id`, `tsg.id`, `clear_faulted_token`, `chram_channel_register`, and `runlist_pri_base_register` (`:155-175`).
- `KO:/nvidia-uvm/uvm_channel.c:133-248`: manages `uvm_channel_pool_t` locking, `gpfifo_entries[]` ring pointers (`gpu_get` vs `cpu_put`), and tracking semaphore completion.

### 6.3 RM Escape Ioctls (`EXT:/src/nvidia/arch/nvalloc/unix/include/nv_escape.h:27-54`)

- `NV_ESC_RM_ALLOC_MEMORY` (`0x27`), `NV_ESC_RM_FREE` (`0x29`), `NV_ESC_RM_CONTROL` (`0x2A`), `NV_ESC_RM_ALLOC` (`0x2B`), `NV_ESC_RM_IDLE_CHANNELS` (`0x41`), `NV_ESC_RM_MAP_MEMORY` (`0x4E`), `NV_ESC_RM_UNMAP_MEMORY` (`0x4F`), `NV_ESC_RM_MAP_MEMORY_DMA` (`0x57`), `NV_ESC_RM_UNMAP_MEMORY_DMA` (`0x58`).
- Card / FD ioctls (`KO:/common/inc/nv-ioctl-numbers.h:31-32`): `NV_ESC_CARD_INFO` (`0xC8`), `NV_ESC_REGISTER_FD` (`0xC9`).

---

## 7. `OMG:/native/gpu/` Clean-Room Crosswalk & SM121 Troubleshooting Pitfalls

### 7.1 `OMG:/native/gpu/` Submission & Teardown Crosswalk vs. `580.173.02`

| Stage | `OMG:/native/gpu/` Implementation & Citation | `580.173.02` `GB20B` Source Grounding |
|---|---|---|
| **Device Opens** | `nvstart` (`OMG:/native/gpu/context.om:594`, `:632`) opens `/dev/nvidiactl`, `/dev/nvidia0`; `nvfull` (`OMG:/native/gpu/context.om:1041`) opens 2 `/dev/nvidia-uvm` FDs; `agfull` (`OMG:/native/gpu/context.om:184`) / `OMG:/native/gpu/aien_m16.om:233` opens `/dev/aien-gpu` | `KO:/common/inc/nv-ioctl-numbers.h:31-32` (`NV_ESC_CARD_INFO` `0xC8`, `NV_ESC_REGISTER_FD` `0xC9`); `KO:/nvidia-uvm/uvm_linux_ioctl.h:32` (`UVM_INITIALIZE = 0x30000001`); `KO:/nvidia-uvm/uvm_ioctl.h:1087` (`UVM_MM_INITIALIZE = 75`) |
| **Root / Dev / Subdev / VAS** | `nvalc(0, 65=0x41, 0)` (`OMG:/native/gpu/context.om:602`), `128=0x0080` (`OMG:/native/gpu/context.om:655`), `8320=0x2080` (`OMG:/native/gpu/context.om:662`), `112=0x0070` (`NV01_MEMORY_SYSTEM_DYNAMIC`, `0x1ffffffffffff` at `OMG:/native/gpu/context.om:1070`), `37105=0x90F1` (`FERMI_VASPACE_A` `VA_LIMIT = 0x1fffffb000000` at `OMG:/native/gpu/context.om:1078` and `OMG:/native/gpu/context.om:1080`, `4 KiB` page); `NV2080_CTRL_CMD_GR_GET_INFO_V2` (`0x20801228`, `OMG:/native/gpu/context.om:702`) verifies `nvsm == 2564` (`OMG:/native/gpu/context.om:706-708`) | `NV01_ROOT_CLIENT`, `NV01_DEVICE_0`, `NV20_SUBDEVICE_0`, `NV01_MEMORY_VIRTUAL`, `NV01_MEMORY_SYSTEM_DYNAMIC`, `FERMI_VASPACE_A` (`EXT:/src/nvidia/generated/g_allclasses.h:276,288,292,349,352,846`); `NV0000_CTRL_CMD_GPU_GET_ID_INFO_V2` (`0x205`, `ctrl0000gpu.h:172`); `NV0080_CTRL_CMD_GPU_GET_CLASSLIST_V2` (`0x800292`, `ctrl0080gpu.h:506`); `NV2080_CTRL_CMD_GR_GET_INFO_V2` (`0x20801228`, `ctrl2080gr.h:1457`); `NV2080_CTRL_CMD_GPU_GET_GID_INFO` (`0x2080014a`, `ctrl2080gpu.h:1775`); `UVM_REGISTER_GPU` (`37`) / `UVM_REGISTER_GPU_VASPACE` (`25`, `uvm_ioctl.h:400,532`) |
| **Memory Alloc & Caching** | `nvalloc_ex` (`OMG:/native/gpu/context.om:904-1025`): `0x003E` (`62`, `NV01_MEMORY_SYSTEM`, `NV_MEMORY_ALLOCATION_PARAMS` at `EXT:/src/common/sdk/nvidia/inc/nvos.h:1608-1642`: `+8` `flags=0xC101` at `OMG:/native/gpu/context.om:930`, `+24` `attr=0x1A000000` at `OMG:/native/gpu/context.om:931`, `+28` `attr2=9` uncached vs `attr2=5` cached at `OMG:/native/gpu/context.om:932-936`, `+32` `format=6` at `OMG:/native/gpu/context.om:937`); `NV_ESC_RM_MAP_MEMORY` (`0xC038464E` at `OMG:/native/gpu/context.om:749`), UVM external range (`73` at `:968`), `NV_ESC_RM_MAP_MEMORY_DMA` (`0xC0404657`, `flags=0x8110` at `:981-983`), UVM map external (`33` at `:1006`). `gkopen_ex` (`OMG:/native/gpu/gk.om:2705-2725`) sets `cached=false` for slots `0..4` and `cached=true` only for slot `5` (arena). | `NVOS32_ATTR_COHERENCY_*` (`EXT:/src/common/sdk/nvidia/inc/nvos.h:1084-1090`); `KO:/common/inc/os/nv_memory_type.h:30-35` (`NV_MEMORY_CACHED=0`, `UNCACHED=1`, `WRITECOMBINED=2`); `KO:/nvidia/nv-mmap.c:342-393` & `KO:/nvidia/nv.c:3312,3386` (forces `NV_MEMORY_UNCACHED` + `at->flags.aliased = NV_TRUE` on `NVCPU_AARCH64`) |
| **USERD, TSG, Channel, Engine** | `nvchan` (`OMG:/native/gpu/context.om:1178-1300`): `0xC361` (`50017`, `OMG:/native/gpu/context.om:1192`) mapped uncached via `/dev/nvidia0` (`:1197`), `0xA06C` (`41068`, `:1205`), `0x9067` (`36967`, `:1214`), uncached `nvfifo` (`64 KiB`, `:1219`), cached `nvnotify` (`1 MiB`, `:1224`), `0xC96F` (`51567` with `userdOffset=8192` in `nvfifo`, `gpEntries=1024`, `:1230-1238`), `0xCEC0` (`52928` with 50x100 ms retry on `81 = 0x51 = NV_ERR_NO_MEMORY`, `:1246-1258`), UVM register channel (`27`, `:1286`), schedule TSG (`0xA06C0101`, `:1294`). | `BLACKWELL_CHANNEL_GPFIFO_A`, `BLACKWELL_COMPUTE_B`, `FERMI_CONTEXT_SHARE_A`, `KEPLER_CHANNEL_GROUP_A`, `VOLTA_USERMODE_A` (`EXT:/src/nvidia/generated/g_gpu_class_list.c:3633,3635,3661,3679,3723`); `kchannelIsUserdAddrSizeValid_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_channel_gb10b.c:38-47`); `NV_RAMRL_ENTRY_CHAN_USERD_PTR_LO` & `NV_RAMRL_ENTRY_CHAN_USERD_PTR_HI_HW` (`EXT:/src/common/inc/swref/published/blackwell/gb10b/dev_ram.h:27-28`); `NVA06C_CTRL_CMD_GPFIFO_SCHEDULE` (`EXT:/src/common/sdk/nvidia/inc/ctrl/ctrla06c.h:97`); `KO:/nvidia/nv-mmap.c:567-598` (`IS_REG_OFFSET` & `IS_UD_OFFSET` force `NV_MEMORY_UNCACHED`) |
| **Work Submit Token & Doorbell** | `nvctrl(f, 0xC36F0108, 4)` (`OMG:/native/gpu/context.om:1264`) -> `nvtoken`; `nvsend` (`OMG:/native/gpu/context.om:1330-1341`) builds `(va \| (words << 42) \| (1 << 41))`; `nvpush` (`OMG:/native/gpu/context.om:1344-1348`) writes GP entry to `nvfifo + (p%1024)*8`, writes `GPPut` at `nvfifo + 8332` (`0x2000 + 0x8C`), writes `nvtoken` to `nvbar + 144` (`0x90`). `OMG:/native/gpu/aien_m16.om:316-330` adds `cpufence` around writes and tests negative control (withholding doorbell keeps marker `0`). | `NVC36F_CTRL_CMD_GPFIFO_GET_WORK_SUBMIT_TOKEN` (`0xC36F0108`, `EXT:/src/common/sdk/nvidia/inc/ctrl/ctrlc36f.h:79`) -> `kfifoGenerateWorkSubmitTokenHal_GB202` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:50-85`); `NV_VIRTUAL_FUNCTION_DOORBELL_RUNLIST_ID`, `NV_VIRTUAL_FUNCTION_DOORBELL_VECTOR`, `NV_VIRTUAL_FUNCTION_DOORBELL_RUNLIST_DOORBELL_ENABLE` (`EXT:/src/common/inc/swref/published/blackwell/gb202/dev_vm.h:27-32`); `Nvc96fControl::GPPut` at `0x008c` (`EXT:/src/common/sdk/nvidia/inc/class/clc96f.h:30-31`); `NVC96F_GP_ENTRY*` (`clc96f.h:91-102`); `NVC361_NOTIFY_CHANNEL_PENDING` at `0x90` (`EXT:/src/common/sdk/nvidia/inc/class/clc361.h:33`) |
| **Compute Kickoff & L2 Coherency** | `gkbody`/`gbtail` (`OMG:/native/gpu/gk.om:2484-2537`); `gbrel`/`gbbuild` (`OMG:/native/gpu/launch.om:193-228`); `gbappend` shader invalidation (`gbrel`, `gbmth`, `gbemit` at `OMG:/native/gpu/batch.om:94-98`); optional `L2_SYSMEM_NCOH_INVALIDATE` (`0x88000000` at `OMG:/native/gpu/gk.om:2498`), inline DMA cbank+args+QMD, `RELEASE_WFI` mark1 (`0x44444444` at `OMG:/native/gpu/gk.om:2530`), `L2_FLUSH_DIRTY` (`0x80000000` at `OMG:/native/gpu/gk.om:2535`), `RELEASE_WFI` mark2 (`0x46464646` at `OMG:/native/gpu/gk.om:2536`). `OMG:/native/gpu/ring.om:6-11,251-262` enforces `nvalloc(..., false)` + `cpufence`/`cpurelax`. | `NVC96F_MEM_OP_D` (`0x34`) `_OPERATION_L2_FLUSH_DIRTY` (`0x10`, `0x80000000`) & `_L2_SYSMEM_NCOH_INVALIDATE` (`0x11`, `0x88000000`) (`EXT:/src/common/sdk/nvidia/inc/class/clc96f.h:67-73`); `NVC96F_SEM_EXECUTE_RELEASE_WFI` (`20:20`, `clc96f.h:85`); `NVC5C0_INVALIDATE_SHADER_CACHES` (`EXT:/src/common/sdk/nvidia/inc/class/clc5c0.h:221-236`) |
| **Teardown / Stop** | `nvchstop` (`OMG:/native/gpu/context.om:1129-1175`) unregisters UVM channel (`28`), frees `0xCEC0`, `0x9067`, `0xA06C`, `0xC96F` via `NV_ESC_RM_FREE` (`0xC0104629`), drops `nvchva`; `nvstop` (`OMG:/native/gpu/context.om:419-573`) unmaps `nvbar`, frees `0xC361`, unregisters UVM VAS/GPU (`26`/`38`), closes FDs once (`nvstate=2`). | `EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:10960-10988` issues `NVA06F_CTRL_CMD_STOP_CHANNEL` + `NV2080_CTRL_CMD_GPU_EVICT_CTX`; `kfifoStartChannelHalt_GB202` / `kfifoCompleteChannelHalt_GB202` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:283-361`) |

### 7.2 Concrete Troubleshooting Pitfalls for Independent SM121 Drivers

1. **Grace ARM64 Cached vs. Uncached/WC GPFIFO, USERD, QMD, Marks & `DSB` Ordering**:
   - `OMG:/native/gpu/gk.om:2716-2719` documents that when GPU-cached slots are used for completion marks/QMD/GPFIFO, `"a release sat in L2 about 1.06 s"`; `OMG:/native/gpu/ring.om:6-7` enforces `nvalloc(..., false)` to bypass non-coherent GPU L2.
   - On Linux ARM64 (`KO:/nvidia/nv.c:3312,3386`, `KO:/nvidia/nv-mmap.c:349-363,567-598`), `USERD` (`IS_UD_OFFSET`) and BAR0 registers (`IS_REG_OFFSET`) force `NV_MEMORY_UNCACHED`, and uncached system memory uses `at->flags.aliased = NV_TRUE` + `NV_MEMORY_UNCACHED`.
   - On weakly ordered Grace ARM64, `nvpush` (`OMG:/native/gpu/context.om:1344-1348`) lacks explicit `cpufence` (`DSB SY`) between writing the GPFIFO entry, writing `GPPut` (`USERD+0x8C`), and writing `BAR0+0x90`, whereas `OMG:/native/gpu/aien_m16.om:316-330` explicitly brackets every step with `cpufence`. Omitting `DSB` before the doorbell write risks the GPU reading a stale `GPPut` or stale GPFIFO slot!
2. **Work Submit Token Bit-30 & `0xC36F0108` / `BAR0+0x90`**:
   - On `GB20B`, `kfifoGenerateWorkSubmitTokenHal_GB202` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:50-85`) sets **bit 30 (`NV_VIRTUAL_FUNCTION_DOORBELL_RUNLIST_DOORBELL_ENABLE` = `0x1`, `EXT:/src/common/inc/swref/published/blackwell/gb202/dev_vm.h:27-32`)**, whereas `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:626-628` places `NV_VIRTUAL_FUNCTION_DOORBELL_RUNLIST_DOORBELL` at bit 22 (`NV_VIRTUAL_FUNCTION_DOORBELL_RUNLIST_DOORBELL_ENABLE` = `0x0`). Always obtain the token via `NVC36F_CTRL_CMD_GPFIFO_GET_WORK_SUBMIT_TOKEN` (`0xC36F0108`) or construct `(chId & 0xfff) | ((runlistId & 0x7f) << 16) | (1U << 30)` and write it to `USERMODE + 0x90` (`NVC361_NOTIFY_CHANNEL_PENDING`, `EXT:/src/common/sdk/nvidia/inc/class/clc361.h:33`).
3. **40-Bit vs. 39/41/52-Bit DMA & VA Limits**:
   - GPFIFO entries (`NVC96F_GP_ENTRY0_GET` `[31:2]` + `GP_ENTRY1_GET_HI` `[7:0]`, `EXT:/src/common/sdk/nvidia/inc/class/clc96f.h:95,98`) only address **40 bits** (`< 1 TiB = 0x10000000000` enforced at `OMG:/native/gpu/context.om:756,1331`; `nvchan` / `nvnext` `< 1 TiB - 64 MiB = 0xfffc000000` at `OMG:/native/gpu/context.om:1269`; `nvcpumap` GPU buffer guard `< 40 bits` at `OMG:/native/gpu/context.om:717`; contrast `OMG:/native/gpu/context.om:959,1078`, which enforce the 49-bit `0x1fffffb000000` `FERMI_VASPACE_A` VA ceiling) unless `SET_PB_SEGMENT_EXTENDED_BASE` (`clc96f.h:111`) is emitted first.
   - `kchannelIsUserdAddrSizeValid_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_channel_gb10b.c:38-47`, `EXT:/src/common/inc/swref/published/blackwell/gb10b/dev_ram.h:27-28`) accepts **52-bit** physical USERD addresses, while `NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS` is **41 bits** (`EXT:/src/common/inc/swref/published/blackwell/gb10b/hwproject.h:27`) and `gpuarchGetDmaAddrWidth_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_arch_gb10b.c:32-42`) caps `GB10B` instance-block DMA to **40 bits** (while `KO:/nvidia/nv.c:3167-3189` configures `dma_set_mask` dynamically and `KO:/nvidia/nv-platform.c:1152-1155` uses `DMA_BIT_MASK(39)` on platform devices).
4. **`NV_ERR_NO_MEMORY` (`0x51`) at `_memdescAllocInternal` (`EXT:/src/nvidia/src/kernel/gpu/mem_mgr/mem_desc.c:1359`) During `0xCEC0` GR Context Allocation**:
   - Historical `spark` `/var/log/kern.log` (`2026-11-18T13:35:40..45`, `24` `mem_desc.c:1359` entries in that burst; `1,671` total across `2026-11-17`–`2026-11-28`) recorded:
     `NVRM: nvCheckOkFailedNoLog: Check failed: Out of memory [NV_ERR_NO_MEMORY] (0x00000051) returned from _memdescAllocInternal(pMemDesc) @ mem_desc.c:1359`
     unwinding through `memdescTagAllocList` / `NV_ASSERT_OK_OR_RETURN` (`EXT:/src/nvidia/src/kernel/gpu/gr/kernel_graphics_context.c:1178`); `kgrctxAllocMainCtxBuffer` (`EXT:/src/nvidia/src/kernel/gpu/gr/kernel_graphics_context.c:1387`); `kgrctxAllocCtxBuffers` (`EXT:/src/nvidia/src/kernel/gpu/gr/kernel_graphics_object.c:215`).
   - `EXT:/src/nvidia/src/kernel/gpu/gr/kernel_graphics.c:138-139` defaults all `GR_CTX_BUFFER_*` allocations to `ADDRLIST_FBMEM_PREFERRED` + `NV_MEMORY_UNCACHED` (`memmgrSetMemDescPageSize_HAL` / `RM_ATTR_PAGE_SIZE_4KB` at `EXT:/src/nvidia/src/kernel/gpu/gr/kernel_graphics_context.c:1172`). On `ZERO_FB` `GB20B`, transient sysmem/CMA or GSP context-buffer pool pressure causes `0xCEC0` creation to return `0x51` (`81`), explaining the `50 × 100 ms` retry loop in `OMG:/native/gpu/context.om:1246-1258`.
5. **`NVA06F_CTRL_CMD_STOP_CHANNEL` Teardown Ordering & Timeouts**:
   - `nvGpuOpsStopChannel` (`EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:10960-10988`) issues `NVA06F_CTRL_CMD_STOP_CHANNEL` followed by `NV2080_CTRL_CMD_GPU_EVICT_CTX` (`NV2080_ENGINE_TYPE_GR(0)`). Independent drivers must halt/preempt (`kfifoStartChannelHalt_GB202` + `kfifoCompleteChannelHalt_GB202`) and evict GR contexts before releasing TSG/VAS/memory objects, and never retry driver frees after closing device FDs (`OMG:/native/gpu/context.om:506,558`).
6. **`SM121` Class IDs & `nvsm = 2564` vs. `SM121`**:
   - `GB20B` `halGB20BClassDescriptorList` (`EXT:/src/nvidia/generated/g_gpu_class_list.c:3629-3658`) binds `BLACKWELL_B` (`0xCE97`), `BLACKWELL_CHANNEL_GPFIFO_A`, `BLACKWELL_COMPUTE_B` (`0xCEC0`), `BLACKWELL_DMA_COPY_A`/`B` (`0xC9B5`/`0xCAB5`), and `BLACKWELL_INLINE_TO_MEMORY_A` (`0xCD40`); it excludes `0xCDC0`, `0xCD97`, `0xA140`, or `0xC8B5`. Furthermore, RM reports compute capability `nvsm == 2564` (`SM10.04` via `NV2080_CTRL_CMD_GR_GET_INFO_V2`) even though the target SASS ISA is `SM121` (`OMG:/native/gpu/context.om:706-708`).
