# NVIDIA 580.173.02 SM121 (GB20B / GB10) Master Map

## Source Tree & Module Inventory

- DKMS kernel-open tree on `spark`: `/usr/src/nvidia-580.173.02/` (includes prebuilt `nv-kernel.o_binary` and `nv-modeset-kernel.o_binary`).
- Full upstream `open-gpu-kernel-modules` tree on `spark`: `~/workspace/_ext/open-gpu-kernel-modules-580.173.02/`.
- Five open kernel modules: `nvidia`, `nvidia-uvm`, `nvidia-modeset`, `nvidia-drm`, `nvidia-peermem`.
- PCI device `10de:2e12` at `000f:01:00.0`, `BOOT_0=0x1bb000a1`, `BOOT_42=0x1bba1000`, `BAR0` 64 MiB (zero BAR1 VRAM).
- Driver version `580.173.02` with `EnableGpuFirmware=18` (`KO:/nvidia/nv-reg.h:2`), `uvm_ats_mode=1` (`KO:/nvidia-uvm/uvm_ats.c:2`), and `modeset=0` (`KO:/nvidia-drm/nvidia-drm-drv.c:4`).
- Address widths: 41-bit PA and 40-bit DMA (`EXT:/src/nvidia/src/kernel/gpu/mmu/arch/blackwell/kern_gmmu_gb100.c:2..3`).
- Clean-room metadata hash example (SHA-256): `32cb7cf3e77f97e92f6e92135939ccb3ba382748144569c0dfccf3338d43d963`.

## Subsystem Index

1. [HAL, PCI, Bus & Power](01-HAL-PCI-BUS-POWER.md#chip-identity--nvoc-hal) (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:3`)
2. [GSP-RM Boot & RPC](02-GSP-BOOT-AND-RPC.md#gsp-rm-boot--sec2-cot) (`EXT:/src/nvidia/src/kernel/gpu/gsp/arch/blackwell/kernel_gsp_gb10b.c:1`)
3. [Memory, GMMU & UVM](03-MEMORY-GMMU-UVM.md#zero-fb-memory--gmmu) (`EXT:/src/nvidia/src/kernel/gpu/mem_mgr/arch/blackwell/mem_mgr_gb10b_phys.c:1`)
4. [FIFO, Channels & Engines](04-FIFO-CHANNELS-ENGINES.md#fifo-runlists--channels) (`OMG:/native/gpu/context.om:2`)
5. [Interrupts, Faults & Modeset](05-INTR-FAULT-RECOVERY-MODESET.md#interrupts-faults--recovery) (`EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc.c:1`)

## Omega Driver Troubleshooting Index

- Diagnostic checks on `spark`: `lspci -nn -s 000f:01:00.0`, `lsmod` (`nvidia_uvm`), `/proc/driver/nvidia/params`, `sysfs` `iommu_group`/`resource`, `modinfo`, `dmesg`.
- Troubleshooting `NV_ERR_TIMEOUT` and `NV_ERR_NO_MEMORY` maps back to GSP RPC and channel runlist state.
- Safety warning: Do NOT run `rmmod nvidia`, do NOT write `/sys/firmware/efi/efivars`, and do NOT trigger FLR via `echo 1 > /sys/bus/pci/devices/000f:01:00.0/reset`.

```sh
# DO NOT run rmmod nvidia on live spark
lspci -nn -s 000f:01:00.0
```
