# NVIDIA `580.173.02` SM121 (`GB20B` / GB10) Reverse-Engineering Workup & Technical Map

**Target Hardware & Driver:** NVIDIA GB10 Grace Blackwell Superchip (`SM121` / `GB20B`, PCI `10de:2e12` rev `a1` at `000f:01:00.0`, `subsys=10de:0000`, `BOOT_0=0x1bb000a1`, `BOOT_42=0x1bba1000`, single `64 MiB` BAR0 at `0x24000000`, IOMMU group 20 `DMA`, `arm-smmu-v3` `oas 40-bit`) mapped across NVIDIA Open GPU Kernel Modules `580.173.02` (`20e4e6e`, `aarch64`) and cross-walked to the pure-Omega GPU stack (`OMG:/native/gpu/`).

**Citation Roots & Clean-Room Contract:**
- **`KO:/<relpath>:<line>`** — `/usr/src/nvidia-580.173.02/<relpath>` (`nvidia-kernel-source-580-open` DKMS `kernel-open` tree, `470` files).
- **`EXT:/<relpath>:<line>`** — `~/workspace/_ext/open-gpu-kernel-modules-580.173.02/<relpath>` (full upstream `open-gpu-kernel-modules` `580.173.02` tree).
- **`OMG:/<relpath>:<line>`** — `<omega-helix>/<relpath>` (pure seeded-Omega `.om` sources).
- **Clean-Room & Safety Boundary:** This documentation suite contains **zero** proprietary firmware payloads or firmware disassemblies (only open-source driver code, ELF/container interface layouts, sizes, and labeled SHA-256 digests). On `spark`: never run `efibootmgr` or modify `/sys/firmware/efi/efivars`; never touch `/boot/efi/EFI`; never run `flashrom` or `fwupdmgr`; never touch `/dev/mtd` or `/dev/spidev`; never unload `nvidia.ko` (`rmmod nvidia`); and never write `/sys/bus/pci/devices/000f:01:00.0/reset` (PCIe FLR).

---

## 1. Master Architecture Overview & `GB20B` Hybrid HAL Summary

On DGX Spark (`spark`), the GPU presents as a single integrated PCIe root-complex endpoint (`000f:01:00.0`, `10de:2e12`, `subsys=10de:0000`) backed by Grace-Blackwell coherent unified LPDDR5x system memory (`PDB_PROP_GPU_ZERO_FB = NV_TRUE`, `PDB_PROP_GPU_ATS_SUPPORTED = NV_TRUE`, `EXT:/src/nvidia/generated/g_gpu_nvoc.c:161,218`).

### 1.1 Silicon Identity & `NVOC` `HalVarIdx 74`

- **PCI Matching & `Model: Unknown`:** `nvidia.ko` matches `000f:01:00.0` via the VGA class wildcard in `nv_pci_table[]` (`KO:/nvidia/nv-pci-table.c:39-57`) rather than an explicit device ID entry. `rm_get_device_name` looks up `0x2E12` in `sChipsReleased[]` (`EXT:/src/nvidia/generated/g_nv_name_released.h:34`); the sole `0x2E12` entry is `0x21ec` (`EXT:/src/nvidia/generated/g_nv_name_released.h:5481`). It expects `subSystemID == 0x21ec` (`subSystemVendorID == 0x10de`), so because `spark` advertises `subsys=10de:0000`, `/proc/driver/nvidia/gpus/000f:01:00.0/information` prints `Model: Unknown`.
- **Hardware Boot Registers:** `NV_PMC_BOOT_0` (`0x00000000`) = `0x1bb000a1` (`NV_PMC_BOOT_0_IMPLEMENTATION` at `EXT:/src/common/inc/swref/published/nv_ref.h:112`, `_B` at `:124`, `NV_PMC_BOOT_0_ARCHITECTURE_GB200` at `:136`) and `NV_PMC_BOOT_42` (`0x00000A00`) = `0x1bba1000` (`NV_PMC_BOOT_42_CHIP_ID` at `EXT:/src/common/inc/swref/published/nv_ref.h:171`, `NV_PMC_BOOT_42_IMPLEMENTATION_B` at `:165`, `NV_PMC_BOOT_42_ARCHITECTURE_GB200` at `:183`), decoding `0x1B` + `0xB`, `A1` silicon.
- **NVOC Dispatch (`HalVarIdx 74`):** `__nvoc_init_halspec_ChipHal` (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:17`) assigns `pChipHal->__nvoc_HalVarIdx = 74` (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:154-158`) under `RmVariantHal = PF_KERNEL_ONLY` (`1`).

### 1.2 Hybrid `GB20B` / `GB10B` / `GB202` / `GB100` HAL Composition & 29 Child Classes

