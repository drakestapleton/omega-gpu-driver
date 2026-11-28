# 05 — Interrupts, Fault Recovery, Display Modeset (`nvidia-modeset` / `nvidia-drm`), & Live `spark` Grounding (`SM121` / `GB20B`)

**Target Silicon & Driver:** NVIDIA GB10 Grace Blackwell Superchip (`SM121` / `GB20B`, PCI `10de:2e12` at `000f:01:00.0`, `BOOT_0=0x1bb000a1`, `BOOT_42=0x1bba1000`, `subsys=10de:0000`, single 64 MiB BAR0, IOMMU group 20) on NVIDIA Open Kernel Modules `580.173.02` (`aarch64`).

**Citation Roots:**
- `KO:/<relpath>:<line>` — `/usr/src/nvidia-580.173.02/<relpath>` (identical to `EXT:/kernel-open/<relpath>`).
- `EXT:/<relpath>:<line>` — `~/workspace/_ext/open-gpu-kernel-modules-580.173.02/<relpath>` (`20e4e6e`).
- `OMG:/<relpath>:<line>` — `<omega-helix>/<relpath>`.

---

## 1. Interrupt Tree, MSI-X, `SwIntr`, UVM Bridge, & `SEC_FAULT` (F10a)

### 1.1 Linux OS ISR, Threaded Bottom Half, & MSI-X Architecture

Linux `nvidia.ko` caps MSI-X vectors per GPU at `NV_RM_MAX_MSIX_LINES = 8` (`KO:/common/inc/nv.h:842`), while serializing both top-half and bottom-half execution per GPU across all active MSI-X vectors so core RM interrupt state never runs concurrently on multiple CPUs.

#### MSI-X & MSI Setup Sequence

| Component / Symbol | Source Citation | Verified Mechanism & Details |
|---|---|---|
| `NV_RM_MAX_MSIX_LINES` | `KO:/common/inc/nv.h:842` | `#define NV_RM_MAX_MSIX_LINES 8` — hard upper bound on MSI-X vectors allocated per GPU. |
| `nv_get_max_irq` | `KO:/common/inc/nv-msi.h:63-83` | Reads PCIe MSI-X capability (`PCI_CAP_ID_MSIX` + `PCI_MSIX_FLAGS`), returning `(ctrl & PCI_MSIX_FLAGS_QSIZE) + 1` (on live `000f:01:00.0`, `lspci` shows `Count=9`, so `nv_init_msix` clamps `9 -> 8`). |
| `nv_pci_enable_msix` | `KO:/common/inc/nv-msi.h:85-99` | Calls `pci_enable_msix_range(nvl->pci_dev, nvl->msix_entries, nvec, nvec)`, requiring exact `nvec` vectors and setting `nvl->num_intr = nvec`. |
| `nv_init_msix` | `KO:/nvidia/nv-msi.c:67-146` | Initializes `nvl->msix_isr_lock`, allocates `nvl->msix_bh_mutex`, clamps `nv_get_max_irq` to `NV_RM_MAX_MSIX_LINES` (`8`), allocates `msix_entries` and `irq_count`, calls `nv_pci_enable_msix`, and sets `NV_FLAG_USES_MSIX`. |
| `nv_init_msi` | `KO:/nvidia/nv-msi.c:28-65` | Fallback single-vector MSI via `pci_enable_msi(nvl->pci_dev)`, setting `NV_FLAG_USES_MSI` and `nvl->num_intr = 1`. |
| `nv_request_msix_irq` | `KO:/nvidia/nv-msi.c:141-166` | Loops `0 .. nvl->num_intr - 1`, registering `request_threaded_irq(msix_entries->vector, nvidia_isr_msix, nvidia_isr_msix_kthread_bh, nv_default_irq_flags(nv), nv_device_name, (void *)nvl)`. |
| `nv_linux_state_t` IRQ fields | `KO:/common/inc/nv-linux.h:1358-1375` | Holds `bottom_half_q`, `bottom_half_q_item`, `isr_bh_unlocked_mutex`, `num_intr`, `msix_isr_lock`, `msix_bh_mutex`, and `msix_entries`. |
| Probe-time attach | `KO:/nvidia/nv.c:1393-1474` | Checks `nvl->pci_dev->msix_cap && rm_is_msix_allowed(sp, nv)` (`EXT:/src/nvidia/arch/nvalloc/unix/src/unix_intr.c:1083-1106` -> `gpumgrIsDeviceMsixAllowed`) -> `nv_init_msix` else `nv_init_msi`; attaches threaded IRQ(s); initializes `isr_bh_unlocked_mutex`, `bottom_half_q_item` (`nvidia_isr_bh_unlocked`), `bottom_half_q`, and `queue.nvk` (`"nv_queue"`). |

#### Top-Half -> Bottom-Half Execution Pipeline

```
PCIe MSI-X Vector[0..7]
   │
   ▼
nvidia_isr_msix() [KO:/nvidia/nv.c:2796-2819]
   │  NV_SPIN_LOCK(&nvl->msix_isr_lock)    <-- serializes all 8 MSI-X vectors on this GPU
   ▼
nvidia_isr() [KO:/nvidia/nv.c:2825-2939]
   ├──► 1. rm_gpu_handle_mmu_faults(..., &rm_serviceable_fault_cnt)
   │       (On IS_GSP_CLIENT, GSP-RM owns non-replayable shadow copy; rm_gpu_copy_mmu_faults -> NV_OK)
   ├──► 2. nv_uvm_event_interrupt(nv_get_cached_uuid(nv))   [lockless UVM top-half, Subtrees 1..2]
   ├──► 3. rm_isr(..., &need_to_run_bottom_half_gpu_lock_held)
   │       └── osIsr() -> osInterruptPending() [EXT:/src/nvidia/arch/nvalloc/unix/src/unix_intr.c:173-602]
   │             ├─ Non-stall Subtree 0: lockless intrServiceNonStall_HAL()
   │             ├─ Low-latency display: intrGetPendingLowLatencyHwDisplayIntr_GB202()
   │             └─ If stall Subtrees 3..5 pending:
   │                  rmDeviceGpuLocksAcquire(GPU_LOCK_FLAGS_COND_ACQUIRE, RM_LOCK_MODULES_ISR)
   │                  rmDeviceGpuLockSetOwner(GPUS_LOCK_OWNER_PENDING_DPC_REFRESH)
   ├──► If need_to_run_bottom_half_gpu_lock_held: return IRQ_WAKE_THREAD
   │       │
   │       ▼
   │    nvidia_isr_msix_kthread_bh() [KO:/nvidia/nv.c:2950-2974]
   │       os_acquire_mutex(nvl->msix_bh_mutex)   <-- serializes kthreads sharing NV_DEV_STACK_ISR_BH
   │       └── nvidia_isr_common_bh() -> rm_isr_bh() -> RmIsrBottomHalf() [EXT:/src/nvidia/arch/nvalloc/unix/src/unix_intr.c:705-776]
   │             ├─ rmDeviceGpuLockSetOwner(current thread)
   │             ├─ intrServiceStall_HAL() -> intrServiceStall_IMPL() / intrProcessDPCQueue_IMPL()
   │             └─ rmDeviceGpuLocksReleaseAndThreadStateFreeDeferredIntHandlerOptimized()
   │
   └──► Else if rm_fault_handling_needed: queue nvl->bottom_half_q_item -> nvidia_isr_bh_unlocked() [KO:/nvidia/nv.c:2999-3035];
           calls RmIsrBottomHalfUnlocked() [EXT:/src/nvidia/arch/nvalloc/unix/src/unix_intr.c:778-816]
           (Immediately returns on IS_GSP_CLIENT(pGpu) at :790-793)
```

Key RM top/bottom-half details in `EXT:/src/nvidia/arch/nvalloc/unix/src/unix_intr.c`:
- **Lockless vs Conditional GPU Lock (`:173-562`)**: `osInterruptPending` allocates temporary state on a stack `TLS_ISR_ALLOCATOR_SIZE` allocator (`:242`). When `PDB_PROP_GPU_ALTERNATE_TREE_ENABLED && PDB_PROP_GPU_ALTERNATE_TREE_HANDLE_LOCKLESS` (`:265-343`), it runs `threadStateInitISRLockless`, services non-stall vectors locklessly (`intrGetPendingNonStall_HAL`, `intrCheckFecsEventbufferPending`, `intrServiceNonStall_HAL`), and reads stall vectors (`intrGetPendingStall_HAL`) while separating `MC_ENGINE_IDX_DISP_LOW`, `DISP`, and `TMR`. Only if stall work remains does it call `rmDeviceGpuLocksAcquire(..., GPU_LOCK_FLAGS_COND_ACQUIRE, RM_LOCK_MODULES_ISR)` (`:484`), transferring lock ownership to `GPUS_LOCK_OWNER_PENDING_DPC_REFRESH` (`:654`) when deferring to the threaded bottom half.
- **`osIsr` (`:564-602`)**: Verifies `INTERRUPT_TYPE_HARDWARE == intrGetIntrEn(pIntr)`, runs `osInterruptPending`, and calls `kbifCheckAndRearmMSI(pGpu, pKernelBif)` (`:591`).
- **`RmIsrBottomHalf` (`:705-776`)**: Refreshes the GPU lock owner to `osGetCurrentThread(&threadId)` (`:726-727`), initializes `pGpu->pDpcThreadState`, calls `intrServiceStall_HAL(pGpu, pIntr)` (`:756`) — plus `intrServiceNonStall_HAL` if non-lockless non-stall is active (`:758-763`) — and releases the GPU lock via `rmDeviceGpuLocksReleaseAndThreadStateFreeDeferredIntHandlerOptimized` (`:772`).
- **`IS_GSP_CLIENT` Delegation (`:786-793, 914-938`)**: `RmIsrBottomHalfUnlocked` (`:790-793`) returns immediately on `IS_GSP_CLIENT(pGpu)` because fatal fault interrupts are owned by GSP-RM rather than shared with CPU-RM. Likewise, `rm_gpu_copy_mmu_faults` (`:933-938`) returns `NV_OK` immediately on `IS_GSP_CLIENT(pGpu)` because GSP-RM copies non-replayable faults directly into the client shadow buffer.

