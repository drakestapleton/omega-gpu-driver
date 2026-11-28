# 02 — GSP-RM Boot, SEC2 Chain-of-Trust, Message Queue & RPC ABI (`580.173.02` / SM121 `GB20B`)

**Target Silicon:** NVIDIA GB10 Grace Blackwell Superchip (`SM121` / `GB20B`, PCI `10de:2e12` at `000f:01:00.0`, `NVOC HalVarIdx 74`, `arch=0x01B0`, `impl=0x0B`, zero-FB unified LPDDR5x with `ATS_SUPPORTED`)  
**Driver Baseline:** NVIDIA Open GPU Kernel Modules `580.173.02`  
**Clean-Room & Citation Contract:**
- `KO:/<relpath>:<line>` — `/usr/src/nvidia-580.173.02/<relpath>` (Ubuntu `nvidia-kernel-source-580-open` DKMS tree, verified identical to `EXT:/kernel-open/<relpath>`)
- `EXT:/<relpath>:<line>` — `~/workspace/_ext/open-gpu-kernel-modules-580.173.02/<relpath>` (full `580.173.02` upstream source tree)
- `OMG:/<relpath>:<line>` — `<omega-helix>/<relpath>`
- **Zero proprietary firmware payloads:** This document contains only open-source driver interfaces, ELF container section metadata, cryptographic hashes/sizes, register offsets, and wire protocols. No raw firmware binary bytes or firmware disassemblies are included.

---

## Executive Architecture Overview

Unlike discrete PCIe Blackwell GPUs (`GB202`+) that boot GSP-RM through an FSP microcontroller or Turing/Ampere GPUs that kick GSP directly via CPU BootROM writes, **`GB20B` (SM121) boots GSP-RM exclusively through SEC2 Chain-of-Trust (COT)** (`PDB_PROP_KSEC2_BOOT_GSPFMC = NV_TRUE`, `cotPayloadVersion = 2`) and operates with **pre-initialized WPR2** (`PDB_PROP_GPU_PREINITIALIZED_WPR_REGION = NV_TRUE`), **Zero-FB sysmem heaps** (`PDB_PROP_GPU_ZERO_FB = NV_TRUE`), and **ARM64 hardware I/O-coherent sysmem queues** (`ADDR_SYSMEM`, `NV_MEMORY_CACHED`).

```text
+-----------------------------------------------------------------------------------+
| CPU-RM (Grace ARM64 Host)                                                         |
|  1. RmFetchGspRmImages -> request_firmware("nvidia/580.173.02/gsp_ga10x.bin")     |
|  2. Parse ELF64 -> verify .fwversion == "580.173.02", slice .fwsignature_gb20y,   |
|     build Radix3 sysmem PT for .fwimage (74,969,088 B)                            |
|  3. Stage GspRmBoot_GB20B (212,992 B) + GspMsgQueuesInit (528,384 B cached sysmem)|
|     + 7 LIBOS3 log buffers + 4,096 B CrashCat queue + GspFwWprMeta (256 B)        |
|  4. Poll NV_PMC_SCRATCH_RESET_PLUS_2 (0x5e0) == 0xFF                              |
|  5. Stage GspRmFmcGfwProdSigned_GB20B (212,296 B) -> pack NVDM_PAYLOAD_COT (860 B)|
+-----------------------------------------+-----------------------------------------+
                                          | MCTP/NVDM (type 0x14) via SEC2 EMEM Ch 0
                                          | (0x840ac0..0x840c04)
                                          v
+-----------------------------------------------------------------------------------+
| SEC2 RISC-V (0x840000..0x843fff)                                                  |
|  - Authenticates RSA-3072 / SHA-384 GFW-signed GSP-FMC                            |
|  - Replies NVDM_TYPE_SEC2_RESPONSE (0x15, FSP_OK=0x00) in NV_PSEC_MSGQ_* (0x840c80)|
|  - Releases GSP target mask & boots GSP-FMC on GSP RISC-V                         |
+-----------------------------------------+-----------------------------------------+
                                          v
+-----------------------------------------------------------------------------------+
| GSP RISC-V (0x110000..0x113fff, NV_FALCON2_GSP_BASE=0x111000)                     |
|  - GSP-FMC validates GspFwWprMeta (0x001FA828 WPR2) -> sets verified=0xa0a0...a0  |
|  - Releases HWCFG2_RISCV_BR_PRIV_LOCKDOWN (0x1100f4 bit 13) -> launches GSP-RM    |
|  - Links Status Queue (msgqRxLink) -> sends NV_VGPU_MSG_EVENT_GSP_INIT_DONE(0x1001)|
|  - Runtime RPC loop: CPU rings NV_PGSP_QUEUE_HEAD(0) (0x110c00) + DMB ST;         |
|    GSP raises SWGEN0 (0x110008 bit 6), CrashCat halts via WFL0 (0x110094) + _HALT |
+-----------------------------------------------------------------------------------+
```

---

## 1. Firmware Family Selection & Clean-Room Container Format

### 1.1 Chip-to-Firmware Mapping & Registry Policy

Hardware architecture and implementation IDs decoded from `NV_PMC_BOOT_42` (`0x1bba1000` on `spark`: `arch=0x01B0`, `impl=0x0B`) drive both firmware binary selection and kernel log ELF section selection:

1. **Firmware Types & Chip Families (`KO:/common/inc/nv-firmware.h:32-156`):**
   - `nv_firmware_type_t` (`lines 32-39`): `NV_FIRMWARE_TYPE_GSP = 0`, `NV_FIRMWARE_TYPE_GSP_LOG = 1`.
   - `nv_firmware_chip_family_t` (`lines 41-55`): `NV_FIRMWARE_CHIP_FAMILY_GB10X = 8`, `NV_FIRMWARE_CHIP_FAMILY_GB20X = 9`, `NV_FIRMWARE_CHIP_FAMILY_GB10Y = 11`, `NV_FIRMWARE_CHIP_FAMILY_GB20Y = 12`.
   - `nv_firmware_chip_family_to_string()` (`lines 57-78`): `NV_FIRMWARE_CHIP_FAMILY_GB20Y` -> `"gb20y"`; `NV_FIRMWARE_CHIP_FAMILY_GB20X` -> `"gb20x"`.
   - `nv_firmware_for_chip_family()` (`lines 86-144`): maps `GB10X | GB10Y | GB20Y | GB20X | GH100 | AD10X | GA10X` to `NV_FIRMWARE_FOR_NAME("gsp_ga10x")` for `NV_FIRMWARE_TYPE_GSP` (and `"gsp_log_ga10x"` for `NV_FIRMWARE_TYPE_GSP_LOG`).
   - `NV_FIRMWARE_DECLARE_GSP` (`lines 151-154`): declares `"gsp_ga10x"` and `"gsp_tu10x"`.

2. **Chip Family & Log Section Selection (`EXT:/src/nvidia/arch/nvalloc/common/inc/nv-firmware-chip-family-select.h:33-221`):**
   - `nv_firmware_get_chip_family(NvU32 gpuArch, NvU32 gpuImpl)` (`lines 33-73`): under `case GPU_ARCHITECTURE_BLACKWELL_GB2XX` (`0x01B0`, `lines 64-68`), if `gpuImpl >= GPU_IMPLEMENTATION_GB20B` (`0x0B`), returns **`NV_FIRMWARE_CHIP_FAMILY_GB20Y`** (`12`); otherwise returns `NV_FIRMWARE_CHIP_FAMILY_GB20X` (`9`).
   - `nv_firmware_get_task_log_infos()` (`lines 103-120`): defines the 7 task log ELF sections (`LOGINIT` -> `.fwlogging_init`, `LOGRM` -> `.fwlogging_rm`, `LOGINTR` -> `.fwlogging_rm`, `LOGVGPU` -> `.fwlogging_vgpu`, `LOGMNOC` -> `.fwlogging_mnoc`, `LOGDBG` -> `.fwlogging_debug`, `LOGROOT` -> `.fwlogging_start`).
   - `nv_firmware_get_kernel_log_infos()` / `nv_firmware_kernel_log_info_for_gpu()` (`lines 162-221`): the first table entry (`lines 166-169`) matches `gpuArch == GPU_ARCHITECTURE_BLACKWELL_GB2XX` and `gpuImpl >= GPU_IMPLEMENTATION_GB20B`, selecting ELF section **`".fwlogging_kernel_gb20y"`** (buffer ID `"LOGKRNL"`, prefix `"KRNL"`, `lines 151-152`).

3. **Firmware Registry Keys (`KO:/common/inc/nv-firmware-registry.h:55-83`):**

| Registry Key Constant | String Name | Bitfields / Enum Values | Default Value (`580.173.02`) | Verified Source |
|---|---|---|---|---|
| `NV_REG_STR_ENABLE_GPU_FIRMWARE` | `"EnableGpuFirmware"` | `MODE_MASK` (`0x0F`: `0`=DISABLED, `1`=ENABLED, `2`=DEFAULT); `POLICY_MASK` (`0xF0`: `0x10`=ALLOW_FALLBACK, `0x20`=DEFAULT_ON_WS_SERVER) | `0x00000012` (`18` dec = `POLICY_ALLOW_FALLBACK \| MODE_DEFAULT`) | `KO:/common/inc/nv-firmware-registry.h:55-66` |
| `NV_REG_STR_ENABLE_GPU_FIRMWARE_LOGS` | `"EnableGpuFirmwareLogs"` | `0`=DISABLE, `1`=ENABLE, `2`=ENABLE_ON_DEBUG | `2` (`ENABLE_ON_DEBUG`) | `KO:/common/inc/nv-firmware-registry.h:78-82` |

---

### 1.2 OS Firmware Loading & ELF64 Container Parser

1. **Linux `request_firmware` Flow:**
   - `rm_set_rm_firmware_requested()` (`EXT:/src/nvidia/arch/nvalloc/unix/src/osapi.c:4932-4947`): sets `nv->request_firmware = NV_TRUE` and `nv->allow_fallback_to_monolithic_rm = NV_FALSE`, clears `request_firmware` only when `rm_get_is_gsp_capable_vgpu()`, and invokes `rm_set_firmware_logs(sp, nv)`.
   - `RmInitAdapter()` (`EXT:/src/nvidia/arch/nvalloc/unix/src/osinit.c:1873-2031`): when `nv->request_firmware && !NV_IS_SOC_DISPLAY_DEVICE(nv)` (`lines 1920-1929`), calls `RmFetchGspRmImages(nv, &gspFw, &gspFwHandle, &gspFwLogHandle)` (`osinit.c:1804-1855`).
   - `RmFetchGspRmImages()` decodes `gpuArch = decodePmcBoot42Architecture(nvp->pmc_boot_42) << GPU_ARCH_SHIFT` and `gpuImpl = DRF_VAL(_PMC, _BOOT_42, _IMPLEMENTATION, nvp->pmc_boot_42)`, resolves `chipFamily = nv_firmware_get_chip_family(gpuArch, gpuImpl)`, and calls `nv_get_firmware(nv, NV_FIRMWARE_TYPE_GSP, chipFamily, &pGspFw->pBuf, &pGspFw->size)` (`osinit.c:1822-1825`) plus optional `NV_FIRMWARE_TYPE_GSP_LOG` (`lines 1837-1840`).
   - `nv_get_firmware()` (`KO:/nvidia/nv.c:4047-4069`) invokes Linux `request_firmware(&fw, nv_firmware_for_chip_family(fw_type, fw_chip_family), nvl->dev)`, returning `fw->data` and `fw->size`; `nv_put_firmware()` (`KO:/nvidia/nv.c:4071-4076`) releases it via `release_firmware(fw_handle)`.

2. **`GSP_FIRMWARE` Descriptor & ELF64 Section Constants (`EXT:/src/nvidia/generated/g_kernel_gsp_nvoc.h:254-275`):**
   - `GSP_FIRMWARE` (`lines 254-264`):
     - `const void *pBuf; NvU32 size;` — full `gsp_ga10x.bin` ELF buffer and size
     - `const void *pImageData; NvU64 imageSize;` — `.fwimage` slice inside `pBuf`
     - `const void *pSignatureData; NvU64 signatureSize;` — `.fwsignature_*` slice inside `pBuf`
     - `const void *pLogElf; NvU32 logElfSize;` — optional `gsp_log_ga10x.bin` buffer
   - Section name macros (`lines 269-274`):
     - `GSP_VERSION_SECTION_NAME = ".fwversion"`
     - `GSP_IMAGE_SECTION_NAME = ".fwimage"`
     - `GSP_LOGGING_SECTION_NAME = ".fwlogging"`
     - `GSP_SIGNATURE_SECTION_NAME_PREFIX = ".fwsignature_"`
     - `GSP_BUILD_ID_SECTION_NAME = ".note.gnu.build-id"`
     - `GSP_CC_SIGNATURE_SECTION_NAME_PREFIX = ".fwsignature_cc_"`