`GB20B` is **not** a uniform copy of `GB10B` or discrete `GB202`:
- **`GB20B`-specific (`29` child classes):** `gpuChildrenPresent_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:56-95`) instantiates 29 engine classes — including `2` `KernelCE` instances, `2` `KernelGraphics` instances, `1` regkey-gated `KernelGsplite` stub, and the `GB20B`-exclusive `KernelHFRP` — while **omitting** `KernelFsp`, `KernelNvlink`, and `KernelCcu`. `kern_gpu_gb20b.c` also supplies `gpuHandleSecFault_GB20B`, `gpuPowerOn_GB20B`, and `gpuPowerOff_GB20B`; `KernelSec2` adds `ksec2*_GB20B` (`cotPayloadVersion = 2`); `KernelCE` adds `kce*_GB20B` (`PCE 0 -> LCE 1`, `PCE 1 -> LCE 0`); `MemoryManager` adds `memmgr*Kind*_GB20B` and `memmgrIsMemoryIoCoherent_GB20B`; and `KernelHwpm` binds `khwpmGetCblockInfo_GB20B`.
- **Inherited `GB10B` paths:** `KernelBus` BAR0 windowing & flush (`kbusWriteBAR0WindowBase_GB10B`, `kbusFlush_GB10B`), `KernelChannel` 52-bit USERD validation (`kchannelIsUserdAddrSizeValid_GB10B`), `KernelGsp` WPR metadata (`kgspPopulateWprMeta_GB10B`), `KernelMemorySystem` flush buffer (`kmemsysProgramSysmemFlushBuffer_GB10B`), `MemoryManager` zero-FB carveout heaps (`memmgrInitZeroFbRegionsHal_GB10B`), `OBJTMR` read-only delta (`tmrSetCurrentTime_GB10B`), and `GpuArch` 41-bit PA (`gpuarchGetSystemPhysAddrWidth_GB10B`, whereas `gpuarchGetDmaAddrWidth` falls back to stub `_4a4dee` on `GB20B`).
- **Inherited `GB202` / `GB100` / `GH100` paths:** `KernelFifo` (`kfifoGenerateWorkSubmitTokenHal_GB202` bit-30 doorbell token, `kfifoStartChannelHalt_GB202`, `kfifoCompleteChannelHalt_GB202`, `kfifoGetClientIdString_GB202`), `Intr` (`intr*_GB202` / `GH100`), `KernelGsp` (`*_GB100` / `*_GH100` / `*_GA102`), `KernelBif` (`*_GB100` / `*_GH100`), and `nvidia-uvm` (`uvm_hal_mmu_mode_blackwell_integrated` restricting UVM leaves to `2M | 64K | 4K`).
- **Critical `GB20B` vs `GB10B` / `GB202` Divergences:** `PDB_PROP_GPU_TRIGGER_PCIE_FLR = NV_FALSE` (`EXT:/src/nvidia/generated/g_gpu_nvoc.c:177`); `PDB_PROP_GPU_CLKS_IN_TEGRA_SOC = NV_FALSE` (`EXT:/src/nvidia/generated/g_gpu_nvoc.c:188`); `PDB_PROP_GPU_PREINITIALIZED_WPR_REGION = NV_TRUE` (`EXT:/src/nvidia/generated/g_gpu_nvoc.c:195`); `PDB_PROP_GPU_MIG_SUPPORTED = NV_FALSE` (`EXT:/src/nvidia/generated/g_gpu_nvoc.c:241`); and `PDB_PROP_GPU_IS_SOC_SDM = NV_TRUE` (`EXT:/src/nvidia/generated/g_gpu_nvoc.c:473`).

Detailed maps live in [01-HAL-PCI-BUS-POWER.md](01-HAL-PCI-BUS-POWER.md) through [05-INTR-FAULT-RECOVERY-MODESET.md](05-INTR-FAULT-RECOVERY-MODESET.md).

---

## 2. Complete Directory & Module Inventory on `spark` (Feature F1)

### 2.1 `/usr/src/nvidia-580.173.02/` (`KO:/`, DKMS `kernel-open` Package)

Verified directly on `spark` (`nvidia-kernel-source-580-open` `580.173.02-0ubuntu0.24.04.1`, `arm64`): `/usr/src/nvidia-580.173.02/` holds **`470` regular files**, **`0` symlinks**, and **`31M`** total across `6` root build files (`Kbuild`, `Makefile`, `conftest.sh`, `count-lines.mk`, `header-presence-tests.mk`, `pahole.sh`) and `6` subdirectories building all `5` Linux kernel modules (`KO:/Kbuild:74`):