---

### 1.2 `nvidia-uvm` Interrupt Ownership & Service Bridge

`nvidia-uvm.ko` owns replayable page-fault and access-counter interrupts directly from `nvidia_isr` without acquiring the RM GPU lock:

1. **Ownership Handshake**: During replayable fault buffer init/deinit (`KO:/nvidia-uvm/uvm_gpu_replayable_faults.c:188,308`), UVM calls `nvUvmInterfaceOwnPageFaultIntr(parent_gpu->rm_device, NV_TRUE)` (and `NV_FALSE` on teardown).
2. **Top-Half Dispatch (`KO:/nvidia-uvm/uvm_gpu_isr.c`)**: `nvidia_isr` (`KO:/nvidia/nv.c:2858`) invokes `nv_uvm_event_interrupt(nv_get_cached_uuid(nv))`:
   - **Replayable Faults (`KO:/nvidia-uvm/uvm_gpu_isr.c:86-119`)**: `schedule_replayable_faults_handler` acquires `parent_gpu->isr.interrupts_lock` and `down_trylock(&replayable_faults.service_lock.sem)`, checks `uvm_parent_gpu_replayable_faults_pending`, calls ref-counted `uvm_parent_gpu_replayable_faults_intr_disable` (`KO:/nvidia-uvm/uvm_gpu_isr.c:880-888`) to prevent interrupt storms while the fault buffer drains, and schedules `replayable_faults_isr_bottom_half_entry` onto `parent_gpu->isr.bottom_half_q`.
   - **Non-Replayable Faults (`KO:/nvidia-uvm/uvm_gpu_isr.c:121-155`)**: `schedule_non_replayable_faults_handler` inspects the RM/UVM shared circular shadow buffer (`uvm_parent_gpu_non_replayable_faults_pending`, populated by GSP-RM on `IS_GSP_CLIENT`) and schedules `non_replayable_faults_isr_bottom_half_entry`.
   - **Access Counters (`KO:/nvidia-uvm/uvm_gpu_isr.c:900-935`)**: `uvm_access_counters_intr_disable` / `enable` similarly ref-count access-counter notification interrupts.
3. **RM Service Bridge (`KO:/nvidia-uvm/uvm_gpu.c:1336-1348`)**: In `service_interrupts` (called by `uvm_gpu_check_ecc_error`), UVM asserts `!in_interrupt()` and invokes `nvUvmInterfaceServiceDeviceInterruptsRM(parent_gpu->rm_device)`.

---

### 1.3 `Intr` (`GB20B` `HalVarIdx 74`) HAL Bindings, CPU Intr Tree, & `SwIntr`

In `EXT:/src/nvidia/generated/g_intr_nvoc.c`, `GB20B` (`HalVarIdx 74`: `74 >> 5 == 2`, bit `1 << 10 == 0x00000400UL`) selects a hybrid Blackwell (`GB202`) + Hopper (`GH100`) + Ampere (`GA100`/`GA102`) + Turing (`TU102`) interrupt stack.

#### `GB20B` `Intr` NVOC Properties & HAL Bindings (`EXT:/src/nvidia/generated/g_intr_nvoc.c`)

- **Properties (`:234-320`)**:
  - `PDB_PROP_INTR_IS_MISSING = NV_FALSE` (`:234`)
  - `PDB_PROP_INTR_HOST_DRIVEN_ENGINES_REMOVED_FROM_PMC = NV_TRUE` (`:238-242`) — legacy PMC `INTR_EN` / `INTR_MASK` HALs are stubbed (`intrSetIntrMask_46f6a7`, `intrSetIntrEnInHw_d44104`, `intrGetIntrEnFromHw_b2b553` at `:976, 986, 996`)
  - `PDB_PROP_INTR_READ_ONLY_EVEN_NUMBERED_INTR_LEAF_REGS = NV_FALSE` (`:250-256`)
  - `PDB_PROP_INTR_ENUMERATIONS_ON_ENGINE_RESET = NV_FALSE` (`:261-268`)
  - `PDB_PROP_INTR_USE_TOP_EN_FOR_VBLANK_HANDLING = NV_TRUE` (`:272-276`)
  - `PDB_PROP_INTR_MASK_SUPPORTED = NV_TRUE` (`:284-288`)
  - `bDefaultNonstallNotify = NV_TRUE` (`:300-304`)
  - `bUseLegacyVectorAssignment = NV_FALSE` (`:316-320`)

| HAL Slot | `GB20B` Bound Symbol | Origin Chip / File | `g_intr_nvoc.c` Line |
|---|---|---|---|
| `__intrGetPendingLowLatencyHwDisplayIntr__` | `intrGetPendingLowLatencyHwDisplayIntr_GB202` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/blackwell/intr_gb202.c:44` | `:612` (`0x00000fe0UL`) |
| `__intrSetDisplayInterruptEnable__` | `intrSetDisplayInterruptEnable_GB202` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/blackwell/intr_gb202.c:77` | `:628` (`0x00000fe0UL`) |
| `__intrCacheDispIntrVectors__` | `intrCacheDispIntrVectors_GB202` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/blackwell/intr_gb202.c:102` | `:643` (`0x00000fe0UL`) |
| `__intrGetNumLeaves__` | `intrGetNumLeaves_GH100` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/hopper/intr_gh100.c:92` | `:788` |
| `__intrGetLeafSize__` | `intrGetLeafSize_GH100` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/hopper/intr_gh100.c:102` | `:802` |
| `__intrGetIntrTopNonStallMask__` | `intrGetIntrTopNonStallMask_GH100` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/hopper/intr_gh100.c:109` | `:816` |
| `__intrGetIntrTopLegacyStallMask__` | `intrGetIntrTopLegacyStallMask_GH100` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/hopper/intr_gh100.c:199` | `:830` |
| `__intrGetIntrTopLockedMask__` | `intrGetIntrTopLockedMask_GH100` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/hopper/intr_gh100.c:222` | `:844` |
| `__intrGetLocklessVectorsInRmSubtree__` | `intrGetLocklessVectorsInRmSubtree_GA100` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/ampere/intr_ga100.c:39` | `:601` |
| `__intrServiceNonStall__` / `GetNonStallEnable` / `Disable` / `Restore` | `intrServiceNonStall_TU102` / `intrGetNonStallEnable_TU102` / `intrDisableNonStall_TU102` / `intrRestoreNonStall_TU102` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_nonstall_tu102.c:41,159,398,412` | `:363,373,383,393` |
| `__intrEnableLeaf__` / `DisableLeaf` / `ClearLeafVector` / `IsVectorPending` | `intrEnableLeaf_TU102` / `intrDisableLeaf_TU102` / `intrClearLeafVector_TU102` / `intrIsVectorPending_TU102` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_tu102.c:321,351,648,729` | `:443,453,493,513` |
| `__intrEnableTopNonstall__` / `DisableTopNonstall` | `intrEnableTopNonstall_TU102` / `intrDisableTopNonstall_TU102` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_nonstall_tu102.c:92,126` | `:463,473` |
| `__intrGetStallInterruptMode__` / `SetStallSWIntr` / `ClearStallSWIntr` / `EnableStallSWIntr` / `DisableStallSWIntr` | `intrGetStallInterruptMode_TU102` / `intrSetStallSWIntr_TU102` / `intrClearStallSWIntr_TU102` / `intrEnableStallSWIntr_TU102` / `intrDisableStallSWIntr_TU102` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_swintr_tu102.c:40-136` | `:403,523,533,543,553` |
| `__intrTriggerPrivDoorbell__` | `intrTriggerPrivDoorbell_TU102` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_sriov_tu102.c:43-56` | `:569` |
| `__intrServiceStall__` / `List` / `Single` / `ProcessDPCQueue` | `intrServiceStall_IMPL` / `intrServiceStallList_IMPL` / `intrServiceStallSingle_IMPL` / `intrProcessDPCQueue_IMPL` | `EXT:/src/nvidia/src/kernel/gpu/intr/intr.c:113,1323,1625,1675` | `:936,946,956,966` |
| `__intrGetPendingStall__` | `intrGetPendingStall_GM107` | `EXT:/src/nvidia/src/kernel/gpu/intr/arch/maxwell/intr_gm107.c:41-78` | `:1006` |

#### `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_*` Register Map & Indexing Macros

Accessed via `GPU_VREG_RD32_EX`/`WR32_EX` for `TOP_EN_SET`/`TOP_EN_CLEAR` (`intrReadRegTopEnSet_CPU_GA102`, `intrWriteRegTopEnSet_CPU_GA102`, `intrWriteRegTopEnClear_CPU_GA102`) in `EXT:/src/nvidia/src/kernel/gpu/intr/arch/ampere/intr_cpu_ga102.c:36-98`; `intrReadRegLeafEnSet_CPU_TU102`, `intrReadRegLeaf_CPU_TU102`, `intrReadRegTop_CPU_TU102`, `intrWriteRegLeafEnSet_CPU_TU102`, `intrWriteRegLeafEnClear_CPU_TU102`, `intrWriteRegLeaf_CPU_TU102` (`TOP`/`LEAF`/`LEAF_EN_*`) in `EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_cpu_tu102.c:36-62,84-150`; `GPU_VREG_WR32` drives `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_LEAF_TRIGGER` (`0x1640`, `intrSetStallSWIntr_TU102`) in `EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_swintr_tu102.c:40-50`; and `NV_VIRTUAL_FUNCTION_PRIV_DOORBELL` (`0x2200`, `intrTriggerPrivDoorbell_TU102`) in `EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_sriov_tu102.c:43-56`; the Blackwell virtual-function register offsets are defined in `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:77-147,620-632`:

| Register / Macro | Offset / Formula | Access / Bitfields & Semantics | Source Citation |
|---|---|---|---|
| `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_TOP(i)` | `0x1600 + (i)*4` (`__SIZE_1 = 1`) | `31:0` `_VALUE`; 1 bit per pending subtree `0..31` | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:77-83` |
| `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_TOP_EN_SET(i)` | `0x1608 + (i)*4` (`__SIZE_1 = 1`) | Write-1-to-set top-level subtree enable | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:84-92` |
| `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_TOP_EN_CLEAR(i)` | `0x1610 + (i)*4` (`__SIZE_1 = 1`) | Write-1-to-clear top-level subtree disable | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:93-101` |
| `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_LEAF(i)` | `0x1000 + (i)*4` (`__SIZE_1 = 16`, 12 active) | W1C pending vector bits (`0..31` per leaf; `i = 0..11`) | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:102-105` |
| `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_LEAF_EN_SET(i)` | `0x1200 + (i)*4` (`__SIZE_1 = 16`) | Write-1-to-set per-vector leaf enable | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:106-109` |
| `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_LEAF_EN_CLEAR(i)` | `0x1400 + (i)*4` (`__SIZE_1 = 16`) | Write-1-to-clear per-vector leaf disable | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:110-113` |
| `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_LEAF_TRIGGER` | `0x00001640` | `-W-4R`, `11:0` `_VECTOR` — software-trigger any vector | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:129-130` |
| `NV_VIRTUAL_FUNCTION_PRIV_DOORBELL` | `0x2200` | `-W-4R`, `11:0` `_VECTOR`, `31:31` `_CPU_NOTIFICATION` | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:134-140` |
| `NV_VIRTUAL_FUNCTION_DOORBELL` | `0x30090` | `-W-4R`, `11:0` `_VECTOR`, `22:16` `_RUNLIST_ID` (`0x7F` invalid), `22:22` `_RUNLIST_DOORBELL`, `31:31` `_GSP_DOORBELL` | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:620-632` |
| `NV_CTRL_INTR_SUBTREE_TO_TOP_IDX(i)` | `((NvU32)(i)) / 32` | Maps subtree `i` to `CPU_INTR_TOP` word | `EXT:/src/nvidia/arch/nvalloc/common/inc/dev_ctrl_defines.h:46` |
| `NV_CTRL_INTR_SUBTREE_TO_LEAF_IDX_START(i)` / `END(i)` | `i * 2` / `(i * 2) + 1` | 2 consecutive 32-bit leaves = 64 vectors per subtree | `EXT:/src/nvidia/arch/nvalloc/common/inc/dev_ctrl_defines.h:53-54` |
| `NV_CTRL_INTR_GPU_VECTOR_TO_LEAF_REG(i)` / `BIT(i)` | `i / 32` / `i % 32` | Maps GPU interrupt vector ID to leaf register & bit | `EXT:/src/nvidia/arch/nvalloc/common/inc/dev_ctrl_defines.h:70-71` |

Fixed hardware vectors (`NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_*_VECTOR`) in `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_vm.h:114-128` include `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_PFB_VECTOR` (`141`), `THERMAL` (`146`), `HDACODEC` (`147`), `PTIMER` (`148`), `PMGR` (`149`), `PMU` (`152`), `LTC_ALL` (`153`), `PDISP` (`154`), `GSP_INTR_0` (`155`), `PBUS` (`156`), `XVE` (`157`), `PRIV_RING` (`158`), and `PTIMER_ALARM` (`159`), placing them inside Subtree 2 (`128..191`).

#### 6-Subtree / 12-Leaf Partitioning (`EXT:/src/nvidia/src/kernel/gpu/intr/arch/hopper/intr_gh100.c` + `EXT:/src/common/inc/swref/published/hopper/gh100/dev_vm_addendum.h`)

`intrGetNumLeaves_GH100` (`EXT:/src/nvidia/src/kernel/gpu/intr/arch/hopper/intr_gh100.c:92-96`) returns `NV_CTRL_INTR_SUBTREE_TO_LEAF_IDX_END(NV_CPU_INTR_STALL_SUBTREE_LAST) + 1 = 12` active leaf registers (`0x1000..0x102C`) out of `__SIZE_1 = 16`, structured by `intrInitSubtreeMap_GH100` (`:39-85`) and `EXT:/src/common/inc/swref/published/hopper/gh100/dev_vm_addendum.h:33-45`:

| Subtree (`TOP` bit) | Leaf Indices | Vector Range | Category (`EXT:/src/nvidia/src/kernel/gpu/intr/arch/hopper/intr_gh100.c:46-83`) | Locking / Routing |
|---|---|---|---|---|
| **Subtree 0** | `0..1` | `0..63` | `NV2080_INTR_CATEGORY_ESCHED_DRIVEN_ENGINE_NOTIFICATION` | **Non-stall**: lockless `intrServiceNonStall_TU102` (`EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_nonstall_tu102.c:329-495`) |
| **Subtree 1** | `2..3` | `64..127` | `NV2080_INTR_CATEGORY_UVM_OWNED` | **UVM owned**: replayable faults & access counters (`KO:/nvidia-uvm/uvm_gpu_isr.c:86-119,900-935`) |
| **Subtree 2** | `4..5` | `128..191` | `NV2080_INTR_CATEGORY_UVM_SHARED` | **UVM shared**: non-replayable faults / shared vectors (also `SwIntr` `0x81=129` + fixed vectors `141..159`) |
| **Subtree 3** | `6..7` | `192..255` | `NV2080_INTR_CATEGORY_ESCHED_DRIVEN_ENGINE` | **Stall**: engine error/ctxsw interrupts -> RM GPU lock + DPC queue |
| **Subtree 4** | `8..9` | `256..319` | `NV2080_INTR_CATEGORY_RUNLIST` | **Stall**: runlist host interrupts -> RM GPU lock + DPC queue |
| **Subtree 5** | `10..11` | `320..383` | `NV2080_INTR_CATEGORY_RUNLIST_NOTIFICATION` | Non-stall mask if `PDB_PROP_GPU_SWRL_GRANULAR_LOCKING`, else legacy stall mask |

#### `GB202` / `GB20B` Low-Latency Display Split & `SwIntr`

- **Low-Latency Display Split (`EXT:/src/nvidia/src/kernel/gpu/intr/arch/blackwell/intr_gb202.c:44-116`)**:
  - `intrCacheDispIntrVectors_GB202` (`:102-116`) caches `pIntr->displayIntrVector` (`MC_ENGINE_IDX_DISP`) and `pIntr->displayLowLatencyIntrVector` (`MC_ENGINE_IDX_DISP_LOW`) when `pKernelDisplay != NULL && !RMCFG_FEATURE_PLATFORM_GSP`.
  - `intrGetPendingLowLatencyHwDisplayIntr_GB202` (`:44-74`) checks only `displayLowLatencyIntrVector` via `intrIsVectorPending_HAL` in the top half, avoiding a full 12-leaf stall scan.
  - `intrSetDisplayInterruptEnable_GB202` (`:77-100`) directly toggles `CPU_INTR_LEAF_EN_SET` / `EN_CLEAR` for `displayLowLatencyIntrVector`.
- **Non-Stall & Stall Dispatch**:
  - `intrServiceNonStall_TU102` (`EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_nonstall_tu102.c:412-495`) iterates `intrGetIntrTopNonStallMask_HAL`, reads `TOP` and `LEAF & LEAF_EN_SET`, and in `_intrServiceNonStallLeaf_TU102` (`:329-395`) clears the leaf bit (`intrClearLeafVector_HAL`) and dispatches `intrServiceNotificationRecords`.
  - `intrServiceStall_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/intr/intr.c:113-183`) checks `NV_PMC_BOOT_0` for bus loss (`GPU_REG_VALUE_INVALID`), bumps `stuckIntrGeneration`, and either services inline (`PDB_PROP_INTR_DISABLE_PER_INTR_DPC_QUEUEING`) or queues DPC nodes via `intrQueueDpc_IMPL` (`:396-408`) -> `intrProcessDPCQueue_IMPL` (`:1340-1371`).
- **`SwIntr` (`EXT:/src/nvidia/src/kernel/gpu/intr/swintr.c:33-82`, `EXT:/src/nvidia/generated/g_swintr_nvoc.c:93-129`; HAL `intrSetStallSWIntr_TU102`..`intrGetStallInterruptMode_TU102` at `EXT:/src/nvidia/src/kernel/gpu/intr/arch/turing/intr_swintr_tu102.c:40-136`)**:
  - `swintrRegisterIntrService_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/intr/swintr.c:34-45`) registers `MC_ENGINE_IDX_CPU_DOORBELL`.
  - `swintrServiceInterrupt_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/intr/swintr.c:54-82`) services `MC_ENGINE_IDX_CPU_DOORBELL` (vGPU guest event notification).
  - Software interrupt vector `NV_CTRL_CPU_DOORBELL_VECTORID_VALUE_CONSTANT = 0x00000081` (`129`, `EXT:/src/common/inc/swref/published/hopper/gh100/dev_vm_addendum.h:51`) maps to Leaf `4` (`129 / 32 = 4`), bit `1` (`129 % 32 = 1`) in Subtree 2, triggered by writing `129` to `NV_VIRTUAL_FUNCTION_PRIV_CPU_INTR_LEAF_TRIGGER` (`0x1640`, `intrSetStallSWIntr_TU102`).

---

### 1.4 `gpuHandleSecFault_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c`, PCI Config `0x2B4`, & `XID 110`)

When a hardware security fault occurs on `GB20B`, RM invokes `gpuHandleSecFault_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:103-182`):

1. **PCI Config Read**: Executes `GPU_BUS_CFG_CYCLE_RD32(pGpu, NV_EP_PCFG_GPU_VSEC_DEBUG_SEC, &secDebug)` (`:115`) at PCIe VSEC config offset **`0x000002B4`** (`EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_xtl_ep_pcfg_gpu.h:27-34`).
2. **Bit Decode (`EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_boot.h` + `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_xtl_ep_pcfg_gpu.h`)**:
   - `_FAULT_ERROR` (`15:0`) is decoded directly against `NV_SYSCTRL_SEC_FAULT_BIT_POSITION_*` (`EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_boot.h:31-42`):
     - `2:2` `_SEC2_DCLS` | `3:3` `_SEC2_L5_WDT`
     - `4:4` `_GSP_DCLS` | `5:5` `_GSP_L5_WDT`
     - `6:6` `_PMU_DCLS` | `7:7` `_PMU_L5_WDT`
     - `8:8` `_GPMVDD_VMON` | `9:9` `_GPCVDD_VMON`
     - `10:10` `_SOC2GPU_SEC_FAULT_FUNCTION_LOCKDOWN_REQ`
     - `11:11` `_FUNCTION_LOCKDOWN` | `12:12` `_DEVICE_LOCKDOWN`
   - `NV_EP_PCFG_GPU_VSEC_DEBUG_SEC_IFF_POS` (`22:16`, `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_xtl_ep_pcfg_gpu.h:32`) captures non-zero IFF fuse position failures (`:155-162`).
   - Every non-zero fault logs `SEC_FAULT_ERROR` (**XID 110**, `EXT:/src/common/sdk/nvidia/inc/nverror.h:113`) via `nvErrorLog_va` (`:132,160`).
3. **Irreversible Lockdown & Cold-Reset-Only Recovery (`:165-182`)**:
   - Calls `osHandleGpuLost(pGpu)` (`:170`) **before** client notification so disconnected properties prevent subsequent register reads from hanging or reading dummy values: *"After SEC_FAULT occurs, the GPU will only return SCPM dummy values until properly reset. Only cold reset will clear SEC_FAULT, not hot reset. This GPU is as good as lost."*
   - Dispatches `gpuNotifySubDeviceEvent(pGpu, NV2080_NOTIFIERS_SEC_FAULT_ERROR, NULL, 0, 0, SEC_FAULT_ERROR)` (`:176-181`).

---

## 2. Fault Handling, Robust Channels (`KernelRc`), `NvDebugDump`, & Timeout Recovery (F10b)

### 2.1 `KernelRc`, XID Formatting Pipeline, 1 Hz Watchdog, & Notifier Scope

#### XID Generation & Kernel Tracepoint Pipeline

```
NV_ERROR_LOG(pGpu, num, fmt, ...) [EXT:/src/nvidia/inc/kernel/core/printf.h:245]
   │
   ▼