3. **Container Validation, Signature Matching, Radix3 & Stubbed VBIOS/FRTS:**
   - `_kgspFwContainerGetSection()` (`EXT:/src/nvidia/src/kernel/gpu/gsp/kernel_gsp.c:5078-5173`): validates `LibosElf64Header` (`elfMagicNumber = 0x464C457F`, `elfClass64 = 0x2`, `elfLittleEndian = 0x1`, `shentsize == sizeof(LibosElf64SectionHeader)`, bounds-checked `shoff`/`shnum`/`shstrndx`), then scans section headers backwards from `shnum - 1` to `0` comparing against `.shstrtab`.
   - `_kgspFwContainerVerifyVersion()` (`kernel_gsp.c:4735-4789`): extracts `.fwversion` and requires an exact NUL-terminated match against `NV_VERSION_STRING` (`"580.173.02"`).
   - `_kgspGetSectionNameForPrefix()` (`kernel_gsp.c:4796-4840`) + `kgspGetSignatureSectionNamePrefix_GB100()` (`EXT:/src/nvidia/src/kernel/gpu/gsp/arch/blackwell/kernel_gsp_gb100.c:95-108`): selects `".fwsignature_cc_"` when `PDB_PROP_CONFCOMPUTE_CC_FEATURE_ENABLED` is `NV_TRUE`, otherwise `".fwsignature_"`, and appends `nv_firmware_chip_family_to_string(nv_firmware_get_chip_family(arch, impl))`. On `GB20B` (non-CC), this resolves to **`".fwsignature_gb20y"`**.
   - `_kgspPrepareGspRmBinaryImage()` (`kernel_gsp.c:4843-4910`): verifies `.fwversion`, locates `.fwimage` and `.fwsignature_gb20y`, allocates 256-byte-aligned unprotected sysmem (`MEMDESC_FLAGS_ALLOC_IN_UNPROTECTED_MEMORY`) via `_kgspCreateSignatureMemdesc()` (`lines 4684-4728`), constructs a 3-level Radix3 page table in sysmem for `.fwimage` via `kgspCreateRadix3_IMPL()` (`lines 4913-5075`), and copies `.note.gnu.build-id` (`lines 4887-4907`).
   - `_kgspInitLibosLogDecoder()` (`kernel_gsp.c:3249-3289`): if `pGspFw->pLogElf != NULL`, verifies `.fwversion`, extracts `.fwlogging`, and calls `libosLogInit(&pKernelGsp->logDecode, ...)`.
   - **VBIOS / FWSEC / FRTS Skipped on `GB20B`:** `kgspInitRm_IMPL` (`kernel_gsp.c:4020-4065`) calls `kgspExtractVbiosFromRom_HAL`, which `GB20B` binds to stub `kgspExtractVbiosFromRom_395e98` (`EXT:/src/nvidia/generated/g_kernel_gsp_nvoc.c:1300`) returning `NV_ERR_NOT_SUPPORTED` (`kernel_gsp.c:4053-4057`), bypassing `kgspParseFwsecUcodeFromVbiosImg_IMPL` (`EXT:/src/nvidia/src/kernel/gpu/gsp/kernel_gsp_fwsec.c:1110`). Likewise `kgspGetFrtsSize_HAL` binds to `kgspGetFrtsSize_4a4dee` (`return 0;`, `g_kernel_gsp_nvoc.c:1254`, `g_kernel_gsp_nvoc.h:1781-1783`).

---

### 1.3 Clean-Room `gsp_ga10x.bin` Metadata on `spark`

Observed on `spark` at `/lib/firmware/nvidia/580.173.02/gsp_ga10x.bin` (`stat`, `sha256sum`, `readelf -h -S -W`):

- **File Size:** `75,012,080` bytes (sibling `gsp_tu10x.bin`: `30,471,256` bytes)
- **SHA-256:** `32cb7cf3e77f97e92f6e92135939ccb3ba382748144569c0dfccf3338d43d963` (`gsp_tu10x.bin`: `6f3ccbd570c7ac2a7ea910d9d87fc3d23db9ae3dfe82020ea07b17a30954495e`)
- **ELF Header:** `ELF64`, 2's complement little endian, `OS/ABI: UNIX - System V`, `Type: REL (Relocatable file)`, `Machine: RISC-V`, `Entry: 0x0`, section headers start at byte `75,010,992`, `64` B per section header, `17` sections, `.shstrtab` index `16`.

| `[Nr]` | Section Name | Type | File Offset (hex) | Size (hex) | Size (dec B) | Flags / Align | Role on `GB20B` |
|---:|---|---|---:|---:|---:|---|---|
| 0 | `(NULL)` | `NULL` | `0x000000` | `0x000000` | `0` | — | Null ELF section |
| 1 | `.fwimage` | `PROGBITS` | `0x000040` | `0x477f000` | `74,969,088` | `WA`, align `1` | GSP-RM RISC-V ELF payload mapped via Radix3 PT |
| 2 | `.note.gnu.build-id` | `NOTE` | `0x477f040` | `0x000024` | `36` | align `1` | Build ID copied by `_kgspPrepareGspRmBinaryImage` |
| 3 | `.fwversion` | `PROGBITS` | `0x477f064` | `0x00000b` | `11` | align `1` | `"580.173.02\0"` checked by `_kgspFwContainerVerifyVersion` |
| 4 | `.fwsignature_gb20y` | `PROGBITS` | `0x477f06f` | `0x001000` | `4,096` | align `1` | **Selected on `GB20B`** (`NV_FIRMWARE_CHIP_FAMILY_GB20Y`) |
| 5 | `.fwsignature_cc_gb20x` | `PROGBITS` | `0x478006f` | `0x001000` | `4,096` | align `1` | CC sig for `GB20X` (note: **no** `.fwsignature_cc_gb20y` in file) |
| 6 | `.fwsignature_gb20x` | `PROGBITS` | `0x478106f` | `0x001000` | `4,096` | align `1` | Discrete Blackwell (`GB202`+) signature |
| 7 | `.fwsignature_cc_gb10x` | `PROGBITS` | `0x478206f` | `0x001000` | `4,096` | align `1` | CC sig for `GB10X` |
| 8 | `.fwsignature_gb10y` | `PROGBITS` | `0x478306f` | `0x001000` | `4,096` | align `1` | `GB10B` (`GB10Y`) signature |
| 9 | `.fwsignature_gb10x` | `PROGBITS` | `0x478406f` | `0x001000` | `4,096` | align `1` | `GB100` (`GB10X`) signature |
| 10 | `.fwsignature_cc_gh100` | `PROGBITS` | `0x478506f` | `0x001000` | `4,096` | align `1` | Hopper CC signature |
| 11 | `.fwsignature_gh100` | `PROGBITS` | `0x478606f` | `0x001000` | `4,096` | align `1` | Hopper signature |
| 12 | `.fwsignature_ad10x` | `PROGBITS` | `0x478706f` | `0x001000` | `4,096` | align `1` | Ada signature |
| 13 | `.fwsignature_ga10x` | `PROGBITS` | `0x478806f` | `0x001000` | `4,096` | align `1` | Ampere signature |
| 14 | `.symtab` | `SYMTAB` | `0x4789070` | `0x000060` | `96` | Lk `15`, Inf `1`, ES `24`, Al `8` | ELF symbol table |
| 15 | `.strtab` | `STRTAB` | `0x47890d0` | `0x0001d2` | `466` | align `1` | Symbol string table |
| 16 | `.shstrtab` | `STRTAB` | `0x47892a2` | `0x000109` | `265` | align `1` | Section name string table |

---

### 1.4 `GB20B` Bindata Archive Metadata

Small bootstrap images and descriptors compiled into `nvidia` (`nv-kernel.o_binary`) use `BINDATA_ARCHIVE` (`EXT:/src/nvidia/inc/kernel/core/bin_data.h:145-160`) and `BINDATA_STORAGE_PVT` (`EXT:/src/nvidia/src/kernel/core/bin_data_pvt.h:55-65`), where `bCompressed == NV_TRUE` entries are gzip-inflated at runtime by `bindataAcquire` / `utilGzAllocate` (`EXT:/src/nvidia/src/kernel/core/bin_data.c:91-100`).

Each `RM_RISCV_UCODE_DESC` (`EXT:/src/nvidia/arch/nvalloc/common/inc/rmRiscvUcode.h:36-87`) comprises `21` `NvU32` fields (`84` bytes uncompressed): `version`, `bootloaderOffset/Size`, `bootloaderParamOffset/Size`, `riscvElfOffset/Size`, `appVersion`, `manifestOffset/Size`, `monitorDataOffset/Size`, `monitorCodeOffset/Size`, `bIsMonitorEnabled`, `swbromCodeOffset/Size`, `swbromDataOffset/Size`, `fbReservedSize`, and `bSignedAsCode`.

| Archive Symbol & Source Citation | `entryNum` | `BINDATA_LABEL` | Build Source Label (`FILE NAME`) | `actualSize` (B) | `compressedSize` (B) | `bCompressed` | Role |
|---|---:|---|---|---:|---:|:---:|---|
| `kgspGetBinArchiveGspRmBoot_GB20B` (`EXT:/src/nvidia/generated/g_bindata_kgspGetBinArchiveGspRmBoot_GB20B.c:13358-26815`; `26,823` lines total; `BINDATA_STORAGE_PVT` at `13358,13392,26736,26770`, `BINDATA_ARCHIVE` `entryNum=4` at `26789-26799`) | 4 | `BINDATA_LABEL_UCODE_IMAGE_DBG` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_dbg_image.bin` | `212,992` | `212,992` | `NV_FALSE` | GSP-RM Boot FMC image (debug) |
| (same) | 4 | `BINDATA_LABEL_UCODE_DESC_DBG` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_dbg_desc.bin` | `84` | `28` | `NV_TRUE` | `RM_RISCV_UCODE_DESC` (debug) |
| (same) | 4 | `BINDATA_LABEL_UCODE_IMAGE_PROD` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_prd_image.bin` | `212,992` | `212,992` | `NV_FALSE` | GSP-RM Boot FMC image (prod) |
| (same) | 4 | `BINDATA_LABEL_UCODE_DESC_PROD` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_prd_desc.bin` | `84` | `28` | `NV_TRUE` | `RM_RISCV_UCODE_DESC` (prod) |
| `kgspGetBinArchiveGspRmFmcGfwDebugSigned_GB20B` (`EXT:/src/nvidia/generated/g_bindata_kgspGetBinArchiveGspRmFmcGfwDebugSigned_GB20B.c:13315-13507`; `13,515` lines total; `BINDATA_STORAGE_PVT` at `13315,13350,13406,13462`, `BINDATA_ARCHIVE` at `13481-13491`) | 4 | `BINDATA_LABEL_UCODE_IMAGE` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_dbg_gfw_image.bin` | `212,296` | `212,296` | `NV_FALSE` | SEC2-COT GFW-signed FMC (debug) |
| (same) | 4 | `BINDATA_LABEL_UCODE_HASH` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_dbg_gfw_hash.bin` | `48` | `48` | `NV_FALSE` | SHA-384 digest |
| (same) | 4 | `BINDATA_LABEL_UCODE_SIG` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_dbg_gfw_sig.bin` | `384` | `384` | `NV_FALSE` | RSA-3072 signature |
| (same) | 4 | `BINDATA_LABEL_UCODE_PKEY` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_dbg_gfw_pub_key.bin` | `384` | `384` | `NV_FALSE` | RSA-3072 public key |
| `kgspGetBinArchiveGspRmFmcGfwProdSigned_GB20B` (`EXT:/src/nvidia/generated/g_bindata_kgspGetBinArchiveGspRmFmcGfwProdSigned_GB20B.c:13315-13507`; `13,515` lines total; `BINDATA_STORAGE_PVT` at `13315,13350,13406,13462`, `BINDATA_ARCHIVE` at `13481-13491`) | 4 | `BINDATA_LABEL_UCODE_IMAGE` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_prd_gfw_image.bin` | `212,296` | `212,296` | `NV_FALSE` | SEC2-COT GFW-signed FMC (prod) |
| (same) | 4 | `BINDATA_LABEL_UCODE_HASH` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_prd_gfw_hash.bin` | `48` | `48` | `NV_FALSE` | SHA-384 digest |
| (same) | 4 | `BINDATA_LABEL_UCODE_SIG` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_prd_gfw_sig.bin` | `384` | `384` | `NV_FALSE` | RSA-3072 signature |
| (same) | 4 | `BINDATA_LABEL_UCODE_PKEY` | `kernel/inc/gspcc/bin/g_gsp_gb20b_dyn_prd_gfw_pub_key.bin` | `384` | `384` | `NV_FALSE` | RSA-3072 public key |
| `kgspGetBinArchiveConcatenatedFMC_GB202` (`EXT:/src/nvidia/generated/g_bindata_kgspGetBinArchiveConcatenatedFMC_GB202.c:33070-33112`; `33,120` lines total; `BINDATA_STORAGE_PVT` at `33070`, `BINDATA_ARCHIVE` at `33089-33096`) | 1 | `BINDATA_LABEL_UCODE_IMAGE_PROD` | `kernel/inc/gspcc/bin/g_gsp_gb20x_dyn_spdm_concatenated_fmc_prod_image.bin` | `528,384` | `528,384` | `NV_FALSE` | CC-only fallback FMC (unused on non-CC Spark) |
| `kgspGetBinArchiveConcatenatedFMCDesc_GB202` (`EXT:/src/nvidia/generated/g_bindata_kgspGetBinArchiveConcatenatedFMCDesc_GB202.c:48-98`; `98` lines total; `BINDATA_STORAGE_PVT` at `48`, `BINDATA_ARCHIVE` at `67-74`) | 1 | `BINDATA_LABEL_UCODE_DESC_PROD` | `kernel/inc/gspcc/bin/g_gsp_gb20x_dyn_spdm_prd_desc.bin` | `84` | `28` | `NV_TRUE` | CC-only fallback `RM_RISCV_UCODE_DESC` (unused on non-CC Spark) |

---

## 2. SEC2 Chain-of-Trust (COT), SPDM, ConfCompute, Pre-initialized WPR2 & `GB20B` Boot Sequence

### 2.1 `KernelSec2` (`GB20B`) NVOC Bindings & EMEM Channel 0

On `GB20B` (`HalVarIdx 74`), `KernelSec2` (`EXT:/src/nvidia/generated/g_kernel_sec2_nvoc.c:446-972`) composes `GB20B` handlers with inherited `GB10B` packet transport and `GA102` Falcon setup:

- **Properties (`g_kernel_sec2_nvoc.c:447-485`):**
  - `PDB_PROP_KSEC2_BOOT_GSPFMC = NV_TRUE` (`lines 447-450`, shared with `GB10B | GB20B | GB20C`)
  - `PDB_PROP_KSEC2_IS_MISSING = NV_FALSE` (`line 459`)
  - `PDB_PROP_KSEC2_RM_BOOT_GSP = NV_FALSE` (`lines 462-464`, `GB20B | GB20C` — SEC2 boots GSP, not CPU-RM; `PDB_PROP_KSEC2_GSP_MODE_GSPRM` is dynamically set to `NV_TRUE` in `kgspPrepareForBootstrap_GH100` at `EXT:/src/nvidia/src/kernel/gpu/gsp/arch/hopper/kernel_gsp_gh100.c:805`)
  - `cotPayloadSignatureSize = 384` (`line 473`), `cotPayloadPublicKeySize = 384` (`line 476`), `cotPayloadVersion = 2` (`lines 483-485`, `GB20B | GB20C`; `GB10B` uses version `1`).
- **NVOC Method Bindings (`g_kernel_sec2_nvoc.c:541-954`):**
  - `ksec2ConfigureFalcon` -> `ksec2ConfigureFalcon_GA102` (`lines 541-544`)
  - `ksec2ResetHw` -> `ksec2ResetHw_5baef9` stub (`lines 559-563`); `ksec2StateDestroy` -> `ksec2StateDestroy_IMPL` (`lines 591-594`)
  - `ksec2SetupGspImages` -> `ksec2SetupGspImages_GB20B` (`lines 679-681`)
  - `ksec2PrepareBootCommands` -> `ksec2PrepareBootCommands_GB20B` (`lines 694-696`)
  - `ksec2SafeToSendBootCommands` -> `ksec2SafeToSendBootCommands_GB20B` (`lines 709-711`)
  - `ksec2SendBootCommands` -> `ksec2SendBootCommands_GB20B` (`lines 724-726`)
  - `ksec2PrepareAndSendBootCommands` -> `ksec2PrepareAndSendBootCommands_GB20B` (`lines 738-740`)
  - **Inherited `GB10B` packet & target-mask helpers (`g_kernel_sec2_nvoc.c:750-783,800-822`, implemented in `EXT:/src/nvidia/src/kernel/gpu/sec2/arch/blackwell/kernel_sec2_gb10b.c`):** `ksec2CanSendPacket_GB10B`, `ksec2GetMaxSendPacketSize_GB10B`, `ksec2CreateNvdmHeader_GB10B`, `ksec2SendPacket_GB10B`, `ksec2WaitForGspTargetMaskReleased_GB10B`.
  - **`GB20B` protocol/response helpers (`g_kernel_sec2_nvoc.c:785-798,824-954`, implemented in `EXT:/src/nvidia/src/kernel/gpu/sec2/arch/blackwell/kernel_sec2_gb20b.c`):** `ksec2CreateMctpHeader_GB20B`, `ksec2ReadPacket_GB20B`, `ksec2IsResponseAvailable_GB20B`, `ksec2GspFmcIsEnforced_GB20B`, `ksec2WaitForSecureBoot_GB20B`, `ksec2GetMaxRecvPacketSize_GB20B`, `ksec2NvdmToSeid_GB20B`, `ksec2GetPacketInfo_GB20B`, `ksec2ValidateMctpPayloadHeader_GB20B`, `ksec2ProcessNvdmMessage_GB20B`, `ksec2ProcessCommandResponse_GB20B`, `ksec2DumpDebugState_GB20B`, `ksec2ErrorCode2NvStatusMap_GB20B`.
- **EMEM Channel 0 (`EXT:/src/nvidia/arch/nvalloc/common/inc/sec2/sec2_emem_channels.h:34-37`):** `SEC2_EMEM_CHANNEL_RM = 0x0`, `SEC2_EMEM_CHANNEL_RM_SIZE = 1024` bytes, accessed via `NV_PSEC_EMEMC(0)` (`0x00840ac0`) and `NV_PSEC_EMEMD(0)` (`0x00840ac4`).

---

### 2.2 MCTP / NVDM Framing & `NVDM_PAYLOAD_COT` v2

SEC2 COT messages use MCTP-over-EMEM framing (`EXT:/src/nvidia/src/kernel/gpu/sec2/kernel_sec2.c:50-52,282-522`, `EXT:/src/nvidia/arch/nvalloc/common/inc/sec2/sec2_mctp_format.h:34-55`, `EXT:/src/nvidia/arch/nvalloc/common/inc/sec2/sec2_nvdm_format.h:36-51`, `EXT:/src/nvidia/arch/nvalloc/common/inc/sec2/nvdm_payload_cmd_response.h:35-42`):

1. **`HEADER_DWORD_MCTP` (`DWORD 0`, every packet)** — built by `ksec2CreateMctpHeader_GB20B` (`kernel_sec2_gb20b.c:206-220`):
   - Bits `3:0`: `VERSION`; Bits `7:4`: `RSVD`; Bits `15:8`: `DEID`
   - Bits `23:16`: `SEID` (`ksec2NvdmToSeid_GB20B`, `lines 170-191`: `NVDM_TYPE_INFOROM` `0x17` -> `1`; `NVDM_TYPE_HULK` / `default` (including `NVDM_TYPE_COT`) -> `0`)
   - Bits `26:24`: `TAG`; Bit `27`: `TO`; Bits `29:28`: `SEQ` (`(++seq) % 4` for multi-packet transfers); Bit `30`: `EOM`; Bit `31`: `SOM`.
2. **`HEADER_DWORD_NVDM` (`DWORD 1`, first/single packet only)** — built by `ksec2CreateNvdmHeader_GB10B` (`kernel_sec2_gb10b.c:391-401`):
   - Bits `6:0`: `MCTP_MSG_HEADER_TYPE = 0x7e` (`_VENDOR_PCI`); Bit `7`: `IC`
   - Bits `23:8`: `MCTP_MSG_HEADER_VENDOR_ID = 0x10de` (`_NV`)
   - Bits `31:24`: `MCTP_MSG_HEADER_NVDM_TYPE` (`NVDM_TYPE_COT = 0x14`, `NVDM_TYPE_SEC2_RESPONSE = 0x15`, `NVDM_TYPE_SMBPBI = 0x18`).
3. **Send & Receive Mechanics:**
   - **Send (`ksec2SendPacket_GB10B`, `kernel_sec2_gb10b.c:700-733`):** polls `ksec2CanSendPacket_GB10B` (`NV_PSEC_QUEUE_HEAD(0) == NV_PSEC_QUEUE_TAIL(0)`), configures `NV_PSEC_EMEMC(0)` (`OFFS=0`, `BLK=0`, `AINCW=1`), streams `DWORD`s to `NV_PSEC_EMEMD(0)` (4-byte padded), writes `NV_PSEC_QUEUE_TAIL(0) = paddedSize - 4`, and writes `NV_PSEC_QUEUE_HEAD(0) = 0` (head write triggers the SEC2 interrupt).
   - **Receive (`ksec2ReadPacket_GB20B` / `ksec2ProcessNvdmMessage_GB20B` / `ksec2ProcessCommandResponse_GB20B`, `kernel_sec2_gb20b.c:235-538`):** polls `NV_PSEC_MSGQ_HEAD(0) != NV_PSEC_MSGQ_TAIL(0)`, computes `packetSize = (msgqTail - msgqHead) + 4`, reads `NV_PSEC_EMEMD(0)` with `AINCR=1`, ACKs via `NV_PSEC_MSGQ_TAIL(0) = msgqHead`, validates `TYPE == 0x7e` and `VENDOR_ID == 0x10de`, decodes `NVDM_PAYLOAD_COMMAND_RESPONSE` (`#pragma pack(1)`: `{ NvU32 taskId; NvU32 commandNvdmType; NvU32 errorCode; }`), and maps `FSP_OK` (`0x00`) -> `NV_OK` via `ksec2ErrorCode2NvStatusMap_GB20B` (`lines 1114-1136`).