| Subtree / Module | Size (`du -sh`) | Total Files | `Kbuild` Target | Role & Prebuilt Binary Objects (Labeled SHA-256) |
|---|---:|---:|---|---|
| `common/` | `760K` | `63` | *(headers)* | Shared `common/inc/` & `common/inc/os/` kernel-open headers (`nv.h`, `nv-linux.h`, `nv-pgprot.h`, `nv_uvm_interface.h`, `nv-firmware.h`, `nv-ioctl-numbers.h`). |
| `nvidia/` (`nvidia.ko`) | `19M` | `102` | `nvidia/nvidia.Kbuild:12` (`obj-m += nvidia.o`) | Linux PCI, platform, DMA, procfs, mmap, ioctl, UVM bridge, and `libspdm_*` shims (`nv.c`, `nv-pci.c`, `nv-mmap.c`, `nv-dma.c`, `nv-vm.c`), plus prebuilt `nvidia/nv-kernel.o_binary` (`18,046,456` B, SHA-256 `cfdc6eea22ac31cfecd42f3731d1cacaa2318ef016dbf3804c7566aa186fb725`). |
| `nvidia-modeset/` (`nvidia-modeset.ko`) | `3.2M` | `7` | `nvidia-modeset/nvidia-modeset.Kbuild:14` (`obj-m += nvidia-modeset.o`) | Linux NVKMS OS shim (`nvidia-modeset-linux.c`, `nv-kthread-q.c`) plus prebuilt `nvidia-modeset/nv-modeset-kernel.o_binary` (`3,191,312` B, SHA-256 `b7ba73bd289387e02c50ff593b8a788f19a044e62ad9bccc2fc3df446429b15a`). |
| `nvidia-drm/` (`nvidia-drm.ko`) | `584K` | `43` | `nvidia-drm/nvidia-drm.Kbuild:17` (`obj-m += nvidia-drm.o`) | Full open-source DRM/KMS/GEM/DMA-BUF/fence driver (`nvidia-drm.c`, `nvidia-drm-drv.c`, `nvidia-drm-gem*.c`). |
| `nvidia-peermem/` (`nvidia-peermem.ko`) | `56K` | `4` | `nvidia-peermem/nvidia-peermem.Kbuild:14` (`obj-m += nvidia-peermem.o`) | Full open-source GPUDirect RDMA `peer_mem` bridge (`nvidia-peermem.c`, `nv-p2p.h`, `peer_mem.h`). |
| `nvidia-uvm/` (`nvidia-uvm.ko`) | `6.6M` | `245` | `nvidia-uvm/nvidia-uvm.Kbuild:16` (`obj-m += nvidia-uvm.o`) | Full open-source UVM driver (`231` direct files + `14` under `hwref/`, including `uvm_blackwell*.c`, `uvm_ats*.c`, `uvm_hmm.c`). |
| **Total (`KO:/`)** | **`31M`** | **`470`** | **`5` `.ko` modules** | `6` root + `63` + `102` + `7` + `43` + `4` + `245` = `470` regular files (`0` symlinks). |

### 2.2 Full `open-gpu-kernel-modules` `580.173.02` (`20e4e6e`) Source Trees & Parity

Two complete, clean, git-identical upstream `open-gpu-kernel-modules` trees at tag `580.173.02` (`20e4e6e`, `version.mk`: `NVIDIA_VERSION = 580.173.02`) exist on `spark`:

1. **`~/workspace/_ext/open-gpu-kernel-modules-580.173.02/` (`EXT:/`):** `152M`, **`3,800` non-`.git` files** (`3,826` total including `26` `.git/` metadata files): `kernel-open/` (`470`), `src/` (`3,312`, `120M`), `nouveau/` (`5`), `.github/` (`3` under `ISSUE_TEMPLATE/`), and `10` root files (including `.gitignore`).
   - `src/nvidia/` (`84M`, `1,739` files): `arch/` (`99`), `generated/` (`480`), `inc/` (`394`), `interface/` (`18`), `src/` (`744`), plus `4` build files.
   - `src/nvidia-modeset/` (`6.0M`, `144` files): `include/` (`52`), `interface/` (`6`), `kapi/` (`7`), `lib/` (`2`), `os-interface/` (`2`), `src/` (`73`), plus `2` build files.
   - `src/common/` (`30M`, `1,429` files): `displayport/` (`70`), `inc/` (`399`, including `swref/published/blackwell/gb20b/`), `modeset/` (`38`), `nvlink/` (`29`), `nvswitch/` (`149`), `sdk/` (`555`), `shared/` (`9`), `softfloat/` (`101`), `src/` (`2`), `unix/` (`63`), `uproc/` (`14`).