nvErrorLog_va -> krcReportXid_IMPL() [EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc.c:297-415]
   ├─ Gates output on GPU_GET_KERNEL_RC(pGpu)->bLogEvents (RmLogonRC regkey) [:312]
   ├─ Resolves pid, RmClient->name, MIG GPU-I / GPU-CI IDs
   └─ portDbgPrintf("NVRM: Xid (PCI:%04x:%02x:%02x...): %d, pid=%s, name=%s, %s%s\n") [:381-412]
   │
   ▼
osErrorLog / osErrorLogV() [EXT:/src/nvidia/arch/nvalloc/unix/src/os.c:1711-1731]
   │
   ▼
nv_log_error() [KO:/nvidia/nv.c:5086-5103]
   │
   ▼
nv_report_error() [KO:/nvidia/nv-report-err.c:59-80]
   ├─ buffer = kvasprintf(gfp, format, ap)
   ├─ trace_nvidia_dev_xid(dev, error_number, buffer)   <-- ftrace / perf tracepoint [:74]
   └─ nv_error_cb_handle(dev, error_number, buffer, len) [nvidia_register_error_cb :34-46]
```

#### Notification Scope, 1 Hz Watchdog, & Bus Error Checks

- **TSG vs Channel Notifier Scope (`EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc_notification.c:364-469`)**: `krcErrorSendEventNotifications_KERNEL` (`:439-469`) calls `krcErrorSendEventNotificationsCtxDma_FWCLIENT` (`EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc_notification.c:364-435`), notifying either the single faulting channel's `hErrorContext` `ContextDma` (`RC_NOTIFIER_SCOPE_CHANNEL`) or all channels in a TSG (`RC_NOTIFIER_SCOPE_TSG` when subcontexts are supported), and emits `gpuNotifySubDeviceEvent(..., NV2080_NOTIFIERS_RC_ERROR, ..., exceptType, partitionAttributionId)`.
- **1 Hz RC Watchdog (`EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc_watchdog_callback.c:135-310`, `EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc_watchdog.c:116-354`)**: `krcWatchdogTimerProc` (`:135-154`) runs at 1 Hz when `gpuIsGpuFullPower(pGpu) && !PDB_PROP_GPU_IS_LOST`, invoking `krcWatchdog_HAL` (`krcWatchdog_IMPL` at `:162-310`), `krcWatchdogCallbackVblankRecovery`, and `krcWatchdogCallbackPerf_HAL`. `krcWatchdog_IMPL` checks `bRobustChannelsEnabled` and compares the watchdog notifier against `resetLimitTime` (restart) and `notifyLimitTime` (`krcWatchdogRecovery_HAL`). Client enable/disable refcounting is managed by `krcWatchdogChangeState_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc_watchdog.c:116-354`).
- **Bus Error Scrubbing (`EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc.c:450-573`)**: `krcCheckBusError_KERNEL` clears PCIe config errors (`kbifClearConfigErrors`) and inspects `clPcieReadDevCtrlStatus`.

#### Key XID Reference Table (`EXT:/src/common/sdk/nvidia/inc/nverror.h:37-160`)

| XID | Symbol (`EXT:/src/common/sdk/nvidia/inc/nverror.h`) | Subsystem / Meaning | Omega Driver Implication |
|---:|---|---|---|
| `13` | `ROBUST_CHANNEL_GR_EXCEPTION` | Graphics/Compute shader/trap/class exception | Inspect SM warp error / trap CSR & `GR` error state |
| `31` | `ROBUST_CHANNEL_FIFO_ERROR_MMU_ERR_FLT` | GPU MMU page fault (non-replayable / fatal) | Check VA/PDE/PTE, IOMMU mapping, & 40/41-bit DMA mask |
| `32` | `ROBUST_CHANNEL_PBDMA_ERROR` | Host PBDMA pushbuffer/method fetch/sync error | Check GPFIFO entries, PB alignment, & USERD `GPGet`/`GPPut` |
| `43` | `ROBUST_CHANNEL_RESETCHANNEL_VERIF_ERROR` | Channel stopped/reset due to user or RC fault | Downstream teardown / robust recovery marker |
| `44` | `ROBUST_CHANNEL_GR_FAULT_DURING_CTXSW` | FECS/GPCCS context-switch failure | Inspect golden context / ctxsw ucode & channel instance block |
| `45` | `ROBUST_CHANNEL_PREEMPTIVE_REMOVAL` | Preemptive channel removal during teardown/RC | Check concurrent `STOP_CHANNEL` / engine drain |
| `48` | `ROBUST_CHANNEL_GPU_ECC_DBE` | Uncorrectable ECC double-bit error | Check DRAM/SRAM/L2 ECC counters; GPU reset / page retirement |
| `60` | `ROBUST_CHANNEL_SEC2_ERROR` | SEC2 Falcon/RISC-V error | Check SEC2 COT boot, ACR/WPR2, & SPDM session |
| `69` | `ROBUST_CHANNEL_GR_CLASS_ERROR` | Invalid object/class or method error in `GR` | Verify `BLACKWELL_COMPUTE_B` (`0xCEC0`) / `BLACKWELL_B` (`0xCE97`) class & methods |
| `79` | `ROBUST_CHANNEL_GPU_HAS_FALLEN_OFF_THE_BUS` | `NV_PMC_BOOT_0 == 0xFFFFFFFF` / PCIe link loss | Do not poll BAR0; check AER, power/HFRP, cold reset |
| `94` | `ROBUST_CHANNEL_CONTAINED_ERROR` | Contained HW fault (incl. `kgspServiceFatalHwError_GB100`) | Triggered with `gpuMarkDeviceForReset` + channel RC |
| `95` | `ROBUST_CHANNEL_UNCONTAINED_ERROR` | Uncontained HW fault | Requires full GPU reset |
| `110` | `SEC_FAULT_ERROR` | `gpuHandleSecFault_GB20B` (`0x2B4` VSEC debug sec) | SCPM dummy reads; **cold reset required** (FLR insufficient) |
| `119` | `GSP_RPC_TIMEOUT` | `kgspLogRpcTimeout` (`rpcRecvPoll` hit timeout) | Check GSP-RM Hang/CrashCat, `pWatchdogReport`, RPC ring state |
| `120` | `GSP_ERROR` | `kgspHealthCheck_TU102` CrashCat fatal GSP-RM error | Decode RISC-V `ra`/`xcause`/`xtval` + NOCAT protobuf |
| `140` | `UNRECOVERABLE_ECC_ERROR_ESCAPE` | Unrecoverable ECC error escape | Reset required; inspect ECC containment state |
| `143` | `GPU_INIT_ERROR` | GPU initialization failure | Check WPR2, GSP boot, or early BAR0/DMA probe |
| `154` | `GPU_RECOVERY_ACTION_CHANGED` | Escalation in required GPU recovery action | Check `/proc` or event for drain/reset/node-reboot level |
| `158` | `GPU_FATAL_TIMEOUT` | Fatal timeout condition | Check stuck engine / GSP deadlock |

---

### 2.2 `NvDebugDump` & RCDB (`journal.c`)

- **Engine Signup & Protobuf Dump (`EXT:/src/nvidia/src/kernel/diagnostics/nv_debug_dump.c`)**:
  - `nvdEngineSignUp_IMPL` (`:63-118`) inserts `NVD_ENGINE_CALLBACK` nodes in priority order (`NVD_ENGINE_FLAGS_PRIORITY`); `nvdConstructEngine_IMPL` (`:630-636`) registers `NVDUMP_COMPONENT_ENG_NVD` with `NVD_ENGINE_FLAGS_SOURCE_GSP`.
  - `nvdDumpAllEngines_IMPL` (`:255-286`) opens a `NVDEBUG_NVDUMP_GPU_INFO` protobuf message (`EXT:/src/nvidia/generated/g_nvdebug_pb.h`) and calls `nvdEngineDumpCallbackHelper` across all registered components (`NVDUMP_COMPONENT_ENG_GPU`, `gspNvdEngines` for `FIFO`/`GRAPHICS`/`FB`/`DISP`/etc. in `EXT:/src/nvidia/src/kernel/gpu/gpu_protobuf.c:135-186`), updating `pNvDumpState->bGpuAccessible = NV_FALSE` if `PDB_PROP_GPU_INACCESSIBLE` trips (`:277-280`).
  - `nvdAllocDebugBuffer_IMPL` (`:651-723`) allocates write-combined `ADDR_SYSMEM` capped at `NVDUMP_DEBUG_BUFFER_MAX_SIZE`.
- **Subdevice Control & NOCAT (`EXT:/src/nvidia/src/kernel/gpu/subdevice/subdevice_ctrl_nvd.c:50-111,162,230,293`, `EXT:/src/nvidia/generated/g_subdevice_nvoc.h:4056-4103`, `EXT:/src/nvidia/src/kernel/diagnostics/journal.c:204-285,3222-4516`)**:
  - `subdeviceCtrlCmdNvdGetDumpSize_IMPL` (`:50-74`, `NVDUMP_BUFFER_COUNT` up to `NVDUMP_MAX_DUMP_SIZE`) and `subdeviceCtrlCmdNvdGetDump_IMPL` (`:86-111`, `NVDUMP_BUFFER_PROVIDED`) pull protobuf dumps to userspace.
  - NOCAT journal controls (`subdeviceCtrlCmdNvdGetNocatJournalRpt_IMPL` `:162`, `SetNocatJournalData` `:230`, `InsertNocatJournalRecord` `:293`); RCDB (`rcdbConstruct_IMPL` and `rcdbNocatInsertNocatError` in `EXT:/src/nvidia/src/kernel/diagnostics/journal.c:204-285,3943-4455`) persist crash/assert/driver-version telemetry.

---

### 2.3 `NVA06F_CTRL_CMD_STOP_CHANNEL` Timeout Path (`NV_ERR_TIMEOUT` `0x65`)

A frequent failure mode during channel teardown or UVM context eviction is `NV_ERR_TIMEOUT` (`0x00000065`, `EXT:/src/common/sdk/nvidia/inc/nvstatuscodes.h:130`) tripping **`NV_ASSERT_OK`** inside `nvGpuOpsStopChannel` at `EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:10961`.

#### Exact Timeout Resolution (`GPU_TIMEOUT_DEFAULT`)

- `EXT:/src/nvidia/inc/kernel/gpu/gpu_timeout.h:40,137`: `#define GPU_TIMEOUT_DEFAULT 0` and `#define gpuSetTimeout(g,a,t,c) timeoutSet(&(g)->timeoutData, t, a, c)`.
- `EXT:/src/nvidia/src/kernel/gpu/gpu_timeout.c:45-94`: `timeoutInitializeGpuDefault` calls `osGetTimeoutParams(pGpu, &timeoutDefault, &(pTD->scale), &(pTD->defaultFlags))`, forcing `GPU_TIMEOUT_FLAGS_OSTIMER` when `IS_GSP_CLIENT(pGpu)` (`:64-78`), overridable via `NV_REG_STR_RM_DEFAULT_TIMEOUT_MS` (`:124`).
- `EXT:/src/nvidia/arch/nvalloc/unix/src/os.c:1963-2003`: `osGetTimeoutParams` sets **`4 s`** (`4 * 1000000 us`) in `NV_GPU_MODE_GRAPHICS_MODE` (`:1998`) and **`30 s`** (`30 * 1000000 us`) in `NV_GPU_MODE_COMPUTE_MODE` (`:2002`).