4. **`NVDM_PAYLOAD_COT` Layout (`#pragma pack(1)`, `860` bytes = `0x35C` B)** (`EXT:/src/nvidia/inc/kernel/gpu/fsp/kern_fsp_cot_payload.h:36-56`):

| Byte Offset | Type | Field | `GB20B` Value & Source Semantics |
|---:|---|---|---|
| `0x000` | `NvU16` | `version` | `2` (`cotPayloadVersion = 2` in `g_kernel_sec2_nvoc.c:483-485`) |
| `0x002` | `NvU16` | `size` | `860` (`sizeof(NVDM_PAYLOAD_COT)`) |
| `0x004` | `NvU64` | `gspFmcSysmemOffset` | GPU PA of `pGspFmcMemdesc` (`212,296` B GFW-signed FMC in unprotected cached sysmem) |
| `0x00C` | `NvU64` | `frtsSysmemOffset` | `0` |
| `0x014` | `NvU32` | `frtsSysmemSize` | `0` |
| `0x018` | `NvU64` | `frtsVidmemOffset` | `0` (`ksec2PrepareBootCommands_GB20B`) |
| `0x020` | `NvU32` | `frtsVidmemSize` | `0` (`ksec2PrepareBootCommands_GB20B`) |
| `0x024` | `NvU32[12]` | `hash384[12]` | `48` B SHA-384 digest from `BINDATA_LABEL_UCODE_HASH` |
| `0x054` | `NvU32[96]` | `publicKey[96]` | `384` B RSA-3072 public key from `BINDATA_LABEL_UCODE_PKEY` |
| `0x1D4` | `NvU32[96]` | `signature[96]` | `384` B RSA-3072 signature from `BINDATA_LABEL_UCODE_SIG` |
| `0x354` | `NvU64` | `gspBootArgsSysmemOffset` | GPU PA of `pGspFmcArgumentsDescriptor` (`GSP_FMC_BOOT_PARAMS`) |

Because `8` bytes (MCTP + NVDM headers) + `860` bytes (`NVDM_PAYLOAD_COT`) = `868` bytes <= `1024` B (`SEC2_EMEM_CHANNEL_RM_SIZE`), the entire COT command fits in a single EMEM packet.

5. **COT Boot Gates (`kernel_sec2_gb20b.c:553-1111`):**
   - `ksec2WaitForSecureBoot_GB20B` (`lines 553-575`): polls `NV_PMC_SCRATCH_RESET_PLUS_2` (`0x000005e0`) `== 0xFF` with a 4-second `GPU_TIMEOUT_FLAGS_OSTIMER` timeout, ensuring pre-OS/GFW secure boot finished before CPU-RM submits COT.
   - `ksec2SafeToSendBootCommands_GB20B` (`lines 893-937`): requires `IS_SILICON(pGpu)`, `!PDB_PROP_KSEC2_IS_MISSING`, and `ksec2GspFmcIsEnforced_GB20B` (`return NV_TRUE;` at `line 876` — SEC2 COT cannot be bypassed on silicon).
   - `ksec2PrepareBootCommands_GB20B` (`lines 953-1019`) calls `ksec2SetupGspImages_GB20B` (`lines 730-827`), selecting `GspRmFmcGfwProdSigned_GB20B` (or `DebugSigned_GB20B` when `NV_FUSE_OPT_SECURE_GSP_DEBUG_DIS` permits), staging the `212,296` B FMC image in unprotected cached sysmem, and populating `NVDM_PAYLOAD_COT`.
   - `ksec2SendBootCommands_GB20B` (`lines 1034-1084`) transmits `NVDM_TYPE_COT` (`0x14`) via `ksec2SendAndReadMessage` and validates SEC2's `NVDM_TYPE_SEC2_RESPONSE` (`0x15`).

---

### 2.3 `Spdm`, `ConfidentialCompute` & `KernelGsplite0` on `GB20B`

