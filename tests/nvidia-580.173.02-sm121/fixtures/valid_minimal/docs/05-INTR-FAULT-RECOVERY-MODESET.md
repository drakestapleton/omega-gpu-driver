# 05 — Interrupts, Faults, Recovery & Modeset

## Interrupts, Faults & Recovery

- OS ISR `nvidia_isr` (`KO:/nvidia/nv.c:2`) dispatches into RM `rm_isr` (`KO:/nvidia/unix_intr.c:2`).
- `intr_gb202.c` initializes the interrupt tree and `SwIntr` (`EXT:/src/nvidia/src/kernel/gpu/intr/arch/blackwell/intr_gb202.c:1-2`).
- Security fault recovery runs `gpuHandleSecFault_GB20B` (`EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:8`).
- `KernelRc`, `NvDebugDump`, and `NVA06F_CTRL_CMD_STOP_CHANNEL` handle channel timeouts (`EXT:/src/nvidia/src/kernel/gpu/rc/kernel_rc.c:1-2`).
- UVM fault handling runs `uvm_gpu_replayable_faults_isr_lock` (`KO:/nvidia-uvm/uvm_gpu_isr.c:2`).

## nvidia-modeset & nvidia-drm

- `nvkms.c` exposes `nvKmsOpen` (`KO:/nvidia-modeset/nvkms.c:2`).
- `nvidia-drm-drv.c` wires `GEM` (`nv_drm_gem_object_init`), `fence` (`nv_drm_fence_context_create`), and `KMS` `modeset` (`KO:/nvidia-drm/nvidia-drm-drv.c:2-4`).
- On `spark`, `zz-nvidia-drm-override.conf` sets `modeset=0` (`KO:/nvidia-drm/nvidia-drm-drv.c:4`).

## Live spark Runtime Grounding

- `lspci` shows `000f:01:00.0` `10de:2e12` with `BAR0` 64 MiB and `iommu_group` 20; `sysfs` `resource` matches.
- `lsmod` shows `nvidia_uvm` when bound, `/proc/driver/nvidia/params` reports `EnableGpuFirmware=18`, `uvm_ats_mode=1` (`KO:/nvidia-uvm/uvm_ats.c:2`), and `modinfo` reports `580.173.02` (`KO:/nvidia/nv-reg.h:2`).
- Cross-reference [Master Map](README.md#omega-driver-troubleshooting-index).