#### Two Root Causes of `STOP_CHANNEL` `NV_ERR_TIMEOUT` (`0x65`)

```
nvGpuOpsStopChannel(retainedChannel, bImmediate) [EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:10920-10992]
   │  NV_ASSERT_OK(pRmApi->Control(..., NVA06F_CTRL_CMD_STOP_CHANNEL, ...))  <-- LINE 10961
   ▼
kchannelCtrlCmdStopChannel_IMPL() [EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:1960-1995]
   ├──► Cause A (GSP RPC Stall): On IS_GSP_CLIENT(pGpu) [:1971-1982], issues synchronous
   │    NV_RM_RPC_CONTROL(NVA06F_CTRL_CMD_STOP_CHANNEL). If GSP-RM is wedged/crashed,
   │    rpcRecvPoll() returns NV_ERR_TIMEOUT (0x65) + XID 119.
   │
   └──► Cause B (Runlist Preemption Drain Failure): On GSP-RM / internal path
        (NVA06F_CTRL_CMD_INTERNAL_STOP_CHANNEL 0xa06f0301; kfifoStartChannelHalt_GB202 / kfifoCompleteChannelHalt_GB202 in EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:283-361):
        1. kfifoStartChannelHalt_GB202 [:283-318]:
           - Writes chramPriBase + NV_CHRAM_CHANNEL(ChID) with _WRITE_CONTROL_ONES_CLEAR_BITS | _ENABLE_IN_USE
           - Writes runlistPriBase + NV_RUNLIST_PREEMPT with _TYPE_RUNLIST
        2. kfifoCompleteChannelHalt_GB202 [:331-361]:
           - Polls NV_RUNLIST_PREEMPT until _RUNLIST_PREEMPT_PENDING == _FALSE
           - If a faulted/wedged SM or CE engine fails to preempt before gpuCheckTimeout() expires,
             channel halt times out (0x65), tripping NV_ASSERT_OK at EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:10961; before NV2080_CTRL_CMD_GPU_EVICT_CTX [:10971-10988].
```

---

### 2.4 GSP-RM Crash, Watchdog, RPC Timeout, & Two-Pass Channel Recovery

1. **GSP Host IRQ Demux (`EXT:/src/nvidia/src/kernel/gpu/gsp/kernel_gsp.c:5526-5537` -> `EXT:/src/nvidia/src/kernel/gpu/gsp/arch/turing/kernel_gsp_tu102.c:1145-1210`)**:
   - `kgspServiceInterrupt_IMPL` -> `kgspService_TU102` reads `kflcnGetPendingHostInterrupts`:
     - `_HALT` (`:1170-1187`): clears `NV_PFALCON_FALCON_IRQSCLR_HALT` first, calls `kgspDumpGspLogs(pKernelGsp, NV_FALSE)`, then calls `kgspHealthCheck_HAL` (CrashCat handshake).
     - `_SWGEN0` (`:1188-1204`): clears `_SWGEN0` before calling `kgspRpcRecvEvents`, then aborts if `pKernelGsp->bInLockdown` (`:1203`).
     - Fatal HW error (`:1206`): calls `kgspServiceFatalHwError_HAL`.
2. **Blackwell Fatal HW Error (`EXT:/src/nvidia/src/kernel/gpu/gsp/arch/blackwell/kernel_gsp_gb100.c:209-274`)**:
   - `kgspServiceFatalHwError_GB100` checks `NV_PGSP_FALCON_IRQSTAT_FATAL_ERROR_TRUE`, sets `pKernelGsp->bFatalError = NV_TRUE` (`:226` — strictly before logging XIDs so XID logging skips GSP RPC), reads `kflcnGetFatalHwErrorStatus_HAL`, updates poison containment (`NV_ERROR_CONT_ERR_ID_E24_GSP_POISON`) or logs **XID 94** (`ROBUST_CHANNEL_CONTAINED_ERROR`), then calls `gpuMarkDeviceForReset(pGpu)` (`:272`) and `kgspRcAndNotifyAllChannels(pGpu, pKernelGsp, ROBUST_CHANNEL_CONTAINED_ERROR, NV_TRUE)` (`:273`).
3. **CrashCat & Watchdog (`EXT:/src/nvidia/src/kernel/gpu/gsp/arch/turing/kernel_gsp_tu102.c:1023-1136`)**:
   - `kgspHealthCheck_TU102` drains `crashcatEngineGetNextCrashReport`: watchdog reports are stashed in `pKernelGsp->pWatchdogReport`; impactful crashes set `bHealthy = NV_FALSE`, log via `crashcatReportLog`, pack RISC-V `ra`/`xcause`/`xtval` + ELF Build ID into NOCAT protobuf tagged **XID 120** (`GSP_ERROR`, `:1088`), emit RPC history (`kgspLogRpcDebugInfo`, `:1115`), set `pKernelGsp->bFatalError = NV_TRUE`, execute `kgspRcAndNotifyAllChannels(..., GSP_ERROR, NV_TRUE)` + `gpuMarkDeviceForReset` (`:1120-1121`), and notify `NV2080_NOTIFIERS_UCODE_RESET` if TDR is supported (`:1129-1133`).