2. **`~/work/nvidia-gsp-vendor/`:** `152M`, commit `20e4e6e` (`580.173.02`), `3,800` non-`.git` files (`3,826` total including `26` `.git/` metadata files). `diff -rq -x .git` against `_ext/open-gpu-kernel-modules-580.173.02` returns exit code `0` (**zero differences**).
3. **DKMS Parity (`diff -rq /usr/src/nvidia-580.173.02 .../kernel-open`):** Returns **only 4 presence differences** (`dkms.conf` and `.gitignore` only in `EXT:/kernel-open/`; `nv-kernel.o_binary` and `nv-modeset-kernel.o_binary` only in `KO:/`), with **zero** content diffs across all shared files.
4. **Partial Vendored Subsets:** Partial `third_party/nvidia-open-580.173.02` copies also exist under `~/{workspace,work,review,canon}/` (`225` directories at `-maxdepth 5` [`94`/`119`/`11`/`1`], `412` at `-maxdepth 6` [`107`/`293`/`11`/`1`], and `603` unbounded [`110`/`472`/`20`/`1`], each holding a small subset of headers/sources for downstream builds).

---

## 3. Subsystem Cross-Reference Index (`01`–`05`)

| Doc | Scope & Kernel Modules Covered | Verified Key Sections & GFM `#Anchors` |
|---|---|---|
| [01-HAL-PCI-BUS-POWER.md](01-HAL-PCI-BUS-POWER.md) | `nvidia.ko` PCI probe, `GB20B` `HalVarIdx 74` NVOC matrix, `KernelBif`, `KernelBus`, SoC boundary, ioctls, `KernelHFRP`, `OBJTMR`, `SEC_FAULT`, reset/RTD3/S0ix | [1. Chip Identity & NVOC HAL](01-HAL-PCI-BUS-POWER.md#1-chip-identity-boot-registers--nvoc-hal-resolution-gb20b-halvaridx-74) · [1.5 29-Entry Children](01-HAL-PCI-BUS-POWER.md#15-complete-29-entry-gpuchildrenpresent_gb20b-topology) · [2. OS & IOCTL Path](01-HAL-PCI-BUS-POWER.md#2-nvidiako-os-interface-ioctl-dispatch--dma-width-split) · [3. Bus, PCIe & BAR0](01-HAL-PCI-BUS-POWER.md#3-bus-pcie-bar0-xtl--soc-platform-paths) · [4. Power, HFRP & Reset](01-HAL-PCI-BUS-POWER.md#4-power-clock-timer-reset--hfrp) · [5. Omega Takeaways](01-HAL-PCI-BUS-POWER.md#5-omega-driver-vfio-pci--bare-metal-troubleshooting-takeaways) |
| [02-GSP-BOOT-AND-RPC.md](02-GSP-BOOT-AND-RPC.md) | `gsp_ga10x.bin` ELF64 (`gb20y`), `KernelSec2` COT v2, `Spdm`/`ConfidentialCompute`/`KernelGsplite0`, `KernelGsp` WPR2, `GspMsgQueuesInit`, `msgq` / `VRPC` ABI, LIBOS3 logs & CrashCat | [1. Firmware & Containers](02-GSP-BOOT-AND-RPC.md#1-firmware-family-selection--clean-room-container-format) · [2. SEC2 COT & WPR2](02-GSP-BOOT-AND-RPC.md#2-sec2-chain-of-trust-cot-spdm-confcompute-pre-initialized-wpr2--gb20b-boot-sequence) · [2.5 SEC2/GSP MMIO Map](02-GSP-BOOT-AND-RPC.md#25-complete-gb20b-sec2--gsp-bar0-mmio-register-map) · [3. Message Queue & RPC ABI](02-GSP-BOOT-AND-RPC.md#3-cpu-message-queue-libos--gsp-rm-rpc-abi) · [4. Logs, CrashCat & Matrix](02-GSP-BOOT-AND-RPC.md#4-gsp-logging-crashcat--bootrpc-failure-troubleshooting) |
| [03-MEMORY-GMMU-UVM.md](03-MEMORY-GMMU-UVM.md) | `ZERO_FB` + `ATS_SUPPORTED`, 41-bit PA vs 40-bit DMA, `MemoryManager`, `KernelMemorySystem`, `MT_NORMAL_NC`, `KernelGmmu` v3, full `nvidia-uvm`, `nvidia-peermem` & `mlx5_ib` | [1. Zero-FB, 41/40-bit DMA & Coherence](03-MEMORY-GMMU-UVM.md#1-zero-fb-unified-memory-41-bit-pa-vs-40-bit-dma-memorymanager--kernelmemorysystem) · [1.5 ARM64 `pgprot` & `OMG:`](03-MEMORY-GMMU-UVM.md#15-linux-cache-attributes-arm64-mt_normal_nc-vs-mt_device_ngnrne--omgnativegpu-crosswalk) · [2. GMMU v3 & Faults](03-MEMORY-GMMU-UVM.md#2-gmmu-page-tables-tlb-invalidation--fault-packet-formats-gb20b--gb10x--gb100--gh100) · [3. Full `nvidia-uvm.ko`](03-MEMORY-GMMU-UVM.md#3-full-nvidia-uvmko-architecture-for-gb20b) · [4. `nvidia-peermem.ko`](03-MEMORY-GMMU-UVM.md#4-nvidia-peermemko--gpudirect-rdma-peerdirect) · [5. Live Grounding & Playbook](03-MEMORY-GMMU-UVM.md#5-live-spark-grounding--omega-troubleshooting-playbook) |
| [04-FIFO-CHANNELS-ENGINES.md](04-FIFO-CHANNELS-ENGINES.md) | `KernelFifo`/`KernelChannel`, `dev_runlist.h`, USERD/GPFIFO, bit-30 doorbell, `KernelCE`/`KernelGraphics`/`KernelHwpm`, `nv_gpu_ops.c`, `OMG:/native/gpu/` crosswalk | [1. FIFO & Channel HAL](04-FIFO-CHANNELS-ENGINES.md#1-gb20b-halvaridx-74-fifo--channel-nvoc-hal-composition) · [2. Runlist & Instance Block](04-FIFO-CHANNELS-ENGINES.md#2-runlist-chram-instance-block-and-ramfc-architecture) · [3. TSG, USERD, GPFIFO & Doorbell](04-FIFO-CHANNELS-ENGINES.md#3-tsg-ctxshare-vas-userd-gpfifo-and-doorbell) · [5. Engines & Class Matrix](04-FIFO-CHANNELS-ENGINES.md#5-engines-present-on-gb20b-gpuchildrenpresent_gb20b) · [6. RMAPI / UVM Channel Ops](04-FIFO-CHANNELS-ENGINES.md#6-rmapi--uvm-channel-ops-nv_gpu_opsc-rm-gpu-opsc-nvidia-uvm) · [7. `OMG:/native/gpu/` Crosswalk](04-FIFO-CHANNELS-ENGINES.md#7-omgnativegpu-clean-room-crosswalk--sm121-troubleshooting-pitfalls) |
| [05-INTR-FAULT-RECOVERY-MODESET.md](05-INTR-FAULT-RECOVERY-MODESET.md) | OS ISR/BH, MSI-X, `Intr` tree, `SwIntr`, `SEC_FAULT`, `KernelRc`/`NvDebugDump`/`STOP_CHANNEL`, `nvidia-modeset`, `nvidia-drm`, live `spark` grounding | [1. Interrupts & `SEC_FAULT`](05-INTR-FAULT-RECOVERY-MODESET.md#1-interrupt-tree-msi-x-swintr-uvm-bridge--sec_fault-f10a) · [2. Faults, `KernelRc` & `STOP_CHANNEL`](05-INTR-FAULT-RECOVERY-MODESET.md#2-fault-handling-robust-channels-kernelrc-nvdebugdump--timeout-recovery-f10b) · [3. `nvidia-modeset` & `nvidia-drm`](05-INTR-FAULT-RECOVERY-MODESET.md#3-nvidia-modesetko--nvidia-drmko-complete-module-mapping-f11) · [4. Live `spark` Multi-Boot Baseline](05-INTR-FAULT-RECOVERY-MODESET.md#4-safe-read-only-spark-runtime-grounding--honest-multi-boot-snapshot-f12) |

---

## 4. Safe Read-Only `spark` Runtime Baseline (Feature F12)

Read-only inspection on `spark` (`ssh spark`) captures two distinct, honestly separated states — the **live `window0` post-reboot boot** (userspace/VFIO-ready with NVIDIA modules blacklisted) and the **pre-reboot `nvidia.ko`-loaded Survey 2 snapshot** (from the prior boot before blacklisting):

| Observation Axis | Live `window0` Post-Reboot State (`uptime -s`: `2026-11-28 11:43:38` CST / `17:43:38Z`) | Pre-Reboot `nvidia.ko`-Loaded Survey 2 Snapshot (`2026-11-28T17:24Z`) |
|---|---|---|
| **Kernel & Cmdline** | `Linux spark-b87b 7.0.0-1019-nvidia #19~24.04.2-Ubuntu SMP PREEMPT_DYNAMIC aarch64`; `iommu.passthrough=0 init_on_alloc=0 initcall_blacklist=tegra234_cbb_init pci=pcie_bus_safe` | Identical kernel & cmdline (`7.0.0-1019-nvidia`, `arm-smmu-v3` `oas 40-bit`) |
| **`lsmod` & `/etc/modprobe.d`** | Zero `nvidia*` / `vfio*` modules loaded (`lsmod`); `/etc/modprobe.d/zz-window0-blacklist-nvidia.conf` blacklists `nvidia`, `nvidia_uvm`, `nvidia_drm`, `nvidia_modeset`, `nouveau` via `/bin/false`; `/etc/modprobe.d/zz-nvidia-drm-override.conf` forces `modeset=0` | `nvidia` (`14,688,256` B) & `nvidia_uvm` (`1,912,832` B) loaded (`nvidia-modeset`, `nvidia-drm`, `nvidia-peermem` unloaded); `uvm_ats_mode=1`, `uvm_disable_hmm=Y` |
| **PCI `000f:01:00.0` (`lspci` & `sysfs`)** | **`<UNBOUND>`** (`driver` symlink absent), `[0300]` `10de:2e12` (rev `a1`), `subsys=10de:0000`, sole `BAR0` `64 MiB` at `0x24000000` (`resource`: `0x24000000..0x27ffffff`, remaining BARs `0`), `enable=0`, `irq=255`, `MSI-X: Enable- Count=9`, `ATS: Enable+`, `PASID: Enable+` (width `14`), `iommu_group` `20` (`type=DMA`, `arm-smmu-v3.1.auto`) | Bound to `nvidia`, `enable=1`, `MSI-X: Enable+ Count=9` (clamped to `8` by RM), `irq=341`, `power/control=auto` |
| **`/proc/driver/nvidia/*`** | **Absent** (`nvidia.ko` blacklisted in `window0`) | Present: `Model: Unknown`, `DMA Size: 41 bits` (`DMA Mask: 0x1ffffffffff`), `EnableGpuFirmware: 18`, `EnableGpuFirmwareLogs: 2`, `Runtime D3 status: Disabled by default`, `S0ix: Supported / Disabled` |
| **`dmesg` / `kern.log` & `modinfo`** | Boot `dmesg` confirms `pci 000f:01:00.0: [10de:2e12]`, `Adding to iommu group 20`, `simpledrm`; `modinfo` on all 5 `.ko` files under `/lib/modules/7.0.0-1019-nvidia/kernel/nvidia-580-open/*.ko` confirms `version: 580.173.02`, `modeset` param default `0` | `dmesg`: `NVRM: loading ... 580.173.02`, `Using 40-bit DMA addresses`, `NV_ERR_TIMEOUT` (`0x65`) on `NVA06F_CTRL_CMD_STOP_CHANNEL` (`nv_gpu_ops.c:10961`), `NV_ERR_NO_MEMORY` (`0x51`) from `_memdescAllocInternal` (`mem_desc.c:1359`) |
| **Firmware Directory Metadata** | `/lib/firmware/nvidia/580.173.02/gsp_ga10x.bin` (`75,012,080` B, SHA-256 `32cb7cf3e77f97e92f6e92135939ccb3ba382748144569c0dfccf3338d43d963`) and `gsp_tu10x.bin` (`30,471,256` B, SHA-256 `6f3ccbd570c7ac2a7ea910d9d87fc3d23db9ae3dfe82020ea07b17a30954495e`); `gsp_log_ga10x.bin` absent | Identical firmware files on disk |

---

## 5. Complete `OMG:/native/gpu/*.om` Inventory & Troubleshooting Crosswalk (Feature F13)

### 5.1 Complete 19-File `OMG:/native/gpu/*.om` Inventory (`26,899` Lines)

| File (`OMG:/native/gpu/`) | Lines | Role & Hardware / Driver Scope |
|---|---:|---|
| `context.om` | `1,396` | Primary RM/UVM & `/dev/aien-gpu` interface (`nvstart`, `nvfull`, `nvalloc_ex`, `nvcpumap`, `nvchan`, `nvsend`, `nvpush`, `nvwait`, `nvchstop`, `nvstop`, `agfull`, `agalloc_ex`, `agchan`, `agchstop`) |
| `aien_m16.om` | `382` | Standalone M16 `/dev/aien-gpu` hardware gate (`BOOT_0`/`BOOT_42` identity, 4 uncached allocs, `0xCEC0`, `cpufence` barriers, doorbell negative control) |
| `batch.om` | `198` | Batched GPFIFO submission (`gbbopen` uncached `1 MiB` pushbuffer, `gbbegin`, `gbappend` WFI + shader invalidation, `gbtail` `L2_FLUSH_DIRTY` + WFI) |
| `ring.om` | `1,174` | Pillar 3 Grace<->Blackwell `270,336`-byte lock-free shared ring (`RING_NVALLOC_CACHED=0`, `cpufence`/`DSB SY`, `cpurelax`/`YIELD`, `RING_OFF_DOORBELL`, `RING_ERR_TIMEOUT`) |
| `gk.om` | `3,191` | SM121 SASS emitter + launch engine (`gkopen_ex` uncached slots `0..4` / cached arena slot `5`, `gkbody` `L2_SYSMEM_NCOH_INVALIDATE`, `gbtail` `L2_FLUSH_DIRTY`, `gkwait`/`gkpoll`) |
| `launch.om` | `290` | Standalone `VECTOR_1D` `0xCEC0` launch (`gbsetup`, inline DMA cbank/QMD, `gbrel` WFI release, `L2_FLUSH_DIRTY`, `nvsend`/`nvwait`) |
| `gg.om` | `5,265` | OLLm GPU training step (`ggsetupfail`/`ggdie`, explicit error `81`=`0x51` stage-35 retry vs stage-21 abort, arena planning, forward/backward/AdamW) |
| `bf_dna.om` | `817` | Pure-Omega `ollm-dna` GB10 backend wrapping `gk.om` / `bf_kernels.om` / `batch.om` |
| `vector.om` | `49` | Handwritten `512` B SM121 `vecadd` SASS quad emitter (`gbvec`) |
| `gr.om` | `3,059` | SM121 row/elementwise SASS kernels (slots `9..24`) |
| `gt.om` | `1,352` | SM121 1.58-bit ternary & 2/4-bit LUT-GEMM SASS emitters |
| `gm.om` | `1,157` | Pillar 1 persistent SM121 megakernel & double-buffered code swap |
| `bf_kernels.om` | `714` | SM121 BF16 SASS kernels (slots `88..94`) |
| `ejit.om` | `2,824` | Pillar 6 Proof-Carrying Helix SM121 SASS JIT & antibody verifier |
| `gb.om` | `1,894` | BF16 tensor-core reference/parity gates (`gbcmp`, `gbcmp2`, `gbfrag`) |
| `metal_io.om` | `687` | macOS ARM64 Mach-O `libSystem` I/O hooks (`@ng a64 macho`) |
| `metal_macos.om` | `2,387` | Apple Silicon Metal backend (`Metal.framework`) |
| `metal_msl.om` | `43` | Embedded Metal Shading Language compute kernels |
| `mpool.om` | `20` | Static bank-B stub for `macos-metal` Mach-O `1 GiB` limit |

### 5.2 Troubleshooting Playbook Crosswalk (`OMG:` -> `580.173.02` -> `01`–`05`)

| Failure Mode / Diagnostic Signal | `OMG:/native/gpu/` Touchpoint | `580.173.02` Root Cause (`KO:` / `EXT:`) | Playbook & Deep-Dive |
|---|---|---|---|
| **`NV_ERR_NO_MEMORY` (`0x51` / `81`)** | `context.om:1246-1258` retries `50 x 100 ms` at `nvstage == 35` (`0xCEC0`); `gg.om:47-55` aborts at `nvstage == 21` (`nvalloc_ex`) | `_memdescAllocInternal` (`EXT:/src/nvidia/src/kernel/gpu/mem_mgr/mem_desc.c:1359`) fails `osAllocPages` / `memdescMapIommu` under `ZERO_FB` + `40-bit` probe DMA mask (`gpuarchGetDmaAddrWidth_GB10B` at `EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_arch_gb10b.c:32-42`) or IOMMU/CMA pressure | [03 §1.2](03-MEMORY-GMMU-UVM.md#12-41-bit-system-physical-address-vs-40-bit-inst-block-dma-mask--mem_descc1359-oom) · [04 §7.2](04-FIFO-CHANNELS-ENGINES.md#72-concrete-troubleshooting-pitfalls-for-independent-sm121-drivers) |
| **`NV_ERR_TIMEOUT` (`0x65`) on channel stop / teardown** | `context.om:1129-1175` (`nvchstop` UVM unregister `28` -> `NV_ESC_RM_FREE`); `context.om:1384` & `batch.om:154,172` latch `nvfault` | `nvGpuOpsStopChannel` (`EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:10961-10967`) blocks on synchronous `NVA06F_CTRL_CMD_STOP_CHANNEL` GSP RPC (`kchannelCtrlCmdStopChannel_IMPL` at `EXT:/src/nvidia/src/kernel/gpu/fifo/kernel_channel.c:1960-1979`) or `kfifoCompleteChannelHalt_GB202` (`NV_RUNLIST_PREEMPT_PENDING`) | [05 §2.3](05-INTR-FAULT-RECOVERY-MODESET.md#23-nva06f_ctrl_cmd_stop_channel-timeout-path-nv_err_timeout-0x65) · [03 §3.5](03-MEMORY-GMMU-UVM.md#35-nvidiako---nvidia-uvmko-bridge--stop_channel-timeout-root-cause) |
| **Stale completion marks (`1.06 s` L2 stall) or Grace `DSB` ordering race** | `gk.om:2705-2725` (`cached=false` slots `0..4`); `ring.om:6-11,251-262` (`RING_NVALLOC_CACHED=0`, `cpufence`); `aien_m16.om:316-330` (`cpufence`) vs `context.om:1344-1348` (`nvpush`) | `GB20B` L2 is `FB_CACHE_WRITE_MODE_WRITEBACK`; `KO:/common/inc/nv-pgprot.h:69-70` maps `NV_PGPROT_UNCACHED` to `MT_NORMAL_NC` while `KO:/nvidia/nv-mmap.c:567-598` forces `NV_MEMORY_UNCACHED` on BAR0/USERD | [03 §1.5](03-MEMORY-GMMU-UVM.md#15-linux-cache-attributes-arm64-mt_normal_nc-vs-mt_device_ngnrne--omgnativegpu-crosswalk) · [04 §7.2](04-FIFO-CHANNELS-ENGINES.md#72-concrete-troubleshooting-pitfalls-for-independent-sm121-drivers) |
| **Silent doorbell miss (token bit `30` vs bit `22`)** | `context.om:1264,1348` (`0xC36F0108` -> `BAR0+0x90`); `aien_m16.om:6,329` (bit-30 token + negative control) | `kfifoGenerateWorkSubmitTokenHal_GB202` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb202.c:50-85`) sets `NV_VIRTUAL_FUNCTION_DOORBELL_RUNLIST_DOORBELL_ENABLE` at **bit 30** (`gb202/dev_vm.h`), unlike `gb100` bit 22 | [04 §3.4](04-FIFO-CHANNELS-ENGINES.md#34-doorbell--work-submit-token--bit-30-gb202gb20b-vs-bit-22-gb100-divergence) |
| **40-bit (`1 TiB`) GPFIFO vs 49-bit VAS ceiling** | `context.om:756,1331` (`1099511627776` = `1 TiB`), `:1269` (`1099444518912` = `1 TiB - 64 MiB`), `:1078` (`0x1fffffb000000` `FERMI_VASPACE_A`) | `NVC96F_GP_ENTRY0_GET` + `GP_ENTRY1_GET_HI` (`EXT:/src/common/sdk/nvidia/inc/class/clc96f.h:95,98`) encode 40-bit pointers without `SET_PB_SEGMENT_EXTENDED_BASE`; `NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS` is `41` | [04 §3.3](04-FIFO-CHANNELS-ENGINES.md#33-64-bit-nvc96f_gp_entry--nvca6f_gp_entry-layout) · [03 §1.2](03-MEMORY-GMMU-UVM.md#12-41-bit-system-physical-address-vs-40-bit-inst-block-dma-mask--mem_descc1359-oom) |
| **Shader & L2 cache invalidation mismatch** | `batch.om:94-98` (`gbrel` + `gbmth`/`gbemit` shader invalidation `0x021c`/`0x1011`); `gk.om:2492-2499` (`0x88000000` `L2_SYSMEM_NCOH_INVALIDATE`); `launch.om:220-227` (`0x80000000` `L2_FLUSH_DIRTY`) | `NVC5C0_INVALIDATE_SHADER_CACHES` (`EXT:/src/common/sdk/nvidia/inc/class/clc5c0.h:221-236`) and `NVC96F_MEM_OP_D` (`EXT:/src/common/sdk/nvidia/inc/class/clc96f.h:67-73`) | [04 §7.1](04-FIFO-CHANNELS-ENGINES.md#71-omgnativegpu-submission--teardown-crosswalk-vs-58017302) |
| **GSP boot / COT / RPC timeout (Xid 119) / Panic (Xid 120)** | Bare-metal `vfio-pci` / `aien-gpu` GSP bring-up checkpoints | `NV_PMC_SCRATCH_RESET_PLUS_2 == 0xFF`, `ksec2SendBootCommands_GB20B` (`NVDM_PAYLOAD_COT` v2), `GspMsgQueueSendCommand`, `DMB ST`/`DMB SY`, `SWGEN0` clear-before-drain, `WFL0`/`WFL1` CrashCat | [02 §4.4](02-GSP-BOOT-AND-RPC.md#44-independent-omega-driver-gb20b--sm121-troubleshooting-matrix) · [05 §2](05-INTR-FAULT-RECOVERY-MODESET.md#2-fault-handling-robust-channels-kernelrc-nvdebugdump--timeout-recovery-f10b) |
| **`SEC_FAULT` (`0xFFFFFFFF` / SCPM dummy) & Reset Hazard** | Any unexplained `0xFFFFFFFF` PRI read or hardware lockdown | `gpuHandleSecFault_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:103-182`, PCI `0x2B4`); **never** trigger PCIe FLR (`PDB_PROP_GPU_TRIGGER_PCIE_FLR == NV_FALSE`) — only cold reset clears `SEC_FAULT` | [01 §4.4](01-HAL-PCI-BUS-POWER.md#44-reset--flr-hazard--runtime-d3--s0ix-source-decision-chains) · [05 §1.4](05-INTR-FAULT-RECOVERY-MODESET.md#14-gpuhandlesecfault_gb20b-extsrcnvidiasrckernelgpuarchblackwellkern_gpu_gb20bc-pci-config-0x2b4--xid-110) |