1. **`Spdm` & `ConfidentialCompute` Compile-Time Presence vs Runtime Disablement:**
   - `gpuChildrenPresent_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:82-83`) instantiates both `Spdm` and `ConfidentialCompute`.
   - `EXT:/src/nvidia/generated/g_gpu_nvoc.c:429-431` sets `PDB_PROP_GPU_CC_FEATURE_CAPABLE = NV_TRUE` and binds `gpuIsCCEnabledInHw` -> `gpuIsCCEnabledInHw_GB100` (`g_gpu_nvoc.c:2186`).
   - `EXT:/src/nvidia/generated/g_spdm_nvoc.c:279-425` binds all SPDM HALs to `*_GH100` (`spdmDeviceInit_GH100`, `spdmCheckConnection_GH100`, `spdmMessageProcess_GH100`) and `EXT:/src/nvidia/src/kernel/gpu/spdm/arch/blackwell/spdm_certs_gb100.c:36` (`NV_GB100_SPDM_REQUESTER_CERT_COUNT = 3`), backed by `KO:/nvidia/libspdm_*.c` (14 files) and `EXT:/src/nvidia/src/libraries/libspdm/nvidia/nvspdm_cryptlib_extensions.h` (mirrored at `KO:/nvidia/nvspdm_cryptlib_extensions.h`).
   - `EXT:/src/nvidia/generated/g_conf_compute_nvoc.c:337-480` binds `confCompute*_GB100` / `*_GH100` HALs (`EXT:/src/nvidia/src/kernel/gpu/conf_compute/arch/blackwell/conf_compute_gb100.c`, `EXT:/src/nvidia/src/kernel/gpu/conf_compute/arch/blackwell/conf_compute_keystore_gb100.c`, `confComputeIsSpdmEnabled_88bc07`).
   - **Why both are disabled on Spark:** `confComputeConstructEngine_IMPL()` (`EXT:/src/nvidia/src/kernel/gpu/conf_compute/conf_compute.c:75-208`) enables `PDB_PROP_CONFCOMPUTE_ENABLED` only if `gpuIsCCEnabledInHw_GB100` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb100.c:1083-1090`, checking `NV_PMC_SCRATCH_RESET_2(4)` = `0x00000590` bit 0 `_MODE_ENABLED`), `gpuIsProtectedPcieEnabledInHw_HAL` / `gpuIsMultiGpuNvleEnabledInHw_HAL` (`conf_compute.c:104,119`), or the `NV_REG_STR_RM_CONFIDENTIAL_COMPUTE` regkey (`conf_compute.c:237,257`) is active. Without those straps/regkeys and with `bOsCCEnabled == NV_FALSE`, `PDB_PROP_CONFCOMPUTE_ENABLED`, `PDB_PROP_CONFCOMPUTE_CC_FEATURE_ENABLED` (`line 178`), and `PDB_PROP_SPDM_ENABLED` (`lines 264-300`) all remain **`NV_FALSE`**.
   - **Boot Consequences of CC/SPDM Disabled on `GB20B`:**
     1. `kgspGetSignatureSectionNamePrefix_GB100` (`kernel_gsp_gb100.c:101-107`) chooses `".fwsignature_"` -> `".fwsignature_gb20y"` (note also that `gsp_ga10x.bin` does not even contain a `.fwsignature_cc_gb20y` section).
     2. `kgspGetGspRmBootUcodeStorage_GB100` (`kernel_gsp_gb100.c:123-149`) bypasses `ConcatenatedFMC_GB202` and delegates to `kgspGetGspRmBootUcodeStorage_GA102` -> `GspRmBoot_GB20B`.
     3. `kgspConfigureFalcon_GA102` (`EXT:/src/nvidia/src/kernel/gpu/gsp/arch/ampere/kernel_gsp_ga102.c:71-78`) enables CrashCat sysmem monitoring (`bEnable = NV_TRUE`), which CC disables.
     4. `kgspInitRm_IMPL` (`kernel_gsp.c:4167-4184`) pre-queues async init RPCs (`GSP_SET_SYSTEM_INFO`, `SET_REGISTRY`) before bootstrap, and `kgspBootstrap_GH100` (`kernel_gsp_gh100.c:919-923`) skips `_kgspEstablishSpdmSession()`.
     5. *Source discrepancy note:* `_ksec2GetGspUcodeArchive()` in `kernel_sec2_gb20b.c:578-615` includes a CC branch calling `kgspGetBinArchiveGspRmCcFmcGfwProdSigned_HAL`, whereas `kernel_sec2_gb10b.c:216-238` omits it; CC boot on `GB20B` is unexercised on Spark.

2. **`KernelGsplite0` Status:**
   - `gpuChildrenPresent_GB20B` (`kern_gpu_gb20b.c:85`) lists `GPU_CHILD_PRESENT(KernelGsplite, 1)`, and `kgspliteConstructEngine_IMPL()` (`EXT:/src/nvidia/src/kernel/gpu/gsplite/kernel_gsplite.c:39-105`; NVOC vtable `kgspliteConstructEngine_IMPL` / `kgspliteStateInitUnlocked_IMPL` at `EXT:/src/nvidia/generated/g_kernel_gsplite_nvoc.c:84-112`) unconditionally sets **`PDB_PROP_KGSPLITE_IS_MISSING = NV_TRUE`** (`line 45`), clearing it only if regkey `NV_REG_STR_RM_GSPLITE_ENABLE_MASK` sets `NVBIT(pKernelGsplite->PublicId)` (`lines 85-98`). It inherits `OBJENGSTATE` with no state-load or RPC methods, acting as a regkey-gated stub for Blackwell `GSPLITE` MMU fault clients (`NV_PFAULT_CLIENT_HUB_GSPLITE*`, `EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb10b.c:80-87`).

---

### 2.4 `KernelGsp` NVOC Bindings, Pre-initialized WPR2 (`GspFwWprMeta`) & `GSP_FMC_BOOT_PARAMS`

1. **Key `KernelGsp` NVOC Bindings for `GB20B` (`HalVarIdx 74`, `EXT:/src/nvidia/generated/g_kernel_gsp_nvoc.c`):**
   - Properties: `bPartitionedFmc = NV_TRUE` (`lines 449-451`), `fwHeapParamBaseSize = 14 << 20` (`14 MiB`, `lines 476-478`), `ememPort = 6` (`lines 499-501`).
   - Core HALs: `kgspConfigureFalcon` -> `_GA102` (`line 580`), `kgspIsDebugModeEnabled` -> `_GA100` (`line 601`, reads `NV_FUSE_OPT_SECURE_GSP_DEBUG_DIS`), `kgspAllocBootArgs`/`kgspFreeBootArgs` -> `*_GH100` (`lines 622, 643`), `kgspSetCmdQueueHead` -> `_TU102` (`line 677`), `kgspPrepareForBootstrap`/`kgspBootstrap`/`kgspTeardown` -> `*_GH100` (`lines 698, 719, 740`).
   - Storage & WPR: `kgspGetGspRmBootUcodeStorage` -> `_GB100` (`line 769`), `kgspGetBinArchiveGspRmBoot` -> `_GB20B` (`line 794`), `kgspGetBinArchiveGspRmFmcGfw{Debug,Prod}Signed` -> `*_GB20B` (`lines 895, 930`), `kgspPopulateWprMeta` -> `_GB10B` (`line 989`), `kgspGetNonWprHeapSize` -> `_ad951d` (`2,293,760` B = `2.1875 MiB`, `line 1010`, `EXT:/src/nvidia/generated/g_kernel_gsp_nvoc.h:1677-1679`), `kgspResetHw` -> `_GB100` (`line 1091`), `kgspIsWpr2Up` -> `_GH100` (`line 1239`, delegates to `_TU102`), `kgspGetFrtsSize` -> `_4a4dee` (`0`, `line 1254`), `kgspGetPrescrubbedTopFbSize` -> `_604eb7` (`line 1279`), `kgspExtractVbiosFromRom` -> `_395e98` (`NV_ERR_NOT_SUPPORTED`, `line 1300`), `kgspWaitForGfwBootOk` -> `_ac1694` (`return NV_OK`, `line 1513`, because `GB20B` waits in `ksec2WaitForSecureBoot_GB20B`), `kgspGetSignatureSectionNamePrefix` -> `_GB100` (`line 1811`), `kgspGetCrashcatSysmemBufferSize` -> `_b845ef` (`4096` B, `line 1861`), `kgspGetLogCount` -> `_520858` (`7`, `line 1605`), `kgspHasLibosKernelLogging` -> `_e661f0` (`NV_TRUE`, `line 1953`).
   - *Negative control (`kernel_gsp_gb20b.c` absent):* `EXT:/src/nvidia/src/kernel/gpu/gsp/arch/blackwell/` contains only `kernel_gsp_ecc_gb100.c`, `kernel_gsp_gb100.c`, `kernel_gsp_gb10b.c`, and `kernel_gsp_gb202.c` — **`kernel_gsp_gb20b.c` does not exist**; `GB20B` relies on `GB10B`/`GB100`/`GH100`/`GA102`/`GA100`/`TU102` HALs plus generated `g_bindata_*_GB20B.c` archives.

2. **`PDB_PROP_GPU_PREINITIALIZED_WPR_REGION` & `GspFwWprMeta` (`256` bytes):**
   - `g_gpu_nvoc.c:135-138,157-161,191-195,214-218` sets `PDB_PROP_GPU_KEEP_WPR_ACROSS_GC6_SUPPORTED = NV_TRUE`, `PDB_PROP_GPU_ATS_SUPPORTED = NV_TRUE`, `PDB_PROP_GPU_PREINITIALIZED_WPR_REGION = NV_TRUE`, and `PDB_PROP_GPU_ZERO_FB = NV_TRUE`.
   - `_kgspBootGspRm()` (`kernel_gsp.c:3911-3917`) checks `if (kgspIsWpr2Up_HAL(...) && (!pGpu->getProperty(pGpu, PDB_PROP_GPU_PREINITIALIZED_WPR_REGION)))`. Because `PREINITIALIZED_WPR_REGION == NV_TRUE`, CPU-RM does **not** abort when `NV_PFB_PRI_MMU_WPR2_ADDR_HI` (`0x001FA828`) is already non-zero from pre-OS/UEFI setup.
   - `GspFwWprMeta` (`EXT:/src/nvidia/arch/nvalloc/common/inc/gsp/gsp_fw_wpr_meta.h:60-213`, compile-time asserted `ct_assert(sizeof(*pWprMeta) == 256)` at `kernel_gsp_gh100.c:305`), populated by `kgspPopulateWprMeta_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/gsp/arch/blackwell/kernel_gsp_gb10b.c:62-89`) + `_GH100`:

| Offset | Type | Field | `GB20B` Value / Semantics |
|---:|---|---|---|
| `0x00` | `NvU64` | `magic` | `0xdc3aae21371a60b3ULL` (`GSP_FW_WPR_META_MAGIC`) |
| `0x08` | `NvU64` | `revision` | `1` (`GSP_FW_WPR_META_REVISION`) |
| `0x10` | `NvU64` | `sysmemAddrOfRadix3Elf` | GPU PA of `pGspUCodeRadix3Descriptor` (`.fwimage` Radix3 PT) |
| `0x18` | `NvU64` | `sizeOfRadix3Elf` | `pGspFw->imageSize` (`74,969,088` B) |
| `0x20` | `NvU64` | `sysmemAddrOfBootloader` | GPU PA of `pGspRmBootUcodeMemdesc` (`212,992` B `GspRmBoot_GB20B`) |
| `0x28` | `NvU64` | `sizeOfBootloader` | `212,992` B (`gspRmBootUcodeSize`) |
| `0x30` | `NvU64` | `bootloaderCodeOffset` | `pRiscvDesc->monitorCodeOffset` |
| `0x38` | `NvU64` | `bootloaderDataOffset` | `pRiscvDesc->monitorDataOffset` |
| `0x40` | `NvU64` | `bootloaderManifestOffset` | `pRiscvDesc->manifestOffset` |
| `0x48` | `NvU64` | `sysmemAddrOfSignature` | GPU PA of `pSignatureMemdesc` (`.fwsignature_gb20y`; union w/ `u32 gspFwHeapFreeListWprOffset` on S/R) |
| `0x50` | `NvU64` | `sizeOfSignature` | `4,096` B (`memdescGetSize(pSignatureMemdesc)`) |
| `0x58` | `NvU64` | `gspFwRsvdStart` | `0` (filled by ACR/GSP-FMC) |
| `0x60` | `NvU64` | `nonWprHeapOffset` | `0` |
| `0x68` | `NvU64` | `nonWprHeapSize` | **`0`** (`kernel_gsp_gb10b.c:86`; iGPU sysmem heap replaces non-WPR heap) |
| `0x70` | `NvU64` | `gspFwWprStart` | `0` (filled by ACR) |
| `0x78` | `NvU64` | `gspFwHeapOffset` | `0` (filled by ACR) |
| `0x80` | `NvU64` | `gspFwHeapSize` | `kgspGetFwHeapSize(pGpu, pKernelGsp, 0, 0)` |
| `0x88` | `NvU64` | `gspFwOffset` | `0` (filled by ACR) |
| `0x90` | `NvU64` | `bootBinOffset` | `0` (filled by ACR) |
| `0x98` | `NvU64` | `frtsOffset` | `0` |
| `0xA0` | `NvU64` | `frtsSize` | **`0`** (`kgspGetFrtsSize_4a4dee`) |
| `0xA8` | `NvU64` | `gspFwWprEnd` | `0` (filled by ACR) |
| `0xB0` | `NvU64` | `fbSize` | `0` (Zero-FB iGPU; populated/used by FMC) |
| `0xB8` | `NvU64` | `vgaWorkspaceOffset` | `0` |
| `0xC0` | `NvU64` | `vgaWorkspaceSize` | **`0`** (`kernel_gsp_gb10b.c:78`; no VGA workspace on iGPU) |
| `0xC8` | `NvU64` | `bootCount` | `0` |
| `0xD0` | `NvU32[4]` | `partitionRpcPadding[4]` | `0` (union w/ `partitionRpcAddr/Offsets`) |
| `0xE0` | `NvU64` | `sysmemAddrOfCrashReportQueue` | GPU PA of `4,096` B CrashCat sysmem queue (`kcrashcatEngineGetQueueMemDesc`) |
| `0xE8` | `NvU32` | `sizeOfCrashReportQueue` | `4,096` B (union w/ `elfCodeSize`) |
| `0xEC` | `NvU32` | `lsUcodeVersionPadding[1]` | `0` (union w/ `lsUcodeVersion`) |
| `0xF0` | `NvU8` | `gspFwHeapVfPartitionCount` | `0` (unless vGPU offload) |
| `0xF1` | `NvU8` | `flags` | `GSP_FW_FLAGS_*` (e.g., `BIT(4)` `SCAN_RECOVERY_MARGIN` on retry) |
| `0xF2` | `NvU8[2]` | `padding[2]` | `0` |
| `0xF4` | `NvU32` | `pmuReservedSize` | **`0`** (`kernel_gsp_gb10b.c:80`; no PMU reserved memory on `GB10B`/`GB20B`) |
| `0xF8` | `NvU64` | `verified` | `0` -> set to **`0xa0a0a0a0a0a0a0a0ULL`** (`GSP_FW_WPR_META_VERIFIED`) by Booter/ACR |

3. **`GSP_FMC_BOOT_PARAMS` (`EXT:/src/nvidia/arch/nvalloc/common/inc/gsp/gspifpub.h:47-120`):**
   Populated in `pKernelGsp->pGspFmcArgumentsCached` (sysmem) by `kgspSetupGspFmcArgs_GH100` (`kernel_gsp_gh100.c:411-486`):
   - `initParams.regkeys`: `pCC->gspProxyRegkeys | knvlinkGetGSPProxyRegkeys(...)`
   - `bootGspRmParams`: `target = GSP_DMA_TARGET_COHERENT_SYSTEM` (`1`), `gspRmDescOffset = PA(pWprMetaDescriptor)`, `gspRmDescSize = 256`, `bIsGspRmBoot = NV_TRUE`
   - `gspRmParams`: `target = GSP_DMA_TARGET_COHERENT_SYSTEM`, `bootArgsOffset = PA(pLibosInitArgumentsDescriptor)`
   - `gspSpdmParams`: populated only if `PDB_PROP_SPDM_ENABLED` (skipped on default Spark)
   - `gspRmMemParams`: `flushSysmemAddrValLo/Hi` (`0` unless `PDB_PROP_CONFCOMPUTE_WAR_5107790_SYSMEM_FLUSH_ADDR`).

---

### 2.5 Complete `GB20B` SEC2 & GSP BAR0 MMIO Register Map

| Register Macro | BAR0 Offset | Fields / Role | Verified Source |
|---|---:|---|---|
| `NV_PMC_SCRATCH_RESET_2(4)` (`_CC`) | `0x00000590` | `0x580 + 4*4`; bit `0`=`CC_MODE_ENABLED`, bit `1`=`CC_DEV_ENABLED`, bit `6`=`CC_NVLE_MODE_ENABLED` | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_boot.h:27`, `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_boot_addendum.h:27-36` |
| `NV_PMC_SCRATCH_RESET_PLUS_2` | `0x000005e0` | Polled `== 0xFF` by `ksec2WaitForSecureBoot_GB20B` for GFW boot OK | `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_boot.h:26-30` |
| `NV_PGSP` (aperture) | `0x00110000..0x00113fff` | GSP Falcon PRI base (`falconConfig.registerBase = 0x110000`) | `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_gsp.h:27` |
| `NV_PGSP_FALCON_IRQSCLR` | `0x00110004` | Interrupt clear (`_HALT` bit 4, `_SWGEN0` bit 6) before drain | `NV_PFALCON_FALCON_IRQSCLR` (`EXT:/src/common/inc/swref/published/turing/tu102/dev_falcon_v4.h:26-30`) |
| `NV_PGSP_FALCON_IRQSTAT` | `0x00110008` | Interrupt status (`_HALT` bit 4 -> CrashCat; `_SWGEN0` bit 6 -> RPC event) | `NV_PFALCON_FALCON_IRQSTAT` (`EXT:/src/common/inc/swref/published/turing/tu102/dev_falcon_v4.h:31`) |
| `NV_PGSP_FALCON_MAILBOX0` | `0x00110040` | Non-zero FMC error codes; low 32-bit `bootArgs` PA pre-boot; CrashCat `WFL1` Group A | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_gsp.h:27`; `NV_PFALCON_FALCON_MAILBOX0` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_falcon_v4.h:27`) |
| `NV_PGSP_FALCON_MAILBOX1` | `0x00110044` | High 32-bit `bootArgs` PA; CC cleanup / CrashCat `WFL1` Group A | `NV_PFALCON_FALCON_MAILBOX1` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_falcon_v4.h:30`) |
| `NV_PGSP_FALCON_OS` | `0x00110080` | Written with `pRiscvDesc->appVersion` after lockdown release | `NV_PFALCON_FALCON_OS` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_falcon_v4.h:34`) |
| `NV_PGSP_FALCON_DEBUGINFO` (`WFL0`) | `0x00110094` | CrashCat Wayfinder V1 `WFL0` (`[15:0]=0xdead`, `[19:16]=1`, `[22:20]=WFL1_LOC`) | `NV_PFALCON_FALCON_DEBUGINFO` (`EXT:/src/common/inc/swref/published/turing/tu102/dev_falcon_v4.h:41-45`) |
| `NV_PGSP_FALCON_HWCFG2` | `0x001100f4` | Target-mask release (`!= 0xBADF41xx`); bit `13` `_RISCV_BR_PRIV_LOCKDOWN` (`0=_UNLOCK`) | `NV_PFALCON_FALCON_HWCFG2` (`EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_falcon_v4.h:27`), `NV_PFALCON_FALCON_HWCFG2_RISCV_BR_PRIV_LOCKDOWN` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_falcon_v4.h:79-81`) |
| `NV_PGSP_FALCON_COMMON_SCRATCH_GROUP_0..3` | `0x00110300..0x0011033c` | CrashCat `WFL1` Groups B..E (`EXT:/src/common/uproc/os/common/include/nv-crashcat.h:144-884` / `tu102/dev_falcon_v4.h:119-125`) | `NV_PFALCON_FALCON_COMMON_SCRATCH_GROUP_0` (`EXT:/src/common/inc/swref/published/turing/tu102/dev_falcon_v4.h:119-125`) |
| `NV_PGSP_FALCON_ENGINE` | `0x001103c0` | Bit `0`: `_RESET` (`_ASSERT`/`_DEASSERT`); bits `10:8`: `_RESET_STATUS` (`0`/`2`) | `EXT:/src/common/inc/swref/published/blackwell/gb100/dev_gsp.h:33-39` |
| `NV_PGSP_FBIF_BASE` | `0x00110600` | GSP Falcon FBIF aperture (`falconConfig.fbifBase`) | `EXT:/src/common/inc/swref/published/ampere/ga102/dev_gsp_addendum.h:26` |
| `NV_PGSP_MAILBOX(0..3)` | `0x00110804 + 4*i` | GSP-specific mailboxes (`MAILBOX(0) = 0x110804`) | `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_gsp.h:28-31` |
| `NV_PGSP_QUEUE_HEAD(0..7)` / `TAIL` | `0x00110c00 + 8*i` / `+0x04` | CPU->GSP cmdq doorbell (`HEAD(0)` = `0x110c00` written `0` by `kgspSetCmdQueueHead_TU102`) | `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_gsp.h:33-36` |
| `NV_FALCON2_GSP_BASE` | `0x00111000` | GSP RISC-V PRI base (`CPUCTL`=`0x111388`, `BCR_DMACFG`=`0x11166c`, `BCR_DMAADDR_*`=`0x111670..0x111684`) | `EXT:/src/common/inc/swref/published/ampere/ga102/dev_riscv_pri.h:27`; `NV_PRISCV_RISCV_CPUCTL` (`EXT:/src/common/inc/swref/published/blackwell/gb202/dev_riscv_pri.h:27`); `NV_PRISCV_RISCV_BCR_DMACFG` (`EXT:/src/common/inc/swref/published/hopper/gh100/dev_riscv_pri.h:26-70`) |
| `NV_PFB_PRI_MMU_WPR2_ADDR_HI` | `0x001FA828` | Bits `31:4` `_VAL`; non-zero means WPR2 active (`kgspIsWpr2Up_TU102`) | `EXT:/src/common/inc/swref/published/hopper/gh100/dev_fb.h:48-52` |
| `NV_PSEC` / `NV_PSEC_FALCON_MAILBOX0` | `0x00840000..0x00843fff` / `0x00840040` | SEC2 PRI base; `MAILBOX0` command sentinel `0xc001cafe` | `EXT:/src/common/inc/swref/published/ampere/ga102/dev_sec_pri.h:27`, `EXT:/src/common/inc/swref/published/blackwell/gb10b/dev_sec_pri.h:27` |
| `NV_PSEC_FBIF_BASE` | `0x00840600` | SEC2 FBIF aperture | `EXT:/src/common/inc/swref/published/ampere/ga102/dev_sec_addendum.h:26` |
| `NV_PSEC_EMEMC(0..7)` / `EMEMD` | `0x00840ac0 + 8*i` / `+0x04` | SEC2 EMEM port (`OFFS` `7:2`, `BLK` `15:8`, `AINCW` `24`, `AINCR` `25`) & 32-bit data | `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_sec_pri.h:26-42` |
| `NV_PSEC_QUEUE_HEAD(0..7)` / `TAIL` | `0x00840c00 + 8*i` / `+0x04` | CPU->SEC2 cmd queue (`i=0`; writing `HEAD(0)` triggers SEC2 IRQ) | `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_sec_pri.h:44-51` |
| `NV_PSEC_MSGQ_HEAD(0..7)` / `TAIL` | `0x00840c80 + 8*i` / `+0x04` | SEC2->CPU response queue (`i=0`; SEC2 updates `HEAD`, CPU ACKs `TAIL=HEAD`) | `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_sec_pri.h:53-60` |
| `NV_FALCON2_SEC_BASE` | `0x00841000` | SEC2 RISC-V PRI base | `EXT:/src/common/inc/swref/published/ampere/ga102/dev_falcon_second_pri.h:28` |

---

### 2.6 End-to-End 6-Stage `GB20B` Boot State Machine

1. **Stage 1 — OS Firmware Fetch (`RmInitAdapter`):** `osapi.c:4932` sets `request_firmware = NV_TRUE` -> `osinit.c:1924` calls `RmFetchGspRmImages` -> `nv.c:4060` calls `request_firmware` for `gsp_ga10x.bin` (`NV_FIRMWARE_CHIP_FAMILY_GB20Y`) and optional `gsp_log_ga10x.bin`.
2. **Stage 2 — Engine Construction:** `kgspConstructEngine_IMPL` (`kernel_gsp.c:3645`) sets `registerBase=0x110000`, `riscvRegisterBase=0x111000`, `fbifBase=0x110600`, enables CrashCat, builds RPC/message queue structures (`_kgspInitRpcInfrastructure`), and allocates `GspFwWprMeta` + `GSP_FMC_BOOT_PARAMS` (`kgspAllocBootArgs_GH100`). `ksec2ConstructEngine_IMPL` binds `0x840000` / `0x841000`. `confComputeConstructEngine_IMPL` keeps CC and SPDM disabled (`NV_FALSE`); `kgspliteConstructEngine_IMPL` marks `KernelGsplite0` missing.
3. **Stage 3 — Pre-Boot Preparation (`kgspInitRm_IMPL`, `kernel_gsp.c:3984-4185`):**
   - Skips VBIOS/FWSEC/FRTS (`kgspExtractVbiosFromRom_395e98`, `kgspGetFrtsSize_4a4dee`) and Booter Load/Unload ucodes (`bPartitionedFmc = NV_TRUE`).
   - `kgspPrepareBootBinaryImage_IMPL` (`kernel_gsp.c:4583`) stages `GspRmBoot_GB20B` (`212,992` B + `84` B inflated `RM_RISCV_UCODE_DESC`) in unprotected sysmem.
   - `_kgspPrepareGspRmBinaryImage` (`kernel_gsp.c:4843`) verifies `.fwversion`, builds a 3-level Radix3 sysmem PT over `.fwimage` (`74,969,088` B), stages `.fwsignature_gb20y` (`4,096` B) in unprotected sysmem, and extracts `.note.gnu.build-id`.
   - Allocates 7 LIBOS3 log sysmem rings (`LOGINIT`..`LOGKRNL`) and initializes `_kgspInitLibosLogDecoder`.
   - `kgspWaitForGfwBootOk_ac1694` immediately returns `NV_OK`; `tmrSetCurrentTime_HAL` sets GPU timer; `kgspSetupLibosInitArgs` & `kgspPopulateGspRmInitArgs` fill `GSP_ARGUMENTS_CACHED` (with `sysmemHeapArgs`); `kgspQueueAsyncInitRpcs` pre-queues `GSP_SET_SYSTEM_INFO` (`fn 72`) and `SET_REGISTRY` (`fn 73`).
4. **Stage 4 — WPR Meta & SEC2 COT Preparation (`_kgspBootGspRm`, `kernel_gsp.c:3902-3970`):**
   - `kgspIsWpr2Up_GH100` allows pre-existing WPR2 because `PDB_PROP_GPU_PREINITIALIZED_WPR_REGION == NV_TRUE`.
   - `kgspPopulateWprMeta_GB10B` fills `256`-byte `GspFwWprMeta` (`vgaWorkspaceSize=0`, `pmuReservedSize=0`, `nonWprHeapSize=0`).
   - `kgspPrepareForBootstrap_GH100` fills `GSP_FMC_BOOT_PARAMS`, sets `PDB_PROP_KSEC2_GSP_MODE_GSPRM = NV_TRUE`, and calls `ksec2PrepareBootCommands_GB20B`: polls `0x5e0 == 0xFF` (`ksec2WaitForSecureBoot_GB20B`), stages `GspRmFmcGfwProdSigned_GB20B` (`212,296` B + SHA-384 + RSA-3072 pubkey/sig), and packs `NVDM_PAYLOAD_COT` (`version=2`, `860` B).
5. **Stage 5 — SEC2 COT Launch & GSP-FMC Handoff (`kgspBootstrap_GH100`, `kernel_gsp_gh100.c:833-985`):**
   - Calls `kflcnSetRiscvMode(..., NV_TRUE)` (`kernel_gsp_gh100.c:850`, `EXT:/src/nvidia/generated/g_kernel_falcon_nvoc.h:953-956`; direct `RISCV_BCR_CTRL` reads blocked by PLM).
   - Calls `ksec2SendBootCommands_GB20B` -> writes `NVDM_TYPE_COT` (`0x14`) to SEC2 EMEM Ch 0 (`0x840ac0..0x840c04`), waits for `NVDM_TYPE_SEC2_RESPONSE` (`0x15`, `FSP_OK=0x00`) in `NV_PSEC_MSGQ_*` (`0x840c80..0x840c84`).
   - SEC2 verifies and boots GSP-FMC on GSP RISC-V; GSP-FMC validates `GspFwWprMeta`, locks WPR2 (`verified = 0xa0a0a0a0a0a0a0a0ULL`), and launches GSP-RM.
   - CPU-RM polls `ksec2WaitForGspTargetMaskReleased_GB10B` (`0x1100f4 != 0xBADF41xx`), skips `_kgspEstablishSpdmSession`, polls `_kgspLockdownReleasedOrFmcError` (`0x1100f4` bit 13 == 0 or non-zero `0x110040`), writes `NV_PGSP_FALCON_OS` (`0x110080`), confirms `kflcnIsRiscvActive_HAL` (`kernel_gsp_gh100.c:959`; `kflcnIsRiscvActive_GA102` at `EXT:/src/nvidia/generated/g_kernel_falcon_nvoc.c:365-384`, for `pChipHal->__nvoc_HalVarIdx = 74` in `EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:157`), calls `GspStatusQueueInit()` (up to 4 s for `msgqRxLink()`), and waits for `NV_VGPU_MSG_EVENT_GSP_INIT_DONE` (`0x1001`, `kgspWaitForRmInitDone_IMPL`, `kernel_gsp.c:5252`).
6. **Stage 6 — Post-Boot Handshake (`kernel_gsp.c:4263-4290`):** CPU-RM sends `SET_GUEST_SYSTEM_INFO` and `GET_GSP_STATIC_INFO` (`fn 65`), sets up trace/crash buffers (`fn 228`), populates GPU PDB properties (`_kgspInitGpuProperties`), and starts 1 Hz GSP log polling (`kgspStartLogPolling` at `line 4285` -> `kgspStartLogPolling_IMPL` at `5454-5464`).

---

## 3. CPU Message Queue, LibOS & GSP-RM RPC ABI

### 3.1 `GspMsgQueuesInit` Shared Sysmem Layout & LibOS Init Arguments

1. **Shared Sysmem Buffer (`_getMsgQueueParams` & `GspMsgQueuesInit`, `528,384` B = `0x81000`, `EXT:/src/nvidia/src/kernel/gpu/gsp/message_queue_cpu.c:62-315`):**
   - `_getMsgQueueParams()` (`lines 62-119`): sets `commandQueueSize = 0x40000` (`256 KiB` on silicon; `6 * 256 KiB` pre-silicon) and `statusQueueSize = 0x40000` (`256 KiB` default, overridable in KiB via `NV_REG_STR_RM_GSP_STATUS_QUEUE_SIZE`, clamped `>= 64 KiB` and 4 KiB-aligned).
   - Page table sizing (`lines 106-118`): `numPtes = (commandQueueSize + statusQueueSize) >> 12` (`128`), plus `NV_DIV_AND_CEIL(numPtes * sizeof(RmPhysAddr), RM_PAGE_SIZE)` (`1`) -> `129` `uint64_t` entries (`1,032` B), rounded up to `pageTableSize = 4,096` B (`0x1000`). Total `sharedBufSize = 4,096 + 262,144 + 262,144 = 528,384` B (`0x81000`).
   - `GspMsgQueuesInit()` (`lines 186-315`): creates `pSharedMemDesc` as `NV_MEMORY_NONCONTIGUOUS`, `ADDR_SYSMEM`, **`NV_MEMORY_CACHED`**, `MEMDESC_FLAGS_ALLOC_IN_UNPROTECTED_MEMORY` (`lines 226-235`; attempts `RM_PAGE_SIZE_HUGE` then falls back to `RM_PAGE_SIZE`), zeroes memory (`line 271`), writes the GPU physical addresses of all 4 KiB pages into `pPageTbl` at offset `0` (`memdescGetPhysAddrs(..., AT_GPU, ...)`, `lines 273-288`), places `pCommandQueue` at `+0x1000` and `pStatusQueue` at `+0x41000`, and records `sharedMemPA = pPageTbl[0]`.
   - `_gspMsgQueueInit()` (`lines 122-177`) allocates non-paged `pWorkArea` containing a 4 KiB-aligned `pCmdQueueElement` (`65,536` B) + `pMetaData`, then configures `msgqTxCreate(..., commandQueueSize, GSP_MSG_QUEUE_ELEMENT_SIZE_MIN=4096, hdrAlign=4 (16 B), entryAlign=12 (4096 B), MSGQ_FLAGS_SWAP_RX=1)`.

```text
pSharedMemDesc (528,384 B = 0x81000, ADDR_SYSMEM NV_MEMORY_CACHED unprotected)
+0x00000 .. +0x00FFF (  4 KiB) : GPU PA Page Table (129 x uint64_t PAs; pPageTbl[0] = sharedMemPA)
+0x01000 .. +0x40FFF (256 KiB) : Command Queue (CPU -> GSP; +0x00 TxHdr, +0x20 RxHdr, +0x1000.. slots[0..62])
+0x41000 .. +0x80FFF (256 KiB) : Status Queue  (GSP -> CPU; +0x00 TxHdr, +0x20 RxHdr, +0x1000.. slots[0..62])
```

2. **`LibosMemoryRegionInitArgument` & `GSP_ARGUMENTS_CACHED` (`EXT:/src/common/uproc/os/common/include/libos_init_args.h:31-56`, `EXT:/src/nvidia/inc/kernel/gpu/gsp/gsp_init_args.h:29-64`):**
   - `LibosMemoryRegionInitArgument` (`libos_init_args.h:49-56`): `{ LibosAddress id8; LibosAddress pa; LibosAddress size; NvU8 kind; NvU8 loc; }` (`kind`: `NONE=0`, `CONTIGUOUS=1`, `RADIX3=2`; `loc`: `NONE=0`, `SYSMEM=1`, `FB=2`; max table `4,096` B).
   - `kgspSetupLibosInitArgs_IMPL()` (`kernel_gsp.c:5179-5220`): inserts the `LOG*` contiguous sysmem buffers first (**`"LOGINIT"` must be index `0`**, `line 5191`), followed by **`"RMARGS"`** (`kind=CONTIGUOUS`, `loc=SYSMEM`, PA of `pGspArgumentsDescriptor`), ending with `portAtomicMemoryFenceFull()` (`line 5219`).
   - `kgspPopulateGspRmInitArgs_IMPL()` (`kernel_gsp.c:4511-4568`) populates `GSP_ARGUMENTS_CACHED`:
     - `messageQueueInitArguments` (`gsp_init_args.h:29-34`): `{ sharedMemPhysAddr = sharedMemPA, pageTableEntryCount, cmdQueueOffset = 0x1000, statQueueOffset = 0x41000 }`
     - `srInitArguments`, `gpuInstance`, `bDmemStack`, `profilerArgs`, and (because `PDB_PROP_GPU_ZERO_FB == NV_TRUE` on `GB20B`) `sysmemHeapArgs.{pa,size}` from `pSysmemHeapDescriptor` (`kernel_gsp.c:4564-4567`).
   - `kgspProgramLibosBootArgsAddr_TU102()` (`EXT:/src/nvidia/src/kernel/gpu/gsp/arch/turing/kernel_gsp_tu102.c:363-374`) writes the `pLibosInitArgumentsDescriptor` PA into `NV_PGSP_FALCON_MAILBOX0` (`0x110040`) and `NV_PGSP_FALCON_MAILBOX1` (`0x110044`).

---

### 3.2 `msgq` Ring Buffer, `MSGQ_FLAGS_SWAP_RX`, `GSP_MSG_QUEUE_ELEMENT` & `_checkSum32`

1. **`msgqTxHeader` (32 B) & `msgqRxHeader` (4 B) (`EXT:/src/common/shared/msgq/inc/msgq/msgq_priv.h:49-109`; `MSGQ_FLAGS_SWAP_RX` at `EXT:/src/common/shared/msgq/inc/msgq/msgq.h:39`; `EXT:/src/common/shared/msgq/msgq.c:188-787`):**

| Header Offset | Field | Value / Formula | Owner Under `MSGQ_FLAGS_SWAP_RX = 1` |
|---:|---|---|---|
| `+0x00` | `NvU32 version` | `0` (`MSGQ_VERSION`) | Static init |
| `+0x04` | `NvU32 size` | `0x40000` (`262,144` B) | Static init |
| `+0x08` | `NvU32 msgSize` | `4,096` (`GSP_MSG_QUEUE_ELEMENT_SIZE_MIN`) | Static init |
| `+0x0C` | `NvU32 msgCount` | `(size - entryOff) / msgSize` = `(0x40000 - 4096) / 4096` = **`63`** slots | Static init |
| `+0x10` | `NvU32 writePtr` | Slot index `0..62` | Command Queue: **CPU writes**; Status Queue: **GSP writes** |
| `+0x14` | `NvU32 flags` | `1` (`MSGQ_FLAGS_SWAP_RX`) | Static init |
| `+0x18` | `NvU32 rxHdrOff` | `NV_ALIGN_UP(32, 1<<4) = 32` (`0x20`) | Static init |
| `+0x1C` | `NvU32 entryOff` | `NV_ALIGN_UP(32 + 4, 1<<12) = 4,096` (`0x1000`) | Static init |
| `+0x20` | `NvU32 readPtr` (`msgqRxHeader`) | Slot index `0..62` | Command Queue: **CPU writes** (our RX readPtr); Status Queue: **GSP writes** (`rxSwapped` / `MSGQ_FLAGS_SWAP_RX` at `EXT:/src/common/shared/msgq/msgq.c:265-274,412-421`; `msgqRxMarkConsumed` at `EXT:/src/common/shared/msgq/msgq.c:705-765`) |

   - **Why `MSGQ_FLAGS_SWAP_RX`:** Each peer writes **only** to its own queue's metadata page (CPU writes both Command Queue `writePtr` and Command Queue `+0x20` `readPtr`; GSP writes both Status Queue `writePtr` and Status Queue `+0x20` `readPtr`), preventing cross-peer cache-line bouncing and simplifying isolation.
   - **Wrap & Capacity Math (`msgq.c:491-726`):** Avoids `%` division for RISC-V efficiency:
     - `txFree = txReadPtr + msgCount - writePtr - 1` (if `>= msgCount`, `-= msgCount`) -> **`62` maximum usable in-flight 4 KiB slots** (`msgCount - 1`).
     - `rxAvail = rx.writePtr + rx.msgCount - rxReadPtr` (if `>= msgCount`, `-= msgCount`).

2. **`GSP_MSG_QUEUE_ELEMENT` (48 B Header) & `_checkSum32` (`EXT:/src/nvidia/inc/kernel/gpu/gsp/message_queue_priv.h:43-51,91-126`, `message_queue_cpu.c:317-786`):**

| Offset | Type | Field | Notes |
|---:|---|---|---|
| `+0x00` | `NvU8[16]` | `authTagBuffer[16]` | CC AES-GCM authentication tag (unused non-CC) |
| `+0x10` | `NvU8[16]` | `aadBuffer[16]` | CC AAD (`seqNum` copied here) |
| `+0x20` | `NvU32` | `checkSum` | XOR-folded 64-bit checksum; computed with `checkSum == 0` so receiver's `_checkSum32()` evaluates to **`0`** |
| `+0x24` | `NvU32` | `seqNum` | Monotonic per-queue sequence (`txSeqNum` / `rxSeqNum`) |
| `+0x28` | `NvU32` | `elemCount` | `NV_DIV_AND_CEIL(msgLen, 4096)` (`1..16` slots) |
| `+0x2C` | `NvU32` | *(4-byte pad)* | Aligns `rpc` to 8-byte boundary |
| `+0x30` | `rpc_message_header_v` | `rpc` | `32`-byte RPC header + `rpc_message_data[]` |

   - **Packet Size Limits (`message_queue_priv.h:91-96`, constants `91-104`):** `GSP_MSG_QUEUE_ELEMENT_SIZE_MIN = 4,096` B, `GSP_MSG_QUEUE_ELEMENT_SIZE_MAX = 65,536` B (`16` slots), `GSP_MSG_QUEUE_RPC_SIZE_MAX = 65,488` B (`65,536 - 48`).
   - **`_checkSum32()` (`lines 112-124`):** 64-bit XOR across the zero-padded 8-byte-aligned element (`msgLen` bytes non-CC; `elemCount * 4096` under CC), folded as `(NvU32)((xor64 >> 32) ^ xor64)`.
   - **`GspStatusQueueInit()` (`message_queue_cpu.c:317-393`):** loops up to `4,000,000` us (`4` s on silicon) calling `portAtomicMemoryFenceFull()`, `msgqRxLink()`, `kgspDumpGspLogs(pKernelGsp, NV_FALSE)`, and `kgspHealthCheck_HAL()`.
   - **`GspMsgQueueSendCommand()` (`lines 456-594`):** validates `48 <= msgLen <= 65536`, zero-pads to 8 B, computes `_checkSum32`, polls `msgqTxGetWriteBuffer()` up to `1` s (`NV_ERR_BUSY_RETRY`), copies 4 KiB chunks, executes `portAtomicMemoryFenceStore()` (`line 576`), advances `writePtr` via `msgqTxSubmitBuffers()`, and increments `txSeqNum`.
   - **`GspMsgQueueReceiveStatus()` (`lines 608-786`):** returns `NV_WARN_NOTHING_TO_DO` when empty (`line 636`); retries up to `3` times (`nMaxRetries`) on partial packet (`NV_ERR_NOT_READY`), bad checksum (`NV_ERR_INVALID_DATA`), or `seqNum != rxSeqNum` (advancing past stale `seqNum < rxSeqNum` entries via `msgqRxMarkConsumed`), validates `rpc.length`, updates `readPtr`, and increments `rxSeqNum`.

---

### 3.3 ARM64 Cache Coherency, Memory Barriers & Doorbell / `SWGEN0` Handshake

- **ARM64 Barriers (`EXT:/src/nvidia/inc/libraries/nvport/inline/atomic_gcc.h:35-78`):** On `NVCPU_IS_FAMILY_ARM` (`aarch64` DGX Spark):
  - `portAtomicMemoryFenceStore()` -> **`DMB ST`** (`line 38`; `line 44` is RISC-V `fence`)
  - `portAtomicMemoryFenceLoad()` -> **`DMB SY`** (`line 53`; `line 59` is RISC-V `fence`)
  - `portAtomicMemoryFenceFull()` -> **`DMB SY`** (`line 68`; `line 74` is RISC-V `fence`)
- **Hardware I/O Coherency:** `GspMsgQueuesInit()` maps `pSharedMemDesc` as `NV_MEMORY_CACHED` (`message_queue_cpu.c:233`) and intentionally leaves `msgqSetTxFlush` / `msgqSetRxInvalidate` (`osFlushCpuCache`) **unregistered**. Grace-Blackwell SMMUv3 hardware I/O coherency preserves cache consistency across CPU and GSP, provided the CPU executes **`DMB ST`** before updating `writePtr` (`message_queue_cpu.c:576`) and **`DMB SY`** before polling `pStatusQueue` (`kernel_gsp.c:1806`, `message_queue_cpu.c:350,544`).
- **CPU -> GSP Doorbell:** `_kgspRpcSendMessage()` (`kernel_gsp.c:425`) calls `kgspSetCmdQueueHead_HAL(..., 0, 0)` -> `kgspSetCmdQueueHead_TU102()` (`kernel_gsp_tu102.c:343-357`), writing `0` to **`NV_PGSP_QUEUE_HEAD(0)`** (`0x00110c00`).
- **GSP -> CPU Interrupt (`SWGEN0`):** `kgspServiceInterrupt_IMPL()` (`kernel_gsp.c:5526-5537`) -> `kgspService_TU102()` (`kernel_gsp_tu102.c:1170-1220`) reads `NV_PFALCON_FALCON_IRQSTAT` (`0x00110008`). Bit `6` (`_SWGEN0`) is **cleared first** via `NV_PFALCON_FALCON_IRQSCLR` (`0x00110004`, `_SWGEN0_SET`) **before** dispatching `kgspRpcRecvEvents()` (`kernel_gsp.c:5232-5246`) so no concurrent status queue push is lost. (Skipped when `pKernelGsp->bInLockdown == NV_TRUE` at `kernel_gsp_tu102.c:1203`.)

---

### 3.4 Bare-Metal GSP-RM vs vGPU-GSP Dispatch & `rpc_message_header_v`

1. **Dispatch Split (`EXT:/src/nvidia/src/kernel/rmapi/rpc_common.c:54-122`, `EXT:/src/nvidia/src/kernel/gpu/gsp/kernel_gsp.c:2598-2633`, `EXT:/src/nvidia/src/kernel/vgpu/rpc.c:1502-1503,1806-1819`):**
   - On bare-metal `GB20B` (`IS_GSP_CLIENT(pGpu)`):
     - `rpcRmApiSetup()` (`rpc_common.c:74-80`) wires `pRmApi->{Control, AllocWithHandle, Free, DupObject}` to `{rpcRmApiControl_GSP, rpcRmApiAlloc_GSP, rpcRmApiFree_GSP, rpcRmApiDupObject_GSP}` (`rpc.c:10853, 11138, 11311, 11259`).
     - `_kgspConstructRpcObject()` (`kernel_gsp.c:2598-2633`) wires `rpcSendMessage_FNPTR = _kgspRpcSendMessage`, `rpcRecvPoll_FNPTR = _kgspRpcRecvPoll`, `maxRpcSize = 65488` B, and allocates `rpcHistory` and `rpcEventHistory` (`RPC_HISTORY_DEPTH` circular logs).
     - `_rpcSendMessage_VGPUGSP` and `_rpcRecvPoll_VGPUGSP` (`rpc.c:1806-1819`) apply **only** to `IS_VIRTUAL(pGpu) && bGspPluginOffloadEnabled`, never bare-metal `GB20B`.
     - `EXT:/src/nvidia/generated/g_rpc_private.h:5038-5198,5240-5243`: `rpcHalIfacesSetup_GB20B()` delegates directly to `rpcHalIfacesSetup_GB202()`, where `rpcHalIfacesInitStruct_GB202` stubs out 145 of 149 per-RPC HALs and leaves only 4 non-stub entries (`rpcVgpuGspRingDoorbell_GA102`, `rpcVgpuGspWriteScratchRegister_GA102`, `rpcGetEngineUtilizationWrapper_GM204`, `rpc_iGrp_ipVersions_getInfo`), confirming bare-metal GSP-RM uses `rpcRmApi*_GSP` + `GspMsgQueueSendCommand`.

2. **`rpc_message_header_v` (`typedef rpc_message_header_v03_00`, `32` bytes before `rpc_message_data[]`)** (`EXT:/src/nvidia/generated/g_rpc-message-header.h:41-54`; `NV_VGPU_MSG_HEADER_VERSION_MAJOR` / `NV_VGPU_MSG_SIGNATURE_VALID` at `EXT:/src/nvidia/inc/kernel/vgpu/rpc_headers.h:56-149`; `rpc_common.c:124-186`):

| Offset | Type | Field | Send Value / Meaning |
|---:|---|---|---|
| `+0x00` | `NvU32` | `header_version` | `0x03000000` (major `3` in `[31:24]`, minor `0` in `[23:16]`) |
| `+0x04` | `NvU32` | `signature` | `0x43505256` (`NV_VGPU_MSG_SIGNATURE_VALID`, ASCII `"VRPC"` little-endian) |
| `+0x08` | `NvU32` | `length` | `32 + paramLength` (`sizeof(rpc_message_header_v) + paramLength`) |
| `+0x0C` | `NvU32` | `function` | `NV_VGPU_MSG_FUNCTION_*` (`0..228`) or `NV_VGPU_MSG_EVENT_*` (`0x1000..0x1023`) |
| `+0x10` | `NvU32` | `rpc_result` | `0xFFFFFFFF` (`NV_VGPU_MSG_RESULT_RPC_PENDING`) on send; `NV_OK` (`0`), `NV_ERR_*`, or `0xFF100001..09` on reply |
| `+0x14` | `NvU32` | `rpc_result_private` | `0xFFFFFFFF` on send |
| `+0x18` | `NvU32` | `sequence` | `pRpc->sequence++` for synchronous RPCs; `0` for async (`kernel_gsp.c:404-407`) |
| `+0x1C` | `union` | `u.spare` / `u.cpuRmGfid` | `0` on bare-metal (`rpc_common.c:180`) |
| `+0x20` | `rpc_generic_union` | `rpc_message_data[]` | Function-specific payload |

   - **RPC-Specific Error Codes (`rpc_headers.h:134-145`):** `0xFF100001` (`UNKNOWN_FUNCTION`), `0xFF100002` (`INVALID_MESSAGE_FORMAT`), `0xFF100003` (`HANDLE_NOT_FOUND`), `0xFF100004` (`HANDLE_EXISTS`), `0xFF100005` (`UNKNOWN_RM_ERROR`), `0xFF100007` (`RESERVED_HANDLE`), `0xFF100008` (`CUDA_PROFILING_DISABLED`), `0xFF100009` (`API_CONTROL_NOT_SUPPORTED`).

---

### 3.5 Key RPC Functions, Events, Continuations & Xid 119 Timeout State Machine

1. **Selected `NV_VGPU_MSG_FUNCTION_*` RPCs (`X(RM, NOP, 0)` .. `E(GSP_POST_NOCAT_RECORD, 0x1020)`; `SET_GUEST_SYSTEM_INFO` in `EXT:/src/nvidia/inc/kernel/vgpu/rpc_global_enums.h:10-289`, `EXT:/src/nvidia/generated/g_rpc-structures.h`, `rpc.c`, `kernel_gsp.c`):**

| ID | Function Name | Struct / Payload & Handler Notes |
|---:|---|---|
| `0` | `NOP` | No-op health/ping |
| `2` / `4` / `6` / `7` / `9` | `ALLOC_ROOT` / `ALLOC_MEMORY` / `ALLOC_CHANNEL_DMA` / `MAP_MEMORY` / `ALLOC_OBJECT` | Core RM object/memory/channel allocation |
| `10` | `FREE` | `rpc_free_v03_00` (`NVOS00_PARAMETERS_v03_00` `{hRoot, hObjectParent, hObjectOld, status}`, `rpc.c:11311`) |
| `13` / `14` / `15` | `UNMAP_MEMORY` / `MAP_MEMORY_DMA` / `UNMAP_MEMORY_DMA` | `NVOS46_PARAMETERS_v03_00` (`rpc.c:4267`), `NVOS47_PARAMETERS_v03_00` (`rpc.c:4296`) |
| `19` / `21` / `22` / `23` | `ALLOC_SUBDEVICE` / `DUP_OBJECT` / `IDLE_CHANNELS` / `ALLOC_EVENT` | `NVOS55_PARAMETERS_v03_00` (`rpc.c:11259`) |
| `27` / `50` / `53` / `54` / `70` / `79` | `DMA_FILL_PTE_MEM` / `GPU_EXEC_REG_OPS` / `UPDATE_PDE_2` / `SET_PAGE_DIRECTORY` / `UPDATE_BAR_PDE` / `UNSET_PAGE_DIRECTORY` | GMMU page-directory, PTE, and BAR2 update RPCs |
| `47` | `UNLOADING_GUEST_DRIVER` | `rpc_unloading_guest_driver_v1F_07` (`{bInPMTransition, bGc6Entering, newLevel}`, `rpc.c:9166-9190`) |
| `65` | `GET_GSP_STATIC_INFO` | `rpcGetGspStaticInfo_v14_00` (`rpc.c:9661`) — fetches GPU static config post-`GSP_INIT_DONE` |
| `71` | `CONTINUATION_RECORD` | `_issueRpcAndWaitLarge` (`EXT:/src/nvidia/src/kernel/vgpu/rpc.c:2225-2237`, calling `_issueRpcLarge` at `lines 2040-2223`; async `_issueRpcAsyncLarge` at `line 2239`) — splits payloads `> 65,488` B across chunks |
| `72` | `GSP_SET_SYSTEM_INFO` | Async pre-boot via `kgspQueueAsyncInitRpcs_IMPL` (`kernel_gsp.c:3800`); `GspSystemInfo` (`EXT:/src/nvidia/inc/kernel/gpu/gsp/gsp_static_config.h:172-227`: PAs, BDF, PCI IDs, `b64bBar0Supported`, `pcieAtomicsOpMask`, `pcieAtomicsCplDeviceCapMask`, `hostPageSize`, `bS0ixSupport`, `bTdrEventSupported`, `rpc.c:10493-10658`) |
| `73` | `SET_REGISTRY` | Async via `kgspQueueAsyncInitRpcs_IMPL` (`kernel_gsp.c:3807`); `PACKED_REGISTRY_TABLE` (or `CONTINUATION_RECORD` if `> maxRpcSize`, `rpc.c:10666-10739`) |
| `76` | `GSP_RM_CONTROL` | `rpc_gsp_rm_control_v03_00` (`{hClient, hObject, cmd, status, paramsSize, rmapiRpcFlags, rmctrlFlags, rmctrlAccessRight, reserved0, params[]}`, `g_rpc-structures.h:1506-1518`, `rpc.c:10853`) |
| `103` | `GSP_RM_ALLOC` | `rpc_gsp_rm_alloc_v03_00` (`{hClient, hParent, hObject, hClass, status, paramsSize, flags, reserved[4], params[]}`, `g_rpc-structures.h:1491-1502`, `rpc.c:11138`) |
| `149` / `178` / `186` | `CTRL_STOP_CHANNEL` / `DISABLE_CHANNELS` / `CTRL_GPFIFO_GET_WORK_SUBMIT_TOKEN` | Channel quiesce/teardown & doorbell token lookup |
| `200` / `204` | `INVALIDATE_TLB` / `RM_API_CONTROL` | `rpc_rm_api_control_v2A_08` & TLB shootdown |
| `213` / `216` / `228` | `CTRL_CMD_INTERNAL_CONTROL_GSP_TRACE` / `CTRL_SUBDEVICE_GET_LIBOS_HEAP_STATS` / `INIT_GSP_TRACE_CRASH_BUFFER` | Tracing & heap telemetry (`NUM_FUNCTIONS = 229`) |

2. **Key GSP -> CPU Events (`_kgspProcessRpcEvent`, `kernel_gsp.c:1478-1675`, `rpc_global_enums.h:252-288`):**
   - `0x1001` `GSP_INIT_DONE` (`kgspWaitForRmInitDone_IMPL`, `kernel_gsp.c:5252-5283`) — **bootup whitelist**
   - `0x1002` `GSP_RUN_CPU_SEQUENCER` (`rpc_run_cpu_sequencer_v17_00` -> `kgspExecuteSequencerBuffer`, `kernel_gsp.c:5297`) — **bootup whitelist**
   - `0x1003` `POST_EVENT` (`rpc_post_event_v17_00` -> `gpuNotifySubDeviceEvent` / `osNotifyEvent`, `kernel_gsp.c:519-573`)
   - `0x1004` `RC_TRIGGERED` (`rpc_rc_triggered_v17_02` -> `_kgspRpcRCTriggered`, `kernel_gsp.c:582`)
   - `0x1005` `MMU_FAULT_QUEUED` (`osQueueMMUFaultHandler`, `kernel_gsp.c:1082`)
   - `0x1006` `OS_ERROR_LOG` (`rpc_os_error_log_v17_00` -> `nvErrorLog2_va`, Xid strings, `kernel_gsp.c:804-840`) — **bootup whitelist**
   - `0x100c` `UCODE_LIBOS_PRINT` (`rpc_ucode_libos_print_v1E_08` -> `kpmuLogBuf`, `kernel_gsp.c:1201-1226`) — **bootup whitelist**
   - `0x101c` `GSP_LOCKDOWN_NOTICE` (`rpc_gsp_lockdown_notice_v17_00` -> `pKernelGsp->bInLockdown`, `kernel_gsp.c:1425-1443`) — **bootup whitelist**
   - `0x1020` `GSP_POST_NOCAT_RECORD` (`rpc_gsp_post_nocat_record_v01_00` -> `rcdbNocatInsertNocatError`, `kernel_gsp.c:1352-1381`) — **bootup whitelist**
   - `0x1021` `FECS_ERROR`, `0x1022` `RECOVERY_ACTION` (`GPU_REBOOT` / `SYS_REBOOT` / `GPU_DRAIN_P2P` / `REFRESH`).
   - *Bootup API-lock whitelist (`kernel_gsp.c:1498-1516`):* only the 6 marked events above (`0x1001`, `0x1002`, `0x1006`, `0x100c`, `0x101c`, `0x1020`) are permitted during `KGSP_RPC_EVENT_HANDLER_CONTEXT_POLL_BOOTUP` without holding the RM API lock.

3. **Timeout & Xid 119 Recovery State Machine (`_kgspRpcRecvPoll`, `kernel_gsp.c:2338-2550`):**
   - Forbids re-entrant polling (`!pKernelGsp->bPollingForRpcResponse`, `line 2383`).
   - Silicon timeout = `defaultus + defaultus / 2` (`1.5x` default GPU timeout, `lines 2393-2420`).
   - `_kgspRpcDrainEvents` (`lines 1846-1872`) drains async events, runs `kgspDumpGspLogs(..., NV_FALSE)` after each event, and calls `kgspHealthCheck_HAL()` (returns `NV_ERR_RESET_REQUIRED` if GSP crashed).
   - On `NV_ERR_TIMEOUT` (`lines 2473-2512`): increments `pRpc->timeoutCount`, checks `_kgspCheckGspFatalHwError()` (GSP poison / Xid 140), emits **Xid 119** (`GSP_RPC_TIMEOUT`) with RPC history + nondestructive mailbox/ICD dump (`lines 2170-2243`). At **`pRpc->timeoutCount == RPC_TIMEOUT_GPU_RESET_THRESHOLD` (`3` consecutive timeouts)**, sets `pKernelGsp->bFatalError = NV_TRUE`, calls `gpuMarkDeviceForReset()`, runs `kflcnCoreDumpDestructive()` (`EXT:/src/nvidia/src/kernel/gpu/falcon/kernel_falcon.c:495-662`, calling `kflcnIsRiscvActive_HAL` at `line 511`), and triggers TDR. Subsequent RPCs fast-fail with `NV_ERR_RESET_REQUIRED` (`_kgspRpcSanityCheck`, `lines 280-326`; `NV_ERR_RESET_REQUIRED` at `line 293`).

---

## 4. GSP Logging, CrashCat & Boot/RPC Failure Troubleshooting

### 4.1 `EnableGpuFirmwareLogs`, `gsp_log_ga10x.bin`, `NvLog` & 7 LIBOS3 Log Rings

- **Activation (`NV_REG_STR_ENABLE_GPU_FIRMWARE_LOGS` at `KO:/common/inc/nv-firmware-registry.h:78-82`; `__NV_ENABLE_GPU_FIRMWARE_LOGS` / `NV_REG_ENABLE_GPU_FIRMWARE_LOGS` at `KO:/nvidia/nv-reg.h:759-767`; `NV_DEFINE_REG_ENTRY` at `KO:/nvidia/nv-reg.h:972`; `osapi.c:4875-4888`, `EXT:/src/nvidia/src/kernel/gpu_mgr/gpu_mgr.c:1012-1030`):** `rm_set_firmware_logs()` -> `gpumgrGetRmFirmwareLogsEnabled()` returns `NV_TRUE` only when `EnableGpuFirmwareLogs == 1` or (`== 2` on `DEBUG`/`DEVELOP` builds). Release builds (`2` default) return `NV_FALSE`. Even if enabled (`=1`), `osinit.c:1835-1846` requests `gsp_log_ga10x.bin` (`NV_FIRMWARE_TYPE_GSP_LOG`), which is **absent** on release `spark` (non-fatal warning: `"Failed to load gsp_log_*.bin, no GSP-RM logs will be printed (non-fatal)"`).
- **7 Bare-Metal LIBOS3 Log Rings (`kernel_gsp.c:3052-3289,4432-4485,5454-5474`, `g_kernel_gsp_nvoc.c:1605,1953` -> `7` rings, `kgspHasLibosKernelLogging = NV_TRUE`):**

| # | `id8` Memory ID | Prefix | ELF Section | Size (Release / Debug) | `NvLog` Capture |
|---:|---|---|---|---|---|
| 0 | `"LOGINIT"` | `"INIT"` | `.fwlogging_init` | 64 KiB / 64 KiB | Yes (`LibosMemoryRegionInitArgument` index `0`) |
| 1 | `"LOGRM"` | `"RM"` | `.fwlogging_rm` | 64 KiB / 256 KiB | Yes |
| 2 | `"LOGINTR"` | `"INTR"` | `.fwlogging_rm` | 64 KiB / 256 KiB | Yes |
| 3 | `"LOGMNOC"` | `"MNOC"` | `.fwlogging_mnoc` | 64 KiB / 64 KiB | Yes |
| 4 | `"LOGDBG"` | `"DBG"` | `.fwlogging_debug` | 64 KiB / 64 KiB | No |
| 5 | `"LOGROOT"` | `"ROOT"` | `.fwlogging_start` | 4 KiB / 4 KiB | Yes |
| 6 | `"LOGKRNL"` | `"KRNL"` | `.fwlogging_kernel_gb20y` | 64 KiB / 64 KiB | Yes |

- **Ring Layout & Negative Controls:** `pTaskLogBuffer[0]` (`physicLogBuffer[0]`) holds the 64-bit `put` word counter (`EXT:/src/common/uproc/os/libos-v3.1.0/lib/liblogdecode.c:2539`), while `[1..]` holds 4 KiB page PAs (`pLibosInitArgs[idx].pa = pTaskLogBuffer[1]`). LIBOS3 packs metadata VA `[47:0]`, `totalArgs` `[55:48]`, and `taskId` `[63:56]` into one `NvU64` (`EXT:/src/common/uproc/os/common/include/libos_log.h:65-67`, `LIBOS_LOG_NVLOG_BUFFER_FLAG_PACKED_METADATA`, `kernel_gsp.c:3113`). `kgspDumpGspLogs_IMPL()` (`kernel_gsp.c:4460-4485`) -> `libosExtractLogs()` (`liblogdecode.c:2532-2554`) runs at `1` Hz (`kgspStartLogPolling_IMPL`, `kernel_gsp.c:5454-5464`), during `GspStatusQueueInit()`, on `_kgspRpcDrainEvents()`, on Falcon `_HALT`, and on error/unload. **Negative controls:** `KO:` (`kernel-open/`) exposes **no** `debugfs` log file (`grep debugfs` matches only DRM EDID `conftest.sh`), and `os_add_record_for_crashLog()` (`KO:/nvidia/os-interface.c:1647-1653`) is an empty stub. Captured `NvLogLogger.pBuffers[]` are base64-dumped to `dmesg` by `nvlogDumpToKernelLog()` (`EXT:/src/nvidia/src/kernel/diagnostics/nvlog.c:732-779`), **but gated on bare-metal `GB20B`:** `osapi.c:355-359` wraps `nvlogDumpToKernelLog(NV_FALSE)` (`line 358`) in `if (!IS_GSP_CLIENT(pGpu) && hypervisorIsVgxHyper())` and therefore **does not execute on bare-metal `GB20B`**; on `GB20B`, `krcDumpNvLog()` (`EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc.c:593-666`) calls `_krcValidateAndDumpToKernelLog()` -> `nvlogDumpToKernelLog(NV_TRUE)` (`line 600`) at `1` Hz (`> 1,000,000` us) for RC/Xids (including `119`/`120`) **only** when release-build regkey `NV_REG_STR_RM_DUMP_NVLOG == NV_REG_STR_RM_DUMP_NVLOG_ENABLE` (`lines 613-614`) is explicitly set (and `nvlogDumpToKernelLogIfEnabled()` at `nvlog.c:762-779` enforces the same regkey gate).

---

### 4.2 CrashCat V1 Protocol & Xid 120 Surfacing

- **Queue & Wayfinder (`EXT:/src/common/uproc/os/common/include/nv-crashcat.h:144-884`, `EXT:/src/common/uproc/os/common/include/libos_v3_crashcat.h:31-172`, `EXT:/src/nvidia/src/kernel/gpu/falcon/arch/turing/kernel_crashcat_engine_tu102.c:55-74`, `EXT:/src/nvidia/src/libraries/crashcat/v1/crashcat_wayfinder_v1.c:87-116`):**
  - `GB20B` allocates a `4,096` B (`1` KB-aligned, `ADDR_SYSMEM` `NV_MEMORY_CACHED`) CrashCat queue (`kgspGetCrashcatSysmemBufferSize_b845ef`, `g_kernel_gsp_nvoc.c:1861`), passed via `GspFwWprMeta.{sysmemAddrOfCrashReportQueue, sizeOfCrashReportQueue}` (`kernel_gsp_gh100.c:365-372`).
  - `WFL0` (`NV_PFALCON_FALCON_DEBUGINFO` `0x00110094`): `[15:0]=0xdead`, `[19:16]=1` (version), `[22:20]=WFL1_LOCATION` (`1`=Group A `MAILBOX0/1` `0x110040/44`; `2..5`=Groups B..E `COMMON_SCRATCH_GROUP_0..3` `0x110300..0x11033c`).
  - `WFL1` (64-bit across 2 regs): `[2:0]` aperture (`0=SYSGPA`), `[4:3]` unit (`1=1KB`, `2=4KB`, `3=64KB`), `[9:6]` size-1, `[63:10]` 1 KB-aligned offset; regs `[2],[3]` (or reused `[0],[1]`) hold `PUT`/`GET` byte offsets.
- **Packet & Report Format:** `NvCrashCatPacketHeader_V1` (64-bit: `[15:0]=0xdead`, `[19:16]=1`, `[39:32]` packet type `0=REPORT`, `1=RISCV64_CSR_STATE`, `2=GPR`, `3=TRACE`, `4=IO32`) followed by `NvCrashCatReport_V1` (`64` B, `implementerSignature = 0x4C49424F53332E31` `"LIBOS3.1"`, `sourceId` mode/taskId, `sourceCause` `EXCEPTION`/`TIMEOUT`/`PANIC`/`WATCHDOG`, `sourcePc`, `sourceData`) and `NvCrashCatRiscv64CsrState_V1` (`xstatus`, `xie`, `xip`, `xepc`, `xtval`, `xcause`, `xscratch`).
- **Host Surfacing Flow (`kernel_gsp_tu102.c:1023-1135`, `EXT:/src/nvidia/src/kernel/gpu/falcon/kernel_crashcat_engine.c:130-175`; `nv_report_error` at `KO:/nvidia/nv-report-err.c:59-80`):** GSP raises Falcon `_HALT` (`0x110008` bit 4) -> `kgspService_TU102()` clears `_HALT`, dumps logs, and calls `kgspHealthCheck_TU102()` -> `crashcatReportLog()` -> `kcrashcatEngineVprintf_IMPL()` logs **Xid 120** (`GSP_ERROR`) via `nvErrorLog` -> `nv_report_error()` emits `trace_nvidia_dev_xid` -> posts `GSP_NOCAT_CRASHCAT_REPORT` and `GSP_NOCAT_GSP_RPC_HISTORY`, then calls `kgspRcAndNotifyAllChannels(..., GSP_ERROR, NV_TRUE)` and `gpuMarkDeviceForReset()`. Watchdog reports (`NV_CRASHCAT_CAUSE_TYPE_WATCHDOG`) are held in `pKernelGsp->pWatchdogReport` until an RPC succeeds (freed) or times out (printed with Xid 119).

---

### 4.3 Safe Read-Only `spark` Runtime Grounding

1. **Post-Reboot State (Captured `2026-11-28T17:32Z`):**
   - `lspci -s 000f:01:00.0 -k`: `NVIDIA Corporation Device 2e12 (rev a1)`, `Subsystem: NVIDIA Corporation Device 0000`, `Kernel modules: nvidiafb, nvidia_drm, nvidia` (unbound).
   - `/etc/modprobe.d/zz-window0-blacklist-nvidia.conf` blacklists `nvidia`, `nvidia_uvm`, `nvidia_drm`, `nvidia_modeset`, and `nouveau` (`install <mod> /bin/false`), so `/proc/driver/nvidia/*` and `/sys/kernel/debug/nvidia*` are absent while `spark` is configured for VFIO/userspace driver work.
2. **Pre-Reboot Live `nvidia.ko` Baseline (Survey 2 + Direct Firmware Inspection):**
   - `/proc/driver/nvidia/params`: `EnableGpuFirmware: 18` (`0x12`), `EnableGpuFirmwareLogs: 2`, `OpenRmEnableUnsupportedGpus: 1`.
   - `/lib/firmware/nvidia/580.173.02/`: contains `gsp_ga10x.bin` (`75,012,080` B, SHA-256 `32cb7cf3...`) and `gsp_tu10x.bin` (`30,471,256` B); **no `gsp_log_ga10x.bin`** is shipped.
   - `dmesg` previously recorded `NV_ERR_TIMEOUT` (`0x00000065`) from `NVA06F_CTRL_CMD_STOP_CHANNEL` (`NV_ASSERT_OK` at `EXT:/src/nvidia/src/kernel/rmapi/nv_gpu_ops.c:10961-10967`).

---

### 4.4 Independent Omega Driver (`GB20B` / SM121) Troubleshooting Matrix

Note on scope: `OMG:/native/gpu/context.om:2-8` currently targets the user-space RM ioctl ABI (`580.173.02` via `/dev/nvidiactl`, `/dev/nvidia0`, `/dev/nvidia-uvm`, or `/dev/aien-gpu` when `OLLM_DRIVER=aien`). When implementing or debugging a bare-metal / `vfio-pci` Omega driver (`aien-gpu`) directly against `000f:01:00.0` BAR0, use the hardware checkpoints below:

| Failure Mode | Symptom / Error | Exact MMIO / Memory Inspection | Root Cause & Corrective Action |
|---|---|---|---|
| **Pre-OS secure boot not ready** | `ksec2WaitForSecureBoot_GB20B` 4 s timeout | Read `NV_PMC_SCRATCH_RESET_PLUS_2` (`0x000005e0`) | Must equal `0xFF` before writing SEC2 EMEM; check pre-OS GFW/ACPI initialization. |
| **SEC2 COT rejected (`NVDM_TYPE_COT`)** | Non-zero `errorCode` in `NV_PSEC_MSGQ_*` (`0x840c80/84`) or target mask stuck | Check `NV_PGSP_FALCON_HWCFG2` (`0x1100f4`) `== 0xBADF41xx`; verify `NVDM_PAYLOAD_COT` `version=2`, `size=860` | Wrong `GspRmFmcGfwProdSigned_GB20B` hash/sig/pubkey, unaligned unprotected sysmem PA, or stale `frtsVidmemSize != 0`. |
| **GSP-FMC / WPR2 validation failure** | Lockdown release timeout (`0x1100f4` bit 13 stays `1`) | Read `NV_PGSP_FALCON_MAILBOX0` (`0x110040`) & `MAILBOX1` (`0x110044`); check `WPR2_ADDR_HI` (`0x001FA828`) | Non-zero `MAILBOX0` reports 8-bit FMC error; verify `GspFwWprMeta` `magic`/`revision`, zeroed `vgaWorkspaceSize`/`pmuReservedSize`/`nonWprHeapSize`, and `MAILBOX0/1` `bootArgs` PA. |
| **GSP-RM `msgqRxLink` 4 s timeout** | `GspStatusQueueInit` returns `NV_ERR_TIMEOUT` (`0x65`) | Inspect Status Queue `+0x00..+0x1F` (`version==0`, `msgSize==4096`, `entryOff==4096`); check `WFL0` (`0x110094`) | GSP crashed before linking Status Queue, or `LibosMemoryRegionInitArgument` omitted `"LOGINIT"` at index `0` or `"RMARGS"`. Inspect CrashCat via `WFL0`. |
| **ARM64 DMA / Coherency Stall** | `GspMsgQueueReceiveStatus` stays `NV_WARN_NOTHING_TO_DO` or sees corrupt checksum | Compare `pTheirTxHdr->writePtr` vs `rxReadPtr`; verify `SMMUv3` IOMMU mapping of `pSharedMemDesc` | Missing `DMB ST` before `writePtr` update (`message_queue_cpu.c:576`), missing `DMB SY` before polling (`kernel_gsp.c:1806`), or mismatched `Non-Cacheable` vs `CACHED` mapping (`message_queue_cpu.c:233`). |
| **Ring Wrap / Checksum Corruption** | `NV_ERR_INVALID_DATA` (`Bad checksum`) or `Bad sequence number` | Verify 8-byte zero-padding, `_checkSum32 == 0` over whole packet, `elemCount = ceil(msgLen/4096)`, `writePtr < 63` | Writer omitted 8 B zero-padding before `_checkSum32()`, allowed `> 62` in-flight slots, or desynchronized `txSeqNum`/`rxSeqNum`. |
| **`VRPC` Format Rejection** | `rpc_result == 0xFF100002` (`INVALID_MESSAGE_FORMAT`) or `0xFF100001` (`UNKNOWN_FUNCTION`) | Inspect `header_version == 0x03000000`, `signature == 0x43505256`, `length == 32 + paramLength`, `rpc_result == 0xFFFFFFFF` | `length` omitted 32 B header, missing pre-boot `GSP_SET_SYSTEM_INFO` (`fn 72`) / `SET_REGISTRY` (`fn 73`), or payload `> 65,488` B sent without `CONTINUATION_RECORD` (`fn 71`). |
| **RPC Timeout (Xid 119) / Lost `SWGEN0`** | Timeout after `1.5x` default timeout; `3` consecutive timeouts mark device for reset | Check `NV_PGSP_QUEUE_HEAD(0)` (`0x110c00`) doorbell, `IRQSTAT` (`0x110008`), `bInLockdown`, `pWatchdogReport` | Driver cleared `SWGEN0` *after* draining instead of *before* draining (`kernel_gsp_tu102.c:1194`), touched GSP PRI during lockdown (`0x101c`), or GSP hung inside an engine/channel op (`STOP_CHANNEL`). |
| **GSP Exception / Panic (Xid 120)** | Falcon `_HALT` (`0x110008` bit 4) | Follow `WFL0` (`0x110094`) -> `WFL1` -> `4,096` B CrashCat queue (`"LIBOS3.1"`), decode `sourceCause`, `sourcePc`, `xcause`, `xtval` | Unhandled RISC-V exception/panic/watchdog in LIBOS3; GPU reset required (`gpuMarkDeviceForReset`). |