4. **RPC Queue & Timeout (`EXT:/src/nvidia/src/kernel/gpu/gsp/kernel_gsp.c:2170-2243`, `EXT:/src/nvidia/src/kernel/gpu/gsp/message_queue_cpu.c:344-594`, `EXT:/src/nvidia/src/kernel/vgpu/rpc.c:1884,1972-2188`)**:
   - `GspMsgQueueSendCommand` waits up to `1,000,000 us` (1 s) for TX ring space (`gpuSetTimeout` `1000000` at `EXT:/src/nvidia/src/kernel/gpu/gsp/message_queue_cpu.c:530`), returning `NV_ERR_BUSY_RETRY` (converted to `NV_ERR_GENERIC` in `_issueRpcAndWait` at `EXT:/src/nvidia/src/kernel/vgpu/rpc.c:1884` to prevent `nvidia-bug-report.sh` hangs).
   - On `rpcRecvPoll` timeout (`NV_ERR_TIMEOUT`), `kgspLogRpcTimeout` (`EXT:/src/nvidia/src/kernel/gpu/gsp/kernel_gsp.c:2170-2243`) emits **XID 119** (`GSP_RPC_TIMEOUT`, `:2197`), notifies `NV2080_NOTIFIERS_GPU_UNAVAILABLE` (`:2207`), dumps `pWatchdogReport` + NOCAT XID 119 + RPC history + GSP trace crash buffer + `kgspDumpMailbox_HAL` + `kflcnCoreDumpNondestructive` (`:2211-2234`).
5. **Two-Pass Channel Recovery (`EXT:/src/nvidia/src/kernel/gpu/gsp/kernel_gsp.c:725-795`)**:
   - `kgspRcAndNotifyAllChannels_IMPL`:
     - **Pass 1 (`:749-759`)**: Calls `kfifoStartChannelHalt` across all channels (skipping kernel channels when `bSkipKernelChannels == NV_TRUE`, except bus loss).
     - **Pass 2 (`:767-794`)**: Sets `gpuSetTimeout(pGpu, GPU_TIMEOUT_DEFAULT, &timeout, 0)` (`4 s` graphics / `30 s` compute), calls `kfifoCompleteChannelHalt`, updates channel RC error notifiers (`krcErrorSetNotifier`), and fires `krcErrorSendEventNotifications_HAL`.

#### Independent Omega Driver Troubleshooting Playbook (SM121 / `GB20B` over `vfio-pci`)

| Symptom in Omega Driver | Hardware / Protocol Root Cause | Verified Check & Recovery Action |
|---|---|---|
| Doorbell write (`BAR0+0x90` usermode token `0x16c0ffee`, `compute_class=0xcec0` at `OMG:/native/gpu/aien_m16.om:6-8`; GPU ring doorbell offset `RING_OFF_DOORBELL` = `384` and timeout status `RING_ERR_TIMEOUT` = `5` at `OMG:/native/gpu/ring.om:47,78`; distinct from `NV_VIRTUAL_FUNCTION_DOORBELL` `0x30090`) hangs until timeout | Wrong bit-30/runlist token, unmapped GPFIFO/USERD, or stuck engine failing preemption (`NV_RUNLIST_PREEMPT_PENDING`) | Check `NV_CHRAM_CHANNEL(ChID)` enable bit and `NV_RUNLIST_PREEMPT` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:283-361`); never spin infinitely — bound waits to `GPU_TIMEOUT_DEFAULT` (`4 s` / `30 s`). |
| GSP RPC ring full or response lost (`XID 119` / `NV_ERR_TIMEOUT`) | GSP-RM entered CrashCat (`_HALT`) or fatal HW error (`_FATAL_ERROR`), or `SWGEN0` cleared out-of-order | Clear Falcon `_HALT` / `_SWGEN0` in `IRQSCLR` **before** servicing (`EXT:/src/nvidia/src/kernel/gpu/gsp/arch/turing/kernel_gsp_tu102.c:1178,1194`); dump GSP mailboxes and RISC-V CrashCat queue before resetting. |
| MMU fault (`XID 31`) or `NV_ERR_NO_MEMORY` (`0x51`) during early init | Early instance block exceeded 40-bit DMA window before Stage-2 41-bit widening (`03-MEMORY-GMMU-UVM.md`), or `arm-smmu-v3` IOVA unmapped | Enforce 40-bit (`<= 0xFFFFFFFFFF`) for instance/channel metadata until GSP init completes; drain non-replayable fault buffer before tearing down VA space. |
| All BAR0 reads return `0xFFFFFFFF` or fixed SCPM dummy patterns (`XID 79` / `XID 110`) | Bus loss (`XID 79`) or hardware security lockdown (`NV_EP_PCFG_GPU_VSEC_DEBUG_SEC` at PCI config `0x2B4`, `XID 110`) | Read PCI config `0x2B4` (`NV_EP_PCFG_GPU_VSEC_DEBUG_SEC` in `EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:115`); if any `_SEC2_*`/`_GSP_*`/`_VMON`/`_LOCKDOWN` or `_IFF_POS` bit is non-zero, abort all BAR0 accesses immediately — **FLR will not clear `SEC_FAULT`; only cold power-cycle recovers**. |

---

## 3. `nvidia-modeset.ko` & `nvidia-drm.ko` Complete Module Mapping (F11)

### 3.1 `nvidia-modeset.ko` (NVKMS Linux Shim, RM Ops, KAPI, & Blackwell Display HAL)

#### Build & Character Device (`195:254`)

- **Build (`KO:/nvidia-modeset/nvidia-modeset.Kbuild:9-68,88-103`)**: Compiles `KO:/nvidia-modeset/nvidia-modeset-linux.c` and `KO:/nvidia-modeset/nv-kthread-q.c`, symlinks `KO:/nvidia-modeset/nv-modeset-kernel.o_binary` (`3,191,312` B on `spark`) to `nv-modeset-kernel.o`, links via `$(LD) -r` into `nv-modeset-interface.o`, and builds `nvidia-modeset.ko` with `-DNV_BUILD_MODULE_INSTANCES=0` (`:56`) and `-DNVKMS_CONFIG_FILE_SUPPORTED=1` (`:67`).
- **Chrdev & Locks (`KO:/common/inc/nv-chardev-numbers.h:29-40`, `KO:/nvidia-modeset/nvidia-modeset-linux.c:474-492,2024-2215`)**:
  - Registers `/dev/nvidia-modeset` at major `NV_MAJOR_DEVICE_NUMBER = 195`, minor `NV_MINOR_DEVICE_NUMBER_MODESET_DEVICE = 254` (`nvkms_register_chrdev`, `:2038-2055`).
  - `nvkms_lock` (`struct semaphore`, `:474`) serializes all NVKMS core calls (`open`, `close`, `ioctl`, timers, module load/unload); `nvkms_pm_lock` (`struct rw_semaphore`, `:483`) is read-locked by normal clients and write-locked by `nvkms_suspend` (`KO:/nvidia-modeset/nvidia-modeset-linux.c:797-808`) / `nvkms_resume` (`KO:/nvidia-modeset/nvidia-modeset-linux.c:810-821`).
  - `nvkms_fops` (`:2024-2034`) provides `.unlocked_ioctl`, `.compat_ioctl`, `.poll`, `.open`, `.release`, and `.mmap` (which always returns `-EPERM`).
  - **Workqueues & Timers (`KO:/nvidia-modeset/nv-kthread-q.c:70-117,215-329`, `KO:/nvidia-modeset/nvidia-modeset-linux.c:491-492,954-1151,1480-1492`)**: Runs `nvkms_kthread_q` (timers, KAPI event callbacks via `nvKmsKapiHandleEventQueueChange`) and `nvkms_deferred_close_kthread_q` (prevents PM deadlock if `nvkms_close` fails `nvkms_read_trylock_pm_lock`). `nv_kthread_q_flush` runs two `_raw_q_flush()` passes to drain self-rescheduling callbacks.
- **Outer Linux IOCTL (`KO:/nvidia-modeset/nvkms-ioctl.h:38-48`, `KO:/nvidia-modeset/nvidia-modeset-linux.c:1494-1521,1945-1986`)**:
  - Single entry ioctl `NVKMS_IOCTL_IOWR = _IOWR('m', 0, struct NvKmsIoctlParams)` carrying `{ NvU32 cmd; NvU32 size; NvU64 address; }`.
  - `nvkms_ioctl()` (`:1945-1986`) validates `_IOC_NR == 0` and `_IOC_SIZE == sizeof(struct NvKmsIoctlParams)`, copies params via `copy_from_user`, acquires `nvkms_pm_lock` (read) via `nv_down_read_interruptible(&nvkms_pm_lock)` (`:1972`), and calls `nvkms_ioctl_common()` (`:1494-1521`), which acquires `nvkms_lock` (`:1504`/`1509`) and calls core `nvKmsIoctl()` (`:1513`).

#### `nvidia_get_rm_ops` (`nvidia.ko`) & `nvKmsKapiGetFunctionsTable` (`nvidia-drm.ko`)

- **RM Ops (`KO:/common/inc/nv-modeset-interface.h:55-126`, `KO:/nvidia/nv-modeset-interface.c:31-175`)**: `nvidia.ko` exports `nvidia_get_rm_ops(nvidia_modeset_rm_ops_t *rm_ops)` (`:144-175`), validating `version_string == "580.173.02"` (`NV_VERSION_STRING`) and filling `allow_write_combining`, `alloc_stack`/`free_stack`, `enumerate_gpus`, `open_gpu` (`nvidia_dev_get`), `close_gpu` (`nvidia_dev_put`), `op` (`rm_kernel_rmapi_op` in `nv-kernel.o`), and `set_callbacks` (`suspend`, `resume`, `remove`, `probe`).
- **KAPI Exports (`KO:/nvidia-modeset/nvidia-modeset-linux.c:1853-1902`, `EXT:/src/nvidia-modeset/kapi/interface/nvkms-kapi.h:623-1639`; `nvKmsKapiGetFunctionsTableInternal` and `*Internal` soft-float helpers in `EXT:/src/nvidia-modeset/kapi/src/nvkms-kapi.c:4065-4195`)**: `nvidia-modeset.ko` exports `nvKmsKapiGetFunctionsTable` plus 7 soft-float helpers (`F16ToF32`, `F32ToF16`, `F32Mul`, `F32Div`, `F32Add`, `F32ToUI32RMinMag`, `UI32ToF32`). `nvKmsKapiGetFunctionsTableInternal` (`EXT:/src/nvidia-modeset/kapi/src/nvkms-kapi.c:4065-4151`) validates `versionString` (`:4074-4077`), sets `systemInfo.bAllowWriteCombining` (`:4079-4080`), and populates **47 function pointers** in `struct NvKmsKapiFunctionsTable` (`:4082-4148`): `enumerateGpus`, `allocateDevice`, `freeDevice`, `grabOwnership`, `releaseOwnership`, `grantPermissions`, `revokePermissions`, `grantSubOwnership`, `revokeSubOwnership`, `declareEventInterest`, `getDeviceResourcesInfo`, `getDisplays`, `getConnectorInfo`, `getStaticDisplayInfo`, `getDynamicDisplayInfo`, `allocateMemory`, `importMemory`, `dupMemory`, `exportMemory`, `freeMemory`, `getSystemMemoryHandleFromSgt`, `getSystemMemoryHandleFromDmaBuf`, `mapMemory`, `unmapMemory`, `isVidmem`, `createSurface`, `destroySurface`, `getDisplayMode`, `validateDisplayMode`, `applyModeSetConfig`, `allocateChannelEvent`, `freeChannelEvent`, `getCRC32`, `getMemoryPages`, `freeMemoryPages`, `importSemaphoreSurface`, `freeSemaphoreSurface`, `registerSemaphoreSurfaceCallback`, `unregisterSemaphoreSurfaceCallback`, `setSemaphoreSurfaceValue`, `setCallbacks`, `framebufferConsoleDisabled`, `tryInitDisplaySemaphore`, `signalDisplaySemaphore`, `cancelDisplaySemaphore`, `signalVrrSemaphore`, and `checkLutNotifier`.

#### NVKMS Core (`EXT:/src/nvidia-modeset/src/`) & `GB20B` / `GB20X` Display HAL

- **Core Files**: Display engine files in `EXT:/src/nvidia-modeset/src/` comprise `nvkms-evo.c`, `nvkms-evo1.c`, `nvkms-evo2.c`, `nvkms-evo3.c`, and `nvkms-evo4.c` (plus `nvkms.c`, `nvkms-hal.c`, `nvkms-rm.c`, `nvkms-rmapi-dgpu.c`, `nvkms-cursor3.c`, `src/dp/*.{cpp,hpp}`, `src/shaders/g_*_shader_info.h`).
- **64 Active Ioctls (`EXT:/src/nvidia-modeset/interface/nvkms-api.h:210-276`, `EXT:/src/nvidia-modeset/src/nvkms.c:5026-5223`)**: `enum NvKmsIoctlCommand` defines **66** slots (`0..65`, `ALLOC_DEVICE`..`FRAMEBUFFER_CONSOLE_DISABLED`), where `dispatch[]` (`:5047-5140`) uses C99 designated initializers (`[_cmd] = ...` at `:5050`); the 2 omitted legacy 3D Vision entries (`EXT:/src/nvidia-modeset/interface/nvkms-api.h:246-247`) sit between `NVKMS_IOCTL_CLEAR_UNICAST_EVENT` (`EXT:/src/nvidia-modeset/src/nvkms.c:5108`) and `NVKMS_IOCTL_SET_LAYER_POSITION` (`:5109`), leaving those 2 slots zero-initialized (`NULL` `.proc`) and yielding **64 active ioctls**.
- **RM Marshaling & Non-Stall Interrupts (`EXT:/src/nvidia-modeset/src/nvkms-rmapi-dgpu.c:30-284`; `NonStallInterruptCallback` in `EXT:/src/nvidia-modeset/src/nvkms-rm.c:4375-4438`; `nvKmsServiceNonStallInterrupt` in `EXT:/src/nvidia-modeset/src/nvkms.c:6892-6970`)**: `nvkms-rmapi-dgpu.c` sends all RM calls through `nvkms_call_rm(&ops)` -> `rm_kernel_rmapi_op`. Display non-stall events arrive via `NonStallInterruptCallback` (`EXT:/src/nvidia-modeset/src/nvkms-rm.c:4375-4396`, registered at `:4424-4438`) -> `nvKmsServiceNonStallInterrupt()` (`EXT:/src/nvidia-modeset/src/nvkms.c:6945-6970`) -> `ServiceOneDeferredRequestFifo()` (`:6892-6940`) + `nvHsProcessPendingViewportFlips` (`:6969`).
- **Blackwell & `GB20B` Display Class Binding**:
  - `EXT:/src/nvidia-modeset/src/nvkms-hal.c:190-231` (`nvAssignEvoCaps`): probes `dispTable[]` top-down via `nvRmEvoClassListCheck`: `NVCC70` (`&nvEvoCA`), `NVCB70` (`&nvEvoCA`), `NVCA70` (`/* Blackwell GB20X */`, `&nvEvoCA`), and `NVC970` (`/* Blackwell */`, `&nvEvoC9`), with `NVD_CORE_CHANNEL_DMA_ARMED_OFFSET = 0x8000` / `SIZE = 0x8000`.
  - `EXT:/src/nvidia/generated/g_gpu_class_list.c:3699-3712` (`gpuGetEngClassDescriptorList_GB20B`): **`GB20B` explicitly advertises `NVCA70` (`NVCA70_DISPLAY`, `NVCA71_DISP_SF_USER`, `NVCA73_DISP_CAPABILITIES`, `NVCA7A_CURSOR_IMM_CHANNEL_PIO`, `NVCA7B_WINDOW_IMM_CHANNEL_DMA`, `NVCA7D_CORE_CHANNEL_DMA`, `NVCA7E_WINDOW_CHANNEL_DMA`) and `NVCB70` (`NVCB70_DISPLAY`..`NVCB7E`)** — not `NVC970` or `NVCC70`.
  - `EXT:/src/nvidia-modeset/src/nvkms-evo4.c:3052-3248` defines `nvEvoC9` (`:3052-3149`) and `nvEvoCA` (`:3151-3248`, adding `SendHdmiInfoFrameCA`, `DisableHdmiInfoFrameCA`, `SendDpInfoFrameSdpCA`, `EvoSetDpVscSdpCA`, `EvoInitHwHeadMultiTileConfigCA`, `EvoSetMultiTileConfigCA`).
  - **RM KernelDisplay (`dispChnClass_Curs`..`dispChnClass_Win` in `EXT:/src/nvidia/src/kernel/gpu/disp/kern_disp.c:754-805`; `kdispGetPBTargetAperture_v05_01` / `kdispIntrRetrigger_v05_01` / `kdispComputeDpModeSettings_v05_01` in `EXT:/src/nvidia/generated/g_kern_disp_nvoc.c:572,629,652`; `kheadReadVblankIntrEnable_KERNEL_v05_02` / `kheadWriteVblankIntrEnable_KERNEL_v05_02` / `kheadGetLoadVCounter_v05_01` / `kheadGetCrashLockCounterV_v05_01` in `EXT:/src/nvidia/generated/g_kernel_head_nvoc.c:160,197,267,273`)**: routes Blackwell/`GB20B` display to `v05_01` / `v05_02` HALs.
  - **HeadSurface 3D Shader Metadata (Clean-Room)**: `NUM_PROGRAMS` (`34`) and `BlackwellProgramHeapSize = 253184` B (`ConstBufSize = 0`, `MaxLocalBytes = 0`, `MaxStackBytes = 0`) in `EXT:/src/nvidia-modeset/src/shaders/g_blackwell_shader_info.h:8-9,322-328`, and `NUM_PROGRAMS` (`34`) and `GB20xProgramHeapSize = 252288` B in `EXT:/src/nvidia-modeset/src/shaders/g_gb20x_shader_info.h:8-9,322-328`.

---

### 3.2 `nvidia-drm.ko` (GEM, Fencing, Atomic KMS, & Spark `modeset=0` Gate)

- **Sources & Params (`KO:/nvidia-drm/nvidia-drm.Kbuild:6,9`, `KO:/nvidia-drm/nvidia-drm-sources.mk:10-27`, `KO:/nvidia-drm/nvidia-drm-linux.c:32-42`)**: Compiles **19 `.c` files** (`18` listed in `KO:/nvidia-drm/nvidia-drm-sources.mk:10-27` plus `nvidia-drm-linux.c` in `KO:/nvidia-drm/nvidia-drm.Kbuild:9`; depends on `drm_ttm_helper,nvidia-modeset`) with two `0400` module parameters: `modeset` (default `false`) and `fbdev` (default `true`).
- **24 DRM Driver IOCTLs (`KO:/nvidia-drm/nvidia-drm-ioctl.h:32-55`, `KO:/nvidia-drm/nvidia-drm-drv.c:1753-1840`)**: Command slots `0x00`..`0x18` (`0x07` unused), including `NVIDIA_GEM_{IMPORT,EXPORT,ALLOC}_NVKMS_MEMORY`, `NVIDIA_GEM_IMPORT_USERSPACE_MEMORY`, `NVIDIA_GEM_EXPORT_DMABUF_MEMORY`, `NVIDIA_GEM_MAP_OFFSET`, `NVIDIA_GEM_IDENTIFY_OBJECT`, `NVIDIA_GET_DEV_INFO`, `NVIDIA_GET_DRM_FILE_UNIQUE_ID`, `NVIDIA_{FENCE,DMABUF}_SUPPORTED`, `NVIDIA_PRIME_FENCE_CONTEXT_CREATE`, `NVIDIA_GEM_PRIME_FENCE_ATTACH`, `NVIDIA_SEMSURF_FENCE_{CTX_CREATE,CREATE,WAIT,ATTACH}`, `NVIDIA_GET_CLIENT_CAPABILITY`, `NVIDIA_GET_CRTC_CRC32{,_V2}`, `NVIDIA_GET_{DPY_ID_FOR_CONNECTOR_ID,CONNECTOR_ID_FOR_DPY_ID}`, and `NVIDIA_{GRANT,REVOKE}_PERMISSIONS`.
- **GEM Classes (`KO:/nvidia-drm/nvidia-drm-gem.h:63-74`)**:
  1. `nv_gem_nvkms_memory_ops` (`KO:/nvidia-drm/nvidia-drm-gem-nvkms-memory.c:176,267-276,302`): `mmap` (`ioremap_wc` `:176` vs `getMemoryPages` `:302`); `nv_drm_dumb_create` (`:325`) and `nv_drm_gem_{alloc,import,export}_nvkms_memory_ioctl` (`KO:/nvidia-drm/nvidia-drm-gem-nvkms-memory.c:325,397,448,497`); `KO:/nvidia-drm/nvidia-drm-fb.c:167-244` rejects compressible scanout modifiers and enforces `non_scanout_mem_backed` if `!isVidmem && hasVideoMemory`.
  2. `__nv_gem_user_memory_ops` (`KO:/nvidia-drm/nvidia-drm-gem-user-memory.c:175-183`): `IMPORT_USERSPACE_MEMORY` pinned pages (`VM_MIXEDMAP`).
  3. `__nv_gem_dma_buf_ops` (`KO:/nvidia-drm/nvidia-drm-gem-dma-buf.c:129-133`): `nv_drm_gem_prime_import_sg_table` (`getSystemMemoryHandleFromDmaBuf`) and `EXPORT_DMABUF_MEMORY`.
- **Fencing**: Legacy `nvidia.prime` (`96 ms` fallback via `msecs_to_jiffies(96)` at `KO:/nvidia-drm/nvidia-drm-fence.c:128-134`); modern `nvidia.semaphore_surface` (`NV_DRM_SEMAPHORE_SURFACE_FENCE_MAX_TIMEOUT_MS = 5000` ms cap at `KO:/nvidia-drm/nvidia-drm-fence.c:39,1395,1445`, `registerSemaphoreSurfaceCallback` + `nv_drm_workthread`).
- **Atomic Check & Commit -> KAPI (`KO:/nvidia-drm/nvidia-drm-modeset.c:395-844`, `KO:/nvidia-drm/nvidia-drm-crtc.c:1596,2413`, `KO:/nvidia-drm/nvidia-drm-drv.c:196-231`, `EXT:/src/nvidia-modeset/kapi/src/nvkms-kapi.c:3775-3827`)**:
  - `nv_drm_atomic_check` (`KO:/nvidia-drm/nvidia-drm-modeset.c:516-546`) -> `drm_atomic_helper_check` -> `nv_drm_atomic_apply_modeset_config(..., false)` (`:395-514`).
  - `nv_drm_atomic_commit` (`KO:/nvidia-drm/nvidia-drm-modeset.c:599-832`) waits on `nv_crtc->flip_list` (`3 * HZ` at `:656,803`) + `checkLutNotifier` (`:668,813`), swaps state (`drm_atomic_helper_swap_state` `:699`), calls `nv_drm_atomic_apply_modeset_config(..., true)` (`:717-719`), converts in-fences (`__nv_drm_convert_in_fences` `:460`), flushes write-combining if `bAllowWriteCombining` (`nv_drm_write_combine_flush` `:480-486`), and calls `nvKms->applyModeSetConfig` (`:488-491`; `ApplyModeSetConfig` calls `KmsSetMode` on mode/display/HDR changes, else `KmsFlip`). Completion fires `NVKMS_EVENT_TYPE_FLIP_OCCURRED` via `nv_drm_event_callback` (`KO:/nvidia-drm/nvidia-drm-drv.c:196-231`, flip dispatch `:218-223`) -> `nv_drm_handle_flip_occurred` (`KO:/nvidia-drm/nvidia-drm-modeset.c:834-844`) -> `__nv_drm_handle_flip_event` (`:555-597`) -> `drm_crtc_send_vblank_event` (`:572,584`).

#### Why `modeset=0` Disables KMS/DRM on Spark (`nvidia-drm-options-modeset0`)

Although `/etc/modprobe.d/nvidia-graphics-drivers-kms.conf` sets `options nvidia_drm modeset=1`, package `nvidia-drm-options-modeset0` (`25.07-1`) installs `/etc/modprobe.d/zz-nvidia-drm-override.conf` containing `options nvidia-drm modeset=0`, which sorts lexicographically last. When `modeset=0`:
1. `nv_drm_update_drm_driver_features()` (`KO:/nvidia-drm/nvidia-drm-drv.c:1945-1961`) returns early without adding `DRIVER_MODESET | DRIVER_ATOMIC`, `master_set`/`drop`, or `dumb_*`.
2. `nv_drm_dev_load()` (`KO:/nvidia-drm/nvidia-drm-drv.c:669-686`) checks `if (!drm_core_check_feature(dev, DRIVER_MODESET)) return 0;` at `:684-686`, leaving **`nv_dev->pDevice == NULL`**, skipping `allocateDevice()`/`grabOwnership()` and fbdev takeover (`:2032-2033`), and keeping `simpledrm` / SoC display uncontested.

---

## 4. Safe Read-Only `spark` Runtime Grounding — Honest Multi-Boot Snapshot (F12)

Read-only inspection on `spark` (`2026-11-28T18:01:24Z` – `2026-11-28T18:07:15Z`) establishes that `spark` rebooted **19 minutes after** the initial Survey 2 baseline (`2026-11-28T17:24Z`) into a `window0` configuration where `nvidia*.ko` modules are intentionally blacklisted.

### 4.1 Live `window0` Boot Observations (`uptime -s`: `2026-11-28T17:43:38Z`)

- **Kernel & Boot Args**: `Linux spark-b87b 7.0.0-1019-nvidia #19~24.04.2-Ubuntu SMP PREEMPT_DYNAMIC Sun Sep 6 18:35:11 UTC 2 aarch64 GNU/Linux` (`uname -a`). `/proc/cmdline` runs `iommu.passthrough=0 plymouth.use-simpledrm init_on_alloc=0 initcall_blacklist=tegra234_cbb_init pci=pcie_bus_safe`.
- **Active `/etc/modprobe.d/*` Policy**:
  - `/etc/modprobe.d/zz-window0-blacklist-nvidia.conf`: blacklists `nvidia`, `nvidia_uvm`, `nvidia_drm`, `nvidia_modeset`, `nouveau` and binds `install <mod> /bin/false` for all five.
  - `/etc/modprobe.d/zz-nvidia-drm-override.conf`: `options nvidia-drm modeset=0` (overriding `nvidia-graphics-drivers-kms.conf` `modeset=1`).
  - `/etc/modprobe.d/aien-nvidia-profiling.conf`: `options nvidia NVreg_RestrictProfilingToAdminUsers=0`.
- **Loaded Modules & Procfs**: `lsmod` shows **zero** `nvidia*` and **zero** `vfio*` modules loaded; `/proc/driver/nvidia/` does not exist (`No such file or directory`). Live `/proc/driver/nvidia-modeset/` runtime inspection is `NOT_RUN` in this boot.
- **PCIe & Sysfs (`000f:01:00.0`, `lspci -nnvvv` & `/sys/bus/pci/devices/000f:01:00.0/`)**:
  - `10de:2e12` (`rev a1`, `subsys 10de:0000`, `class 0x030000`), single `64M` 64-bit prefetchable BAR0 at `0x24000000`.
  - **Unbound**: no `driver` symlink, `enable=0`, `Control: BusMaster- DisINTx-`, `irq=255`, `msi_irqs/` absent.
  - Capabilities: `[48] MSI: Enable- Count=1/16`, `[b0] MSI-X: Enable- Count=9 Masked-` (table BAR0 `0xb90000`, PBA BAR0 `0xba0000`), `[2e0] ATS: Enable+`, `[2e8] PASID: Enable+ Max PASID Width: 14`.
  - IOMMU & Power: `iommu -> arm-smmu-v3.1.auto (smmu3.0x13000000)`, `iommu_group -> iommu_groups/20` (`/sys/bus/pci/devices/000f:01:00.0/iommu_group/type` = `DMA`, consistent with `iommu.passthrough=0` / `iommu: Default domain type: Translated`), `reset_method=flr bus`, `current_link_speed=2.5 GT/s PCIe x1` (`max x16`), `power/control=on`, `runtime_enabled=forbidden`.
- **Installed Module Metadata (`modinfo /lib/modules/7.0.0-1019-nvidia/kernel/nvidia-580-open/*.ko`)**: All 5 modules (`nvidia.ko`, `nvidia-uvm.ko`, `nvidia-modeset.ko`, `nvidia-drm.ko`, `nvidia-peermem.ko`) match `version: 580.173.02`, `vermagic: 7.0.0-1019-nvidia SMP preempt mod_unload modversions aarch64`, and `signer: Canonical Ltd. Kernel Module Signing` (`sig_key: E9:DF:13:0F:92:92:A9:B7`), with `nvidia.ko` advertising `import_ns: DMA_BUF` plus `nvidia,tegra264-display` / `nvidia,tegra234-display` DT aliases, `nvidia-uvm.ko` depending on `nvidia`, `nvidia-modeset.ko` depending on `video,nvidia`, `nvidia-drm.ko` depending on `drm_ttm_helper,nvidia-modeset`, and `nvidia-peermem.ko` having empty `depends`.

### 4.2 Multi-Boot State Comparison (Pre-Reboot Survey 2 vs Live `window0`)

| Dimension | Pre-Reboot Survey 2 (`2026-11-28T17:24Z`) | Current Live Boot (`uptime -s` `2026-11-28T17:43:38Z`) |
|---|---|---|
| Boot mode | `nvidia.ko` kernel stack active | `window0` boot (`zz-window0-blacklist-nvidia.conf` `/bin/false` blockers) |
| Kernel modules | `nvidia.ko` loaded | Zero `nvidia*`, zero `vfio*` loaded |
| `/proc/driver/nvidia/` | Present | Absent (`No such file or directory`) |
| `000f:01:00.0` (`10de:2e12`) | Bound to `nvidia` | Unbound (`driver` symlink absent, `enable=0`, `BusMaster-`, MSI/MSI-X `Enable-`, `iommu_group 20`) |
