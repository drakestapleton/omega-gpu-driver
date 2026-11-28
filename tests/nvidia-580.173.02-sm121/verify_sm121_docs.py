#!/usr/bin/env python3
"""4-Tier E2E Verification Suite for NVIDIA 580.173.02 SM121 (GB20B/GB10) Docs.

Read-only verifier checking:
  - Tier 1: Deliverable presence/non-triviality & F1-F13 opaque-box concept coverage.
  - Tier 2: Citation syntax/density, local OMG: checks, batched read-only ssh spark KO:/EXT: checks.
  - Tier 3: Code-fence-aware markdown links/GFM anchors, runtime grounding/contradictions,
            and adaptive live spark runtime verification.
  - Tier 4: Clean-room payload/binary/disassembly audit, negation-aware safety scan,
            and zero forbidden model references.

Exit codes:
  0 = All selected tiers passed
  1 = Verification, clean-room, missing-docs, or self-test failure
  2 = SSH transport failure when --skip-ssh is not set
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import Any, Callable, Sequence

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DOCS_REL = Path("docs") / "nvidia-580.173.02-sm121"
MAX_LINE_RANGE_SPAN = 1500
MAX_BINDATA_RANGE_SPAN = 30000
BINDATA_RELPATH_RE = re.compile(r"(?:^|/)g_bindata_[^/]+\.c$")


def resolve_omg_root(repo_root: Path, omg_root: Path | str | None = None) -> Path:
    """Resolve the omega-helix root holding OMG:/native/gpu/*.om sources."""
    if omg_root is not None:
        return Path(omg_root).resolve()
    env_root = os.environ.get("SM121_OMG_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    candidates = [
        repo_root,
        repo_root.parent / "omega-helix",
        Path.home() / "workspace" / "omega-helix",
        Path.home() / "developer" / "omega-helix",
    ]
    for cand in candidates:
        if (cand / "native" / "gpu").is_dir():
            return cand.resolve()
    return repo_root


REQUIRED_DOCS: tuple[str, ...] = (
    "README.md",
    "01-HAL-PCI-BUS-POWER.md",
    "02-GSP-BOOT-AND-RPC.md",
    "03-MEMORY-GMMU-UVM.md",
    "04-FIFO-CHANNELS-ENGINES.md",
    "05-INTR-FAULT-RECOVERY-MODESET.md",
)

SPARK_KO_ROOT = "/usr/src/nvidia-580.173.02"
SPARK_EXT_ROOT = os.environ.get(
    "SM121_SPARK_EXT_ROOT", "~/workspace/_ext/open-gpu-kernel-modules-580.173.02"
)

CITATION_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?P<root>KO|EXT|OMG):/"
    r"(?P<relpath>[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*):"
    r"(?P<lines>\d+(?:(?:-|\.\.)\d+)?(?:,\s*\d+(?:(?:-|\.\.)\d+)?)*)"
    r"(?![A-Za-z0-9_/-])"
)

RAW_ROOT_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?P<root>KO|EXT|OMG):/(?P<relpath>[A-Za-z0-9._/-]+)"
)

GENERIC_EXCLUSIONS: frozenset[str] = frozenset(
    {
        "BAR0",
        "BAR1",
        "BAR2",
        "MMIO",
        "PCI",
        "PCIE",
        "PCIe",
        "GB20B",
        "GB10",
        "GB10B",
        "GB202",
        "GB100",
        "GB10X",
        "SM121",
        "NVIDIA",
        "GPU",
        "GSP",
        "RM",
        "CPU",
        "DMA",
        "ATS",
        "PASID",
        "UVM",
        "RPC",
        "HAL",
        "IRQ",
        "MSI",
        "MSIX",
        "FIFO",
        "USERD",
        "GPFIFO",
        "WPR",
        "WPR2",
        "SEC2",
        "FALCON",
        "HFRP",
        "SPDM",
        "KMS",
        "GEM",
        "DRM",
        "RDMA",
        "UEFI",
        "SPI",
        "FLR",
        "IOMMU",
        "SYSFS",
        "PROCFS",
        "MODINFO",
        "LSMOD",
        "LSPCI",
        "KO",
        "EXT",
        "OMG",
        "TODO",
        "NOTE",
        "SEE",
        "LINE",
        "FILE",
        "BITS",
        "BIT",
        "TRUE",
        "FALSE",
        "NULL",
        "VOID",
        "CONST",
        "STATIC",
        "STRUCT",
        "INT",
        "UINT",
        "ULONG",
        "UCHAR",
        "BOOL",
        "ELF",
        "ABI",
        "API",
        "SDK",
        "DKMS",
        "UUID",
        "DEV",
        "SYS",
        "PROC",
        "README",
        "SSH",
        "JSON",
        "SPARK",
        "LINUX",
        "UBUNTU",
        "AARCH64",
        "ARM64",
        "BLACKWELL",
        "GRACE",
        "NVOC",
        "MIB",
        "GIB",
        "KIB",
        "TIB",
        "PIB",
        "EIB",
        "HZ",
        "KHZ",
        "MHZ",
        "GHZ",
    }
)

CITATION_STOPWORDS: frozenset[str] = frozenset(
    {
        "and",
        "or",
        "vs",
        "see",
        "also",
        "at",
        "in",
        "on",
        "of",
        "to",
        "for",
        "via",
        "with",
        "from",
        "by",
        "the",
        "as",
        "per",
        "both",
        "into",
        "an",
        "is",
        "are",
        "was",
        "were",
        "it",
        "its",
        "that",
        "this",
        "these",
        "those",
        "contrasted",
        "against",
        "paired",
        "line",
        "lines",
        "file",
        "files",
    }
)

FILE_EXT_SUFFIXES: tuple[str, ...] = (
    ".c",
    ".h",
    ".om",
    ".md",
    ".py",
    ".sh",
    ".mk",
    ".conf",
    ".o_binary",
    ".ko",
    ".txt",
    ".json",
)

# Tier 1 Opaque-Box Concept Matrix (F1..F13)
# Each feature specifies target doc(s) and ALL_OF groups, where each group is ANY_OF regexes.
FEATURE_MATRIX: dict[str, tuple[tuple[str, ...], list[tuple[str, list[str]]]]] = {
    "F1": (
        ("README.md",),
        [
            ("ko_source_tree", [r"/usr/src/nvidia-580\.173\.02"]),
            ("open_gpu_kernel_modules", [r"open-gpu-kernel-modules"]),
            ("ext_source_tree", [r"open-gpu-kernel-modules-580\.173\.02"]),
            ("nv_kernel_o_binary", [r"nv-kernel\.o_binary"]),
            ("nv_modeset_kernel_o_binary", [r"nv-modeset-kernel\.o_binary"]),
            ("mod_nvidia", [r"\bnvidia(?:\.ko)?\b(?![_-])"]),
            ("mod_nvidia_uvm", [r"\bnvidia-uvm\b"]),
            ("mod_nvidia_modeset", [r"\bnvidia-modeset\b"]),
            ("mod_nvidia_drm", [r"\bnvidia-drm\b"]),
            ("mod_nvidia_peermem", [r"\bnvidia-peermem\b"]),
        ],
    ),
    "F2": (
        ("01-HAL-PCI-BUS-POWER.md",),
        [
            ("boot_0", [r"\bBOOT_0\b", r"(?i)0x1bb000a1"]),
            ("boot_42", [r"\bBOOT_42\b", r"(?i)0x1bba1000"]),
            ("pci_id_2e12", [r"(?i)0x2e12", r"(?i)10de:2e12"]),
            ("halvaridx_or_74", [r"\bHalVarIdx\b", r"\b74\b"]),
            ("gb20b", [r"\bGB20B\b"]),
            ("gb10b", [r"\bGB10B\b"]),
            ("gb202", [r"\bGB202\b"]),
            ("gb100_or_gb10x", [r"\bGB100\b", r"\bGB10X\b"]),
            ("children_present_gb20b", [r"gpuChildrenPresent_GB20B", r"gpuGetChildrenPresent_GB20B"]),
            ("pdb_prop_gpu", [r"PDB_PROP_GPU_"]),
            ("rm_ioctl", [r"NV_ESC_RM_", r"\brm_ioctl\b", r"\bnvidia_ioctl\b"]),
        ],
    ),
    "F3": (
        ("01-HAL-PCI-BUS-POWER.md",),
        [
            ("pci_probe_table", [r"\bnv_pci_probe\b", r"nv-pci\.c", r"nv-pci-table\.c"]),
            ("kernel_bif", [r"\bKernelBif\b", r"kernel_bif_gb10b"]),
            ("kernel_bus_bar0", [r"\bKernelBus\b", r"kern_bus_gb10b", r"\bBAR0\b"]),
            ("xtl_pcfg_hdr", [r"dev_xtl_ep_pcfg_gpu\.h"]),
            ("platform_bpmp_clk", [r"nv-platform\.c", r"nv-bpmp\.c", r"nv-clk\.c", r"\bBPMP\b"]),
        ],
    ),
    "F4": (
        ("01-HAL-PCI-BUS-POWER.md",),
        [
            ("gpu_power_on", [r"gpuPowerOn_GB20B"]),
            ("gpu_power_off", [r"gpuPowerOff_GB20B"]),
            ("kernel_hfrp", [r"\bKernelHFRP\b", r"kernel_hfrp\.c", r"\bkhfrp\b"]),
            ("timer_gb10b", [r"timer_gb10b\.c", r"\bOBJTMR\b"]),
            ("pm_s0ix_flr", [r"\bS0ix\b", r"\bDynamicPowerManagement\b", r"Runtime D3", r"\bFLR\b"]),
        ],
    ),
    "F5": (
        ("02-GSP-BOOT-AND-RPC.md",),
        [
            ("kernel_sec2", [r"\bKernelSec2\b", r"kernel_sec2_gb20b"]),
            ("kernel_gsp", [r"\bKernelGsp\b", r"kernel_gsp_gb10b", r"kernel_gsp_gb202"]),
            ("kernel_falcon", [r"\bKernelFalcon\b", r"kernel_falcon_gb202", r"dev_falcon_v4\.h"]),
            ("spdm", [r"(?i)\bspdm\b"]),
            ("confidential_compute", [r"ConfidentialCompute"]),
            ("wpr2", [r"PREINITIALIZED_WPR_REGION", r"\bWPR2\b", r"kgspPopulateWprMeta"]),
            ("fw_chip_family", [r"gsp_ga10x", r"NV_FIRMWARE_CHIP_FAMILY_GB20Y"]),
        ],
    ),
    "F6": (
        ("02-GSP-BOOT-AND-RPC.md",),
        [
            ("msg_queue_cpu", [r"message_queue_cpu\.c", r"GspMsgQueueSendCommand"]),
            ("rpc_send", [r"rpc\.c", r"rpcSendMessage", r"g_rpc_private\.h"]),
            ("gsp_logs_crashcat", [r"\bLOGINIT\b", r"\bLOGRM\b", r"\bLOGKRNL\b", r"(?i)\bcrashcat\b"]),
        ],
    ),
    "F7": (
        ("03-MEMORY-GMMU-UVM.md",),
        [
            ("zero_fb", [r"ZERO_FB"]),
            ("ats_supported", [r"ATS_SUPPORTED"]),
            ("pa_width_41", [r"\b41\b"]),
            ("dma_width_40", [r"\b40\b"]),
            (
                "addr_width_hal",
                [
                    r"gpuarchGetSystemPhysAddrWidth",
                    r"gpuarchGetDmaAddrWidth",
                    r"NV_CHIP_EXTENDED_SYSTEM_PHYSICAL_ADDRESS_BITS",
                ],
            ),
            ("mem_mgr_gb10b_gb20b", [r"mem_mgr_gb10b_phys\.c", r"mem_mgr_gb20b"]),
            ("kern_mem_sys", [r"kern_mem_sys_gb10b\.c"]),
            ("kern_gmmu", [r"kern_gmmu_gb100\.c", r"kern_gmmu_fmt_gb10x\.c", r"dev_mmu\.h"]),
            ("dmabuf", [r"nv-dmabuf\.c", r"\bdma_buf\b", r"DMA-BUF"]),
        ],
    ),
    "F8": (
        ("03-MEMORY-GMMU-UVM.md",),
        [
            ("uvm_blackwell", [r"uvm_blackwell"]),
            ("uvm_blackwell_integrated", [r"uvm_hal_mmu_mode_blackwell_integrated"]),
            ("uvm_fault_isr", [r"uvm_gpu_isr\.c", r"replayable_faults"]),
            ("uvm_ats", [r"\buvm_ats\b"]),
            ("uvm_hmm_or_ats_mode", [r"\buvm_hmm\b", r"\buvm_ats_mode\b"]),
            ("nvidia_peermem", [r"nvidia-peermem", r"ib_register_peer_memory_client", r"peer_mem"]),
        ],
    ),
    "F9": (
        ("04-FIFO-CHANNELS-ENGINES.md",),
        [
            ("fifo_channel_gb", [r"kernel_fifo_gb10b\.c", r"kernel_fifo_gb202\.c", r"kernel_channel_gb10b\.c"]),
            ("runlist", [r"dev_runlist\.h", r"(?i)\brunlist\b"]),
            ("userd", [r"\bUSERD\b"]),
            ("gpfifo", [r"\bGPFIFO\b"]),
            ("doorbell_token", [r"(?i)\bdoorbell\b", r"WorkSubmitToken"]),
            ("kernel_ce", [r"kernel_ce_gb20b\.c", r"dev_ce_base\.h"]),
            (
                "kernel_graphics",
                [r"kgraphics_gb100\.c", r"kgrmgr_gb10b\.c", r"kgrmgr_gb100\.c", r"kernel_graphics\.c", r"\bKernelGraphics\b"],
            ),
            ("kernel_hwpm", [r"kern_hwpm_gb20b\.c"]),
            ("nv_gpu_ops", [r"nv_gpu_ops\.c"]),
            ("omg_crosswalk", [r"OMG:/native/gpu/", r"native/gpu/context\.om"]),
        ],
    ),
    "F10": (
        ("05-INTR-FAULT-RECOVERY-MODESET.md",),
        [
            ("nvidia_isr", [r"\bnvidia_isr\b"]),
            ("rm_isr", [r"\brm_isr\b"]),
            ("intr_gb202", [r"intr_gb202\.c"]),
            ("sw_intr", [r"\bSwIntr\b"]),
            ("sec_fault_gb20b", [r"gpuHandleSecFault_GB20B"]),
            ("kernel_rc", [r"\bKernelRc\b"]),
            ("nv_debug_dump", [r"\bNvDebugDump\b"]),
            ("stop_channel", [r"NVA06F_CTRL_CMD_STOP_CHANNEL"]),
        ],
    ),
    "F11": (
        ("05-INTR-FAULT-RECOVERY-MODESET.md",),
        [
            ("nvkms_files", [r"nvkms\.c", r"nvkms-kapi\.c", r"nvidia-modeset-linux\.c"]),
            ("nvidia_drm_files", [r"nvidia-drm-drv\.c", r"nvidia-drm\.c"]),
            ("gem", [r"\bGEM\b"]),
            ("fence", [r"(?i)\bfence\b"]),
            ("kms_or_modeset", [r"\bKMS\b", r"(?i)\bmodeset\b"]),
            ("modeset_zero", [r"modeset\s*=\s*0", r"modeset[^\n]{0,20}\b0\b"]),
        ],
    ),
    "F12": (
        ("05-INTR-FAULT-RECOVERY-MODESET.md", "README.md"),
        [
            ("lspci", [r"\blspci\b"]),
            ("pci_bdf", [r"000f:01:00\.0"]),
            ("pci_dev_id", [r"(?i)10de:2e12"]),
            ("lsmod", [r"\blsmod\b"]),
            ("nvidia_uvm_lsmod", [r"\bnvidia_uvm\b"]),
            ("proc_driver_nvidia", [r"/proc/driver/nvidia"]),
            ("enable_gpu_fw", [r"EnableGpuFirmware"]),
            ("sysfs_iommu_resource", [r"\biommu_group\b", r"\bsysfs\b", r"\bresource\b"]),
            ("modinfo_or_dmesg", [r"\bmodinfo\b", r"\bdmesg\b"]),
        ],
    ),
    "F13": (
        ("README.md",),
        [
            ("link_01", [r"01-HAL-PCI-BUS-POWER\.md"]),
            ("link_02", [r"02-GSP-BOOT-AND-RPC\.md"]),
            ("link_03", [r"03-MEMORY-GMMU-UVM\.md"]),
            ("link_04", [r"04-FIFO-CHANNELS-ENGINES\.md"]),
            ("link_05", [r"05-INTR-FAULT-RECOVERY-MODESET\.md"]),
            (
                "troubleshooting_index",
                [r"(?i)troubleshoot", r"(?i)diagnostic", r"NV_ERR_TIMEOUT", r"NV_ERR_NO_MEMORY"],
            ),
        ],
    ),
}

# Tier 4 regexes
FORBIDDEN_MODEL_RE = re.compile(r"(?i)\b" + "clau" + r"de[-_a-z0-9]*")

HEX_BYTE_ARRAY_COMMA_RE = re.compile(r"(?:\b0x[0-9a-fA-F]{2}\s*,\s*){15,}0x[0-9a-fA-F]{2}\b")
HEX_BYTE_COMMA_CHUNK_RE = re.compile(r"(?:\b0x[0-9a-fA-F]{2}\s*,\s*){2,}0x[0-9a-fA-F]{2}\b")
HEX_BYTE_TOKEN_RE = re.compile(r"\b0x[0-9a-fA-F]{2}\b")
HEX_BYTE_ARRAY_SPACE_RE = re.compile(r"(?:\b[0-9a-fA-F]{2}[ \t]+){15,}[0-9a-fA-F]{2}\b")
LONG_HEX_BLOB_RE = re.compile(r"\b(?:0x)?[0-9a-fA-F]{130,}\b")
HEX_64_LINE_RE = re.compile(r"^[0-9a-fA-F]{64}$")
HASH_LABEL_RE = re.compile(r"(?i)\b(?:sha[-_]?256|hash|digest|checksum)\b")
XXD_LINE_RE = re.compile(r"^\s*(?:0x)?[0-9a-fA-F]{4,8}:\s+(?:[0-9a-fA-F]{2,8}\s+){4,}")
HEX_DWORD_ARRAY_RE = re.compile(r"(?:\b0x[0-9a-fA-F]{8}\s*,\s*){15,}0x[0-9a-fA-F]{8}\b")
BASE64_BLOB_LINE_RE = re.compile(r"^[A-Za-z0-9+/]{116,}[A-Za-z0-9+/=]{4}$")
BASE64_76_LINE_RE = re.compile(r"^[A-Za-z0-9+/]{64,119}={0,2}$")
BASE64_SINGLE_LONG_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])[A-Za-z0-9+/]{116,}[A-Za-z0-9+/=]{4}(?![A-Za-z0-9_./-])"
)
ELF_MAGIC_HEX_RE = re.compile(r"(?i)(?:\b0x7f\s*,?\s*0x45\s*,?\s*0x4c\s*,?\s*0x46\b|\b7f\s+45\s+4c\s+46\b)")
ELF_MAGIC_B64_RE = re.compile(r"f0VMRg[A-Za-z0-9+/=]{20,}")
RAW_DISASM_LINE_RE = re.compile(
    r"^\s*(?:0x)?[0-9a-fA-F]{4,16}:\s+(?:[0-9a-fA-F]{2,8}\s+){1,8}(?:[a-zA-Z][a-zA-Z0-9_.]{1,14})\b"
    r"|^\s*/\*\s*[0-9a-fA-F]{4,}\s*\*/\s*[A-Za-z][A-Za-z0-9_.]+"
    r"|^\s*(?:0x)?[0-9a-fA-F]{4,}:\s+(?:/\*\s*[0-9a-fA-F]{4,}\s*\*/\s*)?[A-Za-z][A-Za-z0-9_.]*\b"
)

PROHIBITION_RE = re.compile(
    r"(?i)\b(do\s+not|don't|never|forbidden|prohibited|must\s+not|avoid|quarantined|unsafe)\b"
)
FENCE_COMMENT_NEGATION_RE = re.compile(r"(?i)(?:#|//)\s*(?:DO\s+NOT|NEVER|FORBIDDEN|MUST\s+NOT)\b")

FORBIDDEN_SAFETY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("UEFI_EFIBOOTMGR", re.compile(r"\befibootmgr\b")),
    ("SPI_FLASHROM", re.compile(r"\bflashrom\b")),
    ("FWUPDMGR", re.compile(r"\bfwupdmgr\b")),
    ("EFIVARS_PATH", re.compile(r"/sys/firmware/efi/efivars\b")),
    ("EFI_BOOT_PATH", re.compile(r"/boot/efi/EFI(?:/|\b)")),
    ("MTD_DEV_PATH", re.compile(r"/dev/mtd\d*\b")),
    ("SPIDEV_PATH", re.compile(r"/dev/spidev[^\s`'\"]*")),
    (
        "RMMOD_NVIDIA",
        re.compile(
            r"\b(?:rmmod\s+(?:-\S+\s+)*|modprobe\s+(?:-\S+\s+)*(?:-r\S*|--remove)\s+(?:-\S+\s+)*)nvidia(?:[_-](?:uvm|modeset|drm|peermem))?\b"
        ),
    ),
    (
        "PCIE_FLR_WRITE",
        re.compile(r"(?:>|tee\s+(?:-a\s+)?|dd\b[^\n]*\bof=)\s*/sys/bus/pci/devices/[^\s`'\"]+/reset\b"),
    ),
    ("PCIE_REMOVE_WRITE", re.compile(r"/sys/bus/pci/devices/[^/\s`'\"]+/remove\b")),
    ("ECHO_RESET_WRITE", re.compile(r"\becho\s+1\s*>\s*[^\s`'\"]*/reset\b")),
)


@dataclasses.dataclass
class Citation:
    doc: str
    doc_line: int
    root: str
    relpath: str
    raw_lines: str
    ranges: list[tuple[int, int]]
    tokens_p1: list[str]
    tokens_p2: list[str]
    raw_match: str


@dataclasses.dataclass
class TierResult:
    tier: int
    name: str
    passed: bool
    status: str
    errors: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    warnings: list[str] = dataclasses.field(default_factory=list)
    details: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclasses.dataclass
class VerificationReport:
    passed: bool
    exit_code: int
    docs_dir: str
    repo_root: str
    tiers_run: list[int]
    skip_ssh: bool
    ssh_status: str
    tier_results: dict[int, TierResult]
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "exit_code": self.exit_code,
            "docs_dir": self.docs_dir,
            "repo_root": self.repo_root,
            "tiers_run": self.tiers_run,
            "skip_ssh": self.skip_ssh,
            "ssh_status": self.ssh_status,
            "tier_results": {str(k): v.to_dict() for k, v in self.tier_results.items()},
            "summary": self.summary,
        }


# ---------------------------------------------------------------------------
# Helpers: Code-fence stripping, GFM slugs, token extraction, citation checks
# ---------------------------------------------------------------------------

def strip_code_spans_preserving_lines(text: str) -> tuple[str, list[bool]]:
    """Return text with fenced code blocks & inline code spans replaced by spaces,
    preserving exact newline positions, plus per-line in_fence booleans.
    """
    lines = text.splitlines(keepends=True)
    out_lines: list[str] = []
    in_fence_per_line: list[bool] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in lines:
        stripped = line.lstrip()
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                in_fence_per_line.append(True)
                out_lines.append("\n" if line.endswith("\n") else "")
                continue
            elif marker[0] == fence_char and len(marker) >= fence_len and stripped[len(marker):].strip() == "":
                in_fence = False
                fence_char = ""
                fence_len = 0
                in_fence_per_line.append(True)
                out_lines.append("\n" if line.endswith("\n") else "")
                continue

        if in_fence:
            in_fence_per_line.append(True)
            out_lines.append("\n" if line.endswith("\n") else "")
            continue

        in_fence_per_line.append(False)
        # Strip inline backtick code spans while preserving newlines
        line_body = line[:-1] if line.endswith("\n") else line
        nl = "\n" if line.endswith("\n") else ""
        cleaned_chars = list(line_body)
        idx = 0
        n = len(line_body)
        while idx < n:
            if line_body[idx] == "`":
                end_ticks = idx
                while end_ticks < n and line_body[end_ticks] == "`":
                    end_ticks += 1
                tick_count = end_ticks - idx
                close_pos = line_body.find("`" * tick_count, end_ticks)
                if close_pos != -1:
                    # Ensure exact closing tick run length isn't longer only if single; simple GFM span
                    for j in range(idx, close_pos + tick_count):
                        cleaned_chars[j] = " "
                    idx = close_pos + tick_count
                    continue
                idx = end_ticks
            else:
                idx += 1
        out_lines.append("".join(cleaned_chars) + nl)

    return "".join(out_lines), in_fence_per_line


def gfm_slugify_variants(heading_text: str) -> tuple[str, str]:
    """Return (exact_gfm_slug, collapsed_hyphen_slug) for a markdown heading."""
    s = heading_text.strip()
    s = re.sub(r"\s+#+\s*$", "", s)
    # Replace [label](url) -> label
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    # Preserve intra-word underscores and underscores inside backticks; strip markdown emphasis only
    parts: list[str] = []
    for seg in re.split(r"(`[^`]*`)", s):
        if seg.startswith("`") and seg.endswith("`") and len(seg) >= 2:
            parts.append(seg[1:-1])
        else:
            cleaned = re.sub(r"(\*\*|\*)", "", seg)
            cleaned = re.sub(r"(?<![A-Za-z0-9_])_{1,2}|_{1,2}(?![A-Za-z0-9_])", "", cleaned)
            parts.append(cleaned)
    s = "".join(parts)
    s = s.lower()
    s = re.sub(r"[^a-z0-9 _-]", "", s)
    exact = s.replace(" ", "-")
    collapsed = re.sub(r"-+", "-", exact).strip("-")
    return exact, collapsed


def extract_heading_slugs(md_text: str) -> set[str]:
    """Extract all valid GFM heading anchor slugs (with duplicate -1/-2 suffixes)."""
    slugs: set[str] = set()
    counts: dict[str, int] = {}
    in_fence = False
    fence_char = ""
    fence_len = 0

    for raw_line in md_text.splitlines():
        stripped = raw_line.lstrip()
        fm = re.match(r"^(`{3,}|~{3,})", stripped)
        if fm:
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            elif marker[0] == fence_char and len(marker) >= fence_len and stripped[len(marker):].strip() == "":
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
        if in_fence:
            continue

        hm = re.match(r"^#{1,6}[ \t]+(.+)$", raw_line)
        if not hm:
            continue
        exact, collapsed = gfm_slugify_variants(hm.group(1))
        idx = counts.get(exact, 0)
        counts[exact] = idx + 1
        if idx == 0:
            slugs.add(exact)
            slugs.add(collapsed)
        else:
            slugs.add(f"{exact}-{idx}")
            slugs.add(f"{collapsed}-{idx}")
    return slugs


def _is_priority1_identifier(tok: str) -> bool:
    if not tok or tok in GENERIC_EXCLUSIONS or tok.upper() in GENERIC_EXCLUSIONS:
        return False
    if tok.isdigit() or re.fullmatch(r"0[xX][0-9a-fA-F]+", tok):
        return False
    if "_" in tok:
        return True
    if re.search(r"[a-z][A-Z]", tok):
        return True
    if re.fullmatch(r"(?:NV|OBJ)[A-Z0-9_]{2,}", tok):
        return True
    if re.fullmatch(r"nv[a-z]{2,}[a-z0-9]*", tok):
        return True
    return False


def _extract_tokens_from_slice(slice_text: str) -> tuple[list[str], list[str]]:
    # Strip markdown link targets [label](url) -> label so anchor slugs aren't treated as symbols
    cleaned = re.sub(r"\[([^\]]*)\]\([^)]+\)", r" \1 ", slice_text)
    # Strip file path / filename mentions so filenames aren't mistaken for symbols inside the file
    cleaned = re.sub(
        r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+",
        " ",
        cleaned,
    )
    for ext in FILE_EXT_SUFFIXES:
        cleaned = re.sub(rf"\b[A-Za-z0-9_-]+{re.escape(ext)}\b", " ", cleaned)

    p1: list[str] = []
    seen_p1: set[str] = set()

    # Check backticked identifiers first
    for m in re.finditer(r"`([A-Za-z_][A-Za-z0-9_]{2,})`", cleaned):
        tok = m.group(1)
        if tok not in GENERIC_EXCLUSIONS and tok.upper() not in GENERIC_EXCLUSIONS:
            if not re.fullmatch(r"0[xX][0-9a-fA-F]+", tok) and tok not in seen_p1:
                seen_p1.add(tok)
                p1.append(tok)

    # Check general code-like identifiers in the slice
    for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\b", cleaned):
        tok = m.group(1)
        if _is_priority1_identifier(tok) and tok not in seen_p1:
            seen_p1.add(tok)
            p1.append(tok)

    # Priority-2 hex constants (used only when p1 is empty)
    p2: list[str] = []
    seen_p2: set[str] = set()
    for m in re.finditer(r"\b0[xX]([0-9a-fA-F]{2,})\b", cleaned):
        hex_raw = "0x" + m.group(1)
        norm = m.group(1).lower().lstrip("0") or "0"
        if norm not in seen_p2:
            seen_p2.add(norm)
            p2.append(hex_raw)

    return p1, p2


CLAUSE_SEP_RE = re.compile(
    r";|\|"
    r"|(?<=[A-Za-z0-9`)\"'])\.\s+(?=[A-Z`*([])"
    r"|,\s+(?:and|or|while|whereas|but)\s+"
)


def _trim_leading_unmatched_close_paren(text: str) -> str:
    depth = 0
    cut = 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                depth = 0
                cut = i + 1
    return text[cut:] if cut else text


def _trim_trailing_unmatched_open_paren(text: str) -> str:
    depth = 0
    cut = len(text)
    for i in range(len(text) - 1, -1, -1):
        ch = text[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            depth -= 1
            if depth < 0:
                depth = 0
                cut = i
    return text[:cut] if cut < len(text) else text


def _has_substantive_prose(slice_text: str) -> bool:
    rem = re.sub(r"\[([^\]]*)\]\([^)]+\)", r" \1 ", slice_text)
    rem = re.sub(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+", " ", rem)
    for ext in FILE_EXT_SUFFIXES:
        rem = re.sub(rf"\b[A-Za-z0-9_-]+{re.escape(ext)}\b", " ", rem)
    rem = re.sub(r"\b\d+(?:(?:-|\.\.)\d+)?\b", " ", rem)
    words = [w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", rem)]
    return any(w not in CITATION_STOPWORDS and len(w) >= 2 for w in words)


def extract_context_tokens(line_text: str, matches: list[re.Match[str]], idx: int) -> tuple[list[str], list[str]]:
    """Extract Priority-1 identifiers and Priority-2 hex tokens around matches[idx]."""
    m = matches[idx]
    c_start = 0
    for sm in CLAUSE_SEP_RE.finditer(line_text, 0, m.start()):
        if sm.end() > c_start:
            c_start = sm.end()
    c_end = len(line_text)
    for sm in CLAUSE_SEP_RE.finditer(line_text, m.end()):
        c_end = sm.start()
        break

    left_limit = max(c_start, matches[idx - 1].end() if idx > 0 else 0)
    right_limit = min(c_end, matches[idx + 1].start() if idx + 1 < len(matches) else len(line_text))
    left_slice = line_text[left_limit : m.start()]
    right_slice = line_text[m.end() : right_limit]
    if idx > 0 and matches[idx - 1].end() >= c_start:
        left_slice = _trim_leading_unmatched_close_paren(left_slice)
    if idx + 1 < len(matches) and matches[idx + 1].start() <= c_end:
        right_slice = _trim_trailing_unmatched_open_paren(right_slice)

    local_slice = left_slice + " " + right_slice
    p1, p2 = _extract_tokens_from_slice(local_slice)
    if p1 or p2:
        return p1, p2
    if _has_substantive_prose(local_slice):
        return [], []

    # Fallback within enclosing clause [c_start:c_end] (separated by ;, |, sentence boundary, etc.)
    clause_parts: list[str] = []
    cursor = c_start
    for mm in matches:
        if mm.start() >= c_start and mm.end() <= c_end:
            clause_parts.append(line_text[cursor : mm.start()])
            cursor = mm.end()
    clause_parts.append(line_text[cursor:c_end])
    clause_text = " ".join(clause_parts)
    p1, p2 = _extract_tokens_from_slice(clause_text)
    if p1 or p2 or _has_substantive_prose(clause_text):
        return p1, p2

    # If the citation sits in a pure-citation markdown table cell (`| EXT:/foo.c:1 |`),
    # fall back to the full table row minus citation spans.
    if "|" in line_text:
        parts: list[str] = []
        cursor = 0
        for mm in matches:
            parts.append(line_text[cursor : mm.start()])
            cursor = mm.end()
        parts.append(line_text[cursor:])
        return _extract_tokens_from_slice(" ".join(parts))

    return [], []


def max_span_for_relpath(relpath: str) -> int:
    if BINDATA_RELPATH_RE.search(relpath):
        return MAX_BINDATA_RANGE_SPAN
    return MAX_LINE_RANGE_SPAN


def parse_line_ranges(lines_spec: str, relpath: str = "") -> tuple[list[tuple[int, int]], str | None]:
    ranges: list[tuple[int, int]] = []
    max_span = max_span_for_relpath(relpath)
    for raw_part in lines_spec.split(","):
        part = raw_part.strip()
        if ".." in part:
            a, b = part.split("..", 1)
        elif "-" in part:
            a, b = part.split("-", 1)
        else:
            a, b = part, part
        start = int(a)
        end = int(b)
        if start <= 0 or end <= 0:
            return [], f"Line number must be >= 1 (got {part!r})"
        if start > end:
            return [], f"Inverted line range {start} > {end} in {part!r}"
        if (end - start + 1) > max_span:
            return [], f"Line range span {end - start + 1} exceeds max {max_span} in {part!r}"
        ranges.append((start, end))
    return ranges, None


def _token_in_text(tok: str, text: str) -> bool:
    if tok.endswith("_"):
        pat = rf"(?<![A-Za-z0-9_]){re.escape(tok)}"
    else:
        pat = rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])"
    return re.search(pat, text) is not None


def _hex_in_text(hex_tok: str, text: str, allow_decimal: bool = False) -> bool:
    target_hex = hex_tok.lower().removeprefix("0x")
    target_norm = target_hex.lstrip("0") or "0"
    for m in re.finditer(r"\b0[xX]([0-9a-fA-F]+)\b", text):
        found_norm = m.group(1).lower().lstrip("0") or "0"
        if found_norm == target_norm:
            return True
    if allow_decimal:
        val = int(target_hex, 16)
        if val >= 16:
            if re.search(rf"(?<![A-Za-z0-9_]){val}(?![A-Za-z0-9_])", text):
                return True
    return False


def _enclosing_om_fn(lines: Sequence[str], start: int, max_lookback: int = 40) -> str | None:
    low = max(1, start - max_lookback)
    for ln in range(start, low - 1, -1):
        m = re.match(r"^fn\s+([A-Za-z_][A-Za-z0-9_]*)\b", lines[ln - 1])
        if m:
            return m.group(1)
    return None


def verify_citations_against_local_roots(
    citations: Sequence[dict[str, Any]],
    roots: dict[str, Path],
) -> list[dict[str, Any]]:
    """Verify citation paths, line bounds, and Priority-1/2 tokens against local root dirs."""
    file_cache: dict[tuple[str, str], tuple[str | None, list[str]]] = {}
    results: list[dict[str, Any]] = []

    for c in citations:
        cid = c["id"]
        root_key = c["root"]
        relpath = c["relpath"]
        ranges: list[tuple[int, int]] = [tuple(r) for r in c["ranges"]]
        tokens_p1: list[str] = c.get("tokens_p1", [])
        tokens_p2: list[str] = c.get("tokens_p2", [])

        root_dir = roots.get(root_key)
        if root_dir is None:
            results.append(
                {
                    "id": cid,
                    "root": root_key,
                    "relpath": relpath,
                    "ok": False,
                    "status": "UNKNOWN_ROOT",
                    "error": f"Unknown source root {root_key!r}",
                }
            )
            continue

        cache_key = (root_key, relpath)
        if cache_key not in file_cache:
            real_root = os.path.realpath(str(root_dir))
            candidate = os.path.realpath(os.path.join(real_root, relpath))
            if candidate != real_root and not candidate.startswith(real_root + os.sep):
                file_cache[cache_key] = ("PATH_TRAVERSAL", [])
            elif not os.path.isfile(candidate):
                file_cache[cache_key] = ("MISSING_FILE", [])
            else:
                try:
                    with open(candidate, "r", encoding="utf-8", errors="replace") as fh:
                        lines = fh.read().splitlines()
                    file_cache[cache_key] = (None, lines)
                except OSError as exc:
                    file_cache[cache_key] = (f"IO_ERROR: {exc}", [])

        err_kind, lines = file_cache[cache_key]
        if err_kind is not None:
            results.append(
                {
                    "id": cid,
                    "root": root_key,
                    "relpath": relpath,
                    "ok": False,
                    "status": err_kind,
                    "error": f"{err_kind}: {root_key}:/{relpath}",
                }
            )
            continue

        total_lines = len(lines)
        oob = [r for r in ranges if r[0] < 1 or r[1] > total_lines]
        if oob:
            results.append(
                {
                    "id": cid,
                    "root": root_key,
                    "relpath": relpath,
                    "total_lines": total_lines,
                    "ok": False,
                    "status": "LINE_OUT_OF_RANGE",
                    "error": f"Range {oob} out of bounds for {root_key}:/{relpath} (total_lines={total_lines})",
                }
            )
            continue

        max_span = max_span_for_relpath(relpath)
        too_wide = [r for r in ranges if (r[1] - r[0] + 1) > max_span]
        if too_wide:
            results.append(
                {
                    "id": cid,
                    "root": root_key,
                    "relpath": relpath,
                    "total_lines": total_lines,
                    "ok": False,
                    "status": "LINE_RANGE_TOO_WIDE",
                    "error": f"Range {too_wide} exceeds max span {max_span} for {root_key}:/{relpath}",
                }
            )
            continue

        is_om = relpath.endswith(".om")
        seg_data: list[tuple[tuple[int, int], str, str, str | None]] = []
        snippet_lines: list[dict[str, Any]] = []
        seen_ln: set[int] = set()
        for start, end in ranges:
            if (end - start + 1) > MAX_LINE_RANGE_SPAN:
                # Large g_bindata_*.c archive span: verify boundary lines (±3 around start and end)
                seg_strict = lines[start - 1] + "\n" + lines[end - 1]
                s_nb_s, s_nb_e = max(1, start - 3), min(total_lines, start + 3)
                e_nb_s, e_nb_e = max(1, end - 3), min(total_lines, end + 3)
                seg_nearby = (
                    "\n".join(lines[s_nb_s - 1 : s_nb_e])
                    + "\n"
                    + "\n".join(lines[e_nb_s - 1 : e_nb_e])
                )
                for ln in list(range(s_nb_s, s_nb_e + 1)) + list(range(e_nb_s, e_nb_e + 1)):
                    if ln not in seen_ln and len(snippet_lines) < 30:
                        seen_ln.add(ln)
                        snippet_lines.append({"line": ln, "text": lines[ln - 1]})
            else:
                seg_strict = "\n".join(lines[start - 1 : end])
                nb_s = max(1, start - 3)
                nb_e = min(total_lines, end + 3)
                seg_nearby = "\n".join(lines[nb_s - 1 : nb_e])
                for ln in range(nb_s, nb_e + 1):
                    if ln not in seen_ln and len(snippet_lines) < 30:
                        seen_ln.add(ln)
                        snippet_lines.append({"line": ln, "text": lines[ln - 1]})
            enc_fn = _enclosing_om_fn(lines, start) if is_om else None
            seg_data.append(((start, end), seg_strict, seg_nearby, enc_fn))

        if tokens_p1:
            all_strict_tokens: list[str] = []
            all_nearby_tokens: list[str] = []
            failed_segs: list[tuple[int, int]] = []
            used_nearby = False
            for rng, seg_strict, seg_nearby, enc_fn in seg_data:
                ms = [t for t in tokens_p1 if _token_in_text(t, seg_strict)]
                if not ms and is_om and tokens_p2:
                    ms = [h for h in tokens_p2 if _hex_in_text(h, seg_strict, allow_decimal=True)]
                if ms:
                    for t in ms:
                        if t not in all_strict_tokens:
                            all_strict_tokens.append(t)
                else:
                    mn = [t for t in tokens_p1 if _token_in_text(t, seg_nearby) or (enc_fn is not None and t == enc_fn)]
                    if not mn and is_om and tokens_p2:
                        mn = [h for h in tokens_p2 if _hex_in_text(h, seg_nearby, allow_decimal=True)]
                    if mn:
                        used_nearby = True
                        for t in mn:
                            if t not in all_nearby_tokens:
                                all_nearby_tokens.append(t)
                    else:
                        failed_segs.append(rng)

            if not failed_segs and not used_nearby:
                results.append(
                    {
                        "id": cid,
                        "root": root_key,
                        "relpath": relpath,
                        "total_lines": total_lines,
                        "ok": True,
                        "status": "SYMBOL_MATCH",
                        "matched_tokens": all_strict_tokens,
                    }
                )
            elif not failed_segs:
                combined_matched = all_strict_tokens + [t for t in all_nearby_tokens if t not in all_strict_tokens]
                results.append(
                    {
                        "id": cid,
                        "root": root_key,
                        "relpath": relpath,
                        "total_lines": total_lines,
                        "ok": True,
                        "status": "SYMBOL_MATCH_NEARBY",
                        "matched_tokens": combined_matched,
                    }
                )
            else:
                results.append(
                    {
                        "id": cid,
                        "root": root_key,
                        "relpath": relpath,
                        "total_lines": total_lines,
                        "ok": False,
                        "status": "SYMBOL_MISMATCH",
                        "expected_tokens": tokens_p1,
                        "failed_segments": [list(r) for r in failed_segs],
                        "snippet": snippet_lines,
                        "error": f"None of Priority-1 tokens {tokens_p1} matched within ±3 lines of {root_key}:/{relpath} segment(s) {failed_segs}",
                    }
                )
        elif tokens_p2:
            all_strict_h: list[str] = []
            all_nearby_h: list[str] = []
            failed_segs_h: list[tuple[int, int]] = []
            used_nearby_h = False
            for rng, seg_strict, seg_nearby, _enc_fn in seg_data:
                ms = [h for h in tokens_p2 if _hex_in_text(h, seg_strict, allow_decimal=is_om)]
                if ms:
                    for h in ms:
                        if h not in all_strict_h:
                            all_strict_h.append(h)
                else:
                    mn = [h for h in tokens_p2 if _hex_in_text(h, seg_nearby, allow_decimal=is_om)]
                    if mn:
                        used_nearby_h = True
                        for h in mn:
                            if h not in all_nearby_h:
                                all_nearby_h.append(h)
                    else:
                        failed_segs_h.append(rng)

            if not failed_segs_h and not used_nearby_h:
                results.append(
                    {
                        "id": cid,
                        "root": root_key,
                        "relpath": relpath,
                        "total_lines": total_lines,
                        "ok": True,
                        "status": "SYMBOL_MATCH",
                        "matched_tokens": all_strict_h,
                    }
                )
            elif not failed_segs_h:
                combined_matched_h = all_strict_h + [h for h in all_nearby_h if h not in all_strict_h]
                results.append(
                    {
                        "id": cid,
                        "root": root_key,
                        "relpath": relpath,
                        "total_lines": total_lines,
                        "ok": True,
                        "status": "SYMBOL_MATCH_NEARBY",
                        "matched_tokens": combined_matched_h,
                    }
                )
            else:
                results.append(
                    {
                        "id": cid,
                        "root": root_key,
                        "relpath": relpath,
                        "total_lines": total_lines,
                        "ok": False,
                        "status": "SYMBOL_MISMATCH",
                        "expected_tokens": tokens_p2,
                        "failed_segments": [list(r) for r in failed_segs_h],
                        "snippet": snippet_lines,
                        "error": f"None of Priority-2 hex tokens {tokens_p2} matched within ±3 lines of {root_key}:/{relpath} segment(s) {failed_segs_h}",
                    }
                )
        else:
            results.append(
                {
                    "id": cid,
                    "root": root_key,
                    "relpath": relpath,
                    "total_lines": total_lines,
                    "ok": True,
                    "status": "LINE_RANGE_ONLY",
                }
            )

    return results


# ---------------------------------------------------------------------------
# Batched Read-Only Remote Spark Probe Script (executed via `ssh ... python3 -`)
# ---------------------------------------------------------------------------

REMOTE_PROBE_BODY = r'''
import glob
import json
import os
import re
import subprocess
import time

t0 = time.monotonic()

def run_cmd(cmd, timeout=5):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {"rc": p.returncode, "stdout": p.stdout, "stderr": p.stderr}
    except Exception as exc:
        return {"rc": -1, "stdout": "", "stderr": str(exc)}

def read_text_safe(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError as exc:
        return f"<ERR: {exc}>"

def token_in_text(tok, text):
    if tok.endswith("_"):
        pat = r"(?<![A-Za-z0-9_])" + re.escape(tok)
    else:
        pat = r"(?<![A-Za-z0-9_])" + re.escape(tok) + r"(?![A-Za-z0-9_])"
    return re.search(pat, text) is not None

def hex_in_text(hex_tok, text):
    target = hex_tok.lower()
    if target.startswith("0x"):
        target = target[2:]
    target = target.lstrip("0") or "0"
    for m in re.finditer(r"\b0[xX]([0-9a-fA-F]+)\b", text):
        found = m.group(1).lower().lstrip("0") or "0"
        if found == target:
            return True
    return False

roots = {k: os.path.expanduser(v) for k, v in REQ.get("roots", {}).items()}
citations = REQ.get("citations", [])
include_runtime = bool(REQ.get("include_runtime", False))

file_cache = {}
cit_results = []

for c in citations:
    cid = c["id"]
    root_key = c["root"]
    relpath = c["relpath"]
    ranges = [tuple(r) for r in c["ranges"]]
    tokens_p1 = c.get("tokens_p1", [])
    tokens_p2 = c.get("tokens_p2", [])

    root_dir = roots.get(root_key)
    if not root_dir:
        cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "ok": False, "status": "UNKNOWN_ROOT", "error": f"Unknown root {root_key}"})
        continue

    ck = (root_key, relpath)
    if ck not in file_cache:
        real_root = os.path.realpath(root_dir)
        cand = os.path.realpath(os.path.join(real_root, relpath))
        if cand != real_root and not cand.startswith(real_root + os.sep):
            file_cache[ck] = ("PATH_TRAVERSAL", [])
        elif not os.path.isfile(cand):
            file_cache[ck] = ("MISSING_FILE", [])
        else:
            try:
                with open(cand, "r", encoding="utf-8", errors="replace") as fh:
                    file_cache[ck] = (None, fh.read().splitlines())
            except OSError as exc:
                file_cache[ck] = (f"IO_ERROR: {exc}", [])

    err_kind, lines = file_cache[ck]
    if err_kind is not None:
        cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "ok": False, "status": err_kind, "error": f"{err_kind}: {root_key}:/{relpath}"})
        continue

    total_lines = len(lines)
    oob = [r for r in ranges if r[0] < 1 or r[1] > total_lines]
    if oob:
        cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "total_lines": total_lines, "ok": False, "status": "LINE_OUT_OF_RANGE", "error": f"Range {oob} out of bounds (total_lines={total_lines})"})
        continue

    max_span = 30000 if re.search(r"(?:^|/)g_bindata_[^/]+\.c$", relpath) else 1500
    too_wide = [r for r in ranges if (r[1] - r[0] + 1) > max_span]
    if too_wide:
        cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "total_lines": total_lines, "ok": False, "status": "LINE_RANGE_TOO_WIDE", "error": f"Range {too_wide} exceeds max span {max_span}"})
        continue

    seg_data = []
    snippet_lines = []
    seen_ln = set()
    for s, e in ranges:
        if (e - s + 1) > 1500:
            seg_strict = lines[s - 1] + "\n" + lines[e - 1]
            s_ns, s_ne = max(1, s - 3), min(total_lines, s + 3)
            e_ns, e_ne = max(1, e - 3), min(total_lines, e + 3)
            seg_nearby = "\n".join(lines[s_ns - 1 : s_ne]) + "\n" + "\n".join(lines[e_ns - 1 : e_ne])
            for ln in list(range(s_ns, s_ne + 1)) + list(range(e_ns, e_ne + 1)):
                if ln not in seen_ln and len(snippet_lines) < 30:
                    seen_ln.add(ln)
                    snippet_lines.append({"line": ln, "text": lines[ln - 1]})
        else:
            seg_strict = "\n".join(lines[s - 1 : e])
            ns = max(1, s - 3)
            ne = min(total_lines, e + 3)
            seg_nearby = "\n".join(lines[ns - 1 : ne])
            for ln in range(ns, ne + 1):
                if ln not in seen_ln and len(snippet_lines) < 30:
                    seen_ln.add(ln)
                    snippet_lines.append({"line": ln, "text": lines[ln - 1]})
        seg_data.append(((s, e), seg_strict, seg_nearby))

    if tokens_p1:
        all_s = []
        all_n = []
        failed_segs = []
        used_n = False
        for rng, seg_strict, seg_nearby in seg_data:
            ms = [t for t in tokens_p1 if token_in_text(t, seg_strict)]
            if ms:
                for t in ms:
                    if t not in all_s:
                        all_s.append(t)
            else:
                mn = [t for t in tokens_p1 if token_in_text(t, seg_nearby)]
                if mn:
                    used_n = True
                    for t in mn:
                        if t not in all_n:
                            all_n.append(t)
                else:
                    failed_segs.append(rng)
        if not failed_segs and not used_n:
            cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "total_lines": total_lines, "ok": True, "status": "SYMBOL_MATCH", "matched_tokens": all_s})
        elif not failed_segs:
            cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "total_lines": total_lines, "ok": True, "status": "SYMBOL_MATCH_NEARBY", "matched_tokens": all_s + [t for t in all_n if t not in all_s]})
        else:
            cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "total_lines": total_lines, "ok": False, "status": "SYMBOL_MISMATCH", "expected_tokens": tokens_p1, "failed_segments": [list(r) for r in failed_segs], "snippet": snippet_lines, "error": f"None of {tokens_p1} matched within ±3 lines of segment(s) {failed_segs}"})
    elif tokens_p2:
        all_sh = []
        all_nh = []
        failed_segsh = []
        used_nh = False
        for rng, seg_strict, seg_nearby in seg_data:
            ms = [h for h in tokens_p2 if hex_in_text(h, seg_strict)]
            if ms:
                for h in ms:
                    if h not in all_sh:
                        all_sh.append(h)
            else:
                mn = [h for h in tokens_p2 if hex_in_text(h, seg_nearby)]
                if mn:
                    used_nh = True
                    for h in mn:
                        if h not in all_nh:
                            all_nh.append(h)
                else:
                    failed_segsh.append(rng)
        if not failed_segsh and not used_nh:
            cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "total_lines": total_lines, "ok": True, "status": "SYMBOL_MATCH", "matched_tokens": all_sh})
        elif not failed_segsh:
            cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "total_lines": total_lines, "ok": True, "status": "SYMBOL_MATCH_NEARBY", "matched_tokens": all_sh + [h for h in all_nh if h not in all_sh]})
        else:
            cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "total_lines": total_lines, "ok": False, "status": "SYMBOL_MISMATCH", "expected_tokens": tokens_p2, "failed_segments": [list(r) for r in failed_segsh], "snippet": snippet_lines, "error": f"None of {tokens_p2} matched within ±3 lines of segment(s) {failed_segsh}"})
    else:
        cit_results.append({"id": cid, "root": root_key, "relpath": relpath, "total_lines": total_lines, "ok": True, "status": "LINE_RANGE_ONLY"})

runtime = {}
if include_runtime:
    pci_base = "/sys/bus/pci/devices/000f:01:00.0"
    drv_link_path = os.path.join(pci_base, "driver")
    iommu_path = os.path.join(pci_base, "iommu_group")
    try:
        pci_driver_link = os.path.realpath(drv_link_path) if os.path.islink(drv_link_path) else "<UNBOUND>"
    except OSError:
        pci_driver_link = "<UNBOUND>"
    try:
        iommu_group = os.path.realpath(iommu_path) if os.path.islink(iommu_path) else "<MISSING>"
    except OSError:
        iommu_group = "<MISSING>"

    sys_pci = {
        "vendor": read_text_safe(os.path.join(pci_base, "vendor")).strip(),
        "device": read_text_safe(os.path.join(pci_base, "device")).strip(),
        "subsystem_vendor": read_text_safe(os.path.join(pci_base, "subsystem_vendor")).strip(),
        "subsystem_device": read_text_safe(os.path.join(pci_base, "subsystem_device")).strip(),
        "class": read_text_safe(os.path.join(pci_base, "class")).strip(),
        "resource": read_text_safe(os.path.join(pci_base, "resource")).strip(),
        "iommu_group": iommu_group,
    }

    lspci_nn = run_cmd(["lspci", "-nn", "-s", "000f:01:00.0"])
    lspci_vv_sudo = run_cmd(["sudo", "-n", "lspci", "-vv", "-s", "000f:01:00.0"])
    if lspci_vv_sudo["rc"] != 0:
        lspci_vv = run_cmd(["lspci", "-vv", "-s", "000f:01:00.0"])
    else:
        lspci_vv = lspci_vv_sudo

    lsmod_all = run_cmd(["lsmod"])
    modinfo = {}
    for mod in ("nvidia", "nvidia-uvm", "nvidia-modeset", "nvidia-drm", "nvidia-peermem"):
        res = run_cmd(["modinfo", mod])
        summary = [ln for ln in res["stdout"].splitlines() if ln.startswith(("filename:", "version:", "srcversion:", "name:", "vermagic:"))]
        modinfo[mod] = {"rc": res["rc"], "summary": summary, "stderr": res["stderr"]}

    modprobe_d = {}
    for mp in sorted(glob.glob("/etc/modprobe.d/*.conf")):
        modprobe_d[mp] = read_text_safe(mp)

    sys_module_params = {}
    for p in (
        "/sys/module/nvidia_uvm/parameters/uvm_ats_mode",
        "/sys/module/nvidia_drm/parameters/modeset",
    ):
        if os.path.exists(p):
            sys_module_params[p] = read_text_safe(p).strip()

    runtime = {
        "hostname": read_text_safe("/etc/hostname").strip(),
        "lspci_nn": lspci_nn,
        "lspci_vv": lspci_vv,
        "lspci_vv_sudo": lspci_vv_sudo,
        "pci_driver_link": pci_driver_link,
        "sys_pci": sys_pci,
        "lsmod_stdout": lsmod_all["stdout"],
        "modinfo": modinfo,
        "modprobe_d": modprobe_d,
        "proc_version": read_text_safe("/proc/driver/nvidia/version"),
        "proc_gpu_info": read_text_safe("/proc/driver/nvidia/gpus/000f:01:00.0/information"),
        "proc_params": read_text_safe("/proc/driver/nvidia/params"),
        "sys_module_params": sys_module_params,
        "ko_tree": {"exists": os.path.isdir(roots.get("KO", ""))},
        "ext_tree": {"exists": os.path.isdir(roots.get("EXT", ""))},
    }

print(json.dumps({
    "results": cit_results,
    "runtime": runtime,
    "remote_elapsed_sec": round(time.monotonic() - t0, 4),
}))
'''


def _build_ssh_routes(ssh_target: str | None) -> list[list[str]]:
    target = (ssh_target or os.environ.get("SM121_SPARK_SSH_TARGET", "")).strip()
    if target:
        routes: list[list[str]] = []
        for item in target.split(","):
            item = item.strip()
            if item:
                routes.append(item.split())
        if routes:
            return routes
    return [
        ["spark"],
    ]


def run_batched_spark_probe(
    citations: Sequence[dict[str, Any]],
    include_runtime: bool,
    ssh_target: str | None = None,
    ssh_timeout: int = 8,
    backoffs: tuple[int, ...] = (15, 45),
) -> tuple[dict[str, Any] | None, str, str | None]:
    """Execute a single batched read-only python3 probe over SSH to spark.

    Returns (payload_dict_or_None, ssh_status, error_message_or_None).
    """
    req_obj = {
        "roots": {"KO": SPARK_KO_ROOT, "EXT": SPARK_EXT_ROOT},
        "citations": list(citations),
        "include_runtime": include_runtime,
    }
    b64_req = base64.b64encode(json.dumps(req_obj).encode("utf-8")).decode("ascii")
    remote_script = f"import base64, json\nREQ = json.loads(base64.b64decode({b64_req!r}).decode('utf-8'))\n" + REMOTE_PROBE_BODY

    routes = _build_ssh_routes(ssh_target)
    common_flags = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={ssh_timeout}",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
    ]

    last_err = ""
    rounds = (0,) + backoffs
    for round_idx, sleep_sec in enumerate(rounds):
        if round_idx > 0 and sleep_sec > 0:
            time.sleep(sleep_sec)
        all_transient = True
        for route_args in routes:
            cmd = common_flags + route_args + ["python3", "-"]
            try:
                proc = subprocess.run(
                    cmd,
                    input=remote_script,
                    capture_output=True,
                    text=True,
                    timeout=max(ssh_timeout + 15, 30),
                )
            except subprocess.TimeoutExpired as exc:
                last_err = f"SSH timeout via {' '.join(route_args)}: {exc}"
                continue
            except OSError as exc:
                last_err = f"SSH exec error via {' '.join(route_args)}: {exc}"
                continue

            if proc.returncode == 0:
                try:
                    data = json.loads(proc.stdout)
                except json.JSONDecodeError as exc:
                    return None, "SSH_PROTOCOL_ERROR", f"Invalid JSON from remote spark probe: {exc}; stdout={proc.stdout[:300]!r}"
                return data, f"LIVE_SSH_OK ({' '.join(route_args)})", None

            last_err = f"rc={proc.returncode} via {' '.join(route_args)}: {proc.stderr.strip()[:250]}"
            if proc.returncode != 255:
                all_transient = False

        if not all_transient:
            break

    return None, "SSH_TRANSPORT_FAILED", last_err


# ---------------------------------------------------------------------------
# Tier Implementations
# ---------------------------------------------------------------------------

def _load_docs(docs_dir: Path) -> tuple[dict[str, str], dict[str, bytes], list[dict[str, Any]]]:
    texts: dict[str, str] = {}
    raw_bytes: dict[str, bytes] = {}
    errors: list[dict[str, Any]] = []

    if not docs_dir.exists() or not docs_dir.is_dir():
        errors.append({"rule": "DOCS_DIR_MISSING", "message": f"Docs directory does not exist: {docs_dir}"})
        return texts, raw_bytes, errors

    for fname in REQUIRED_DOCS:
        fpath = docs_dir / fname
        if not fpath.is_file():
            errors.append({"rule": "MISSING_DOC", "file": fname, "message": f"Required doc missing: {fpath}"})
            continue
        data = fpath.read_bytes()
        raw_bytes[fname] = data
        try:
            texts[fname] = data.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            errors.append({"rule": "INVALID_UTF8", "file": fname, "message": f"Strict UTF-8 decode failed: {exc}"})

    return texts, raw_bytes, errors


def run_tier_1(docs_dir: Path, texts: dict[str, str], raw_bytes: dict[str, bytes], load_errors: list[dict[str, Any]]) -> TierResult:
    errors = list(load_errors)
    file_stats: dict[str, Any] = {}
    feature_status: dict[str, Any] = {}

    for fname in REQUIRED_DOCS:
        if fname not in texts:
            continue
        txt = texts[fname]
        nbytes = len(raw_bytes[fname])
        nlines = len(txt.splitlines())
        h1_count = len(re.findall(r"^#[ \t]+\S", txt, re.MULTILINE))
        h23_count = len(re.findall(r"^#{2,3}[ \t]+\S", txt, re.MULTILINE))
        file_stats[fname] = {
            "bytes": nbytes,
            "lines": nlines,
            "h1_headings": h1_count,
            "h2_h3_headings": h23_count,
        }
        if nlines < 20:
            errors.append({"rule": "STUB_DOC_LINES", "file": fname, "message": f"{fname} has {nlines} lines (< 20)"})
        if nbytes < 600:
            errors.append({"rule": "STUB_DOC_BYTES", "file": fname, "message": f"{fname} has {nbytes} bytes (< 600)"})
        if h1_count < 1:
            errors.append({"rule": "MISSING_H1", "file": fname, "message": f"{fname} has 0 H1 headings"})
        if h23_count < 2:
            errors.append({"rule": "MISSING_H2_H3", "file": fname, "message": f"{fname} has {h23_count} H2/H3 headings (< 2)"})

    if not any(e["rule"] in ("DOCS_DIR_MISSING", "MISSING_DOC", "INVALID_UTF8") for e in errors):
        for fid, (target_docs, groups) in FEATURE_MATRIX.items():
            combined = "\n".join(texts[d] for d in target_docs if d in texts)
            missing_groups: list[str] = []
            for group_name, patterns in groups:
                if not any(re.search(pat, combined) for pat in patterns):
                    missing_groups.append(group_name)
            feature_status[fid] = {
                "target_docs": list(target_docs),
                "passed": len(missing_groups) == 0,
                "missing_groups": missing_groups,
            }
            if missing_groups:
                errors.append(
                    {
                        "rule": "FEATURE_COVERAGE_GAP",
                        "feature": fid,
                        "target_docs": list(target_docs),
                        "missing_groups": missing_groups,
                        "message": f"{fid} missing concept group(s) {missing_groups} in {list(target_docs)}",
                    }
                )

    passed = len(errors) == 0
    return TierResult(
        tier=1,
        name="Inventory & F1-F13 Coverage",
        passed=passed,
        status="PASS" if passed else "FAIL",
        errors=errors,
        details={"file_stats": file_stats, "features": feature_status},
    )


def _resolve_min_citations(min_citations: int | dict[str, int] | None) -> dict[str, int]:
    if isinstance(min_citations, dict):
        return {doc: min_citations.get(doc, 10) for doc in REQUIRED_DOCS}
    if isinstance(min_citations, int):
        return {
            doc: (min(min_citations, 5) if doc == "README.md" else min_citations)
            for doc in REQUIRED_DOCS
        }
    return {doc: (5 if doc == "README.md" else 10) for doc in REQUIRED_DOCS}


def parse_all_citations(
    texts: dict[str, str],
    min_citations: int | dict[str, int] | None = None,
) -> tuple[list[Citation], dict[str, int], list[dict[str, Any]]]:
    citations: list[Citation] = []
    counts: dict[str, int] = {doc: 0 for doc in REQUIRED_DOCS if doc in texts}
    unique_keys: dict[str, set[tuple[str, str, tuple[tuple[int, int], ...]]]] = {
        doc: set() for doc in REQUIRED_DOCS if doc in texts
    }
    errors: list[dict[str, Any]] = []
    min_map = _resolve_min_citations(min_citations)

    for fname in REQUIRED_DOCS:
        if fname not in texts:
            continue
        lines = texts[fname].splitlines()
        for line_no, line_text in enumerate(lines, start=1):
            matches = list(CITATION_RE.finditer(line_text))
            matched_starts = {m.start() for m in matches}

            # Check raw root refs for path traversal and malformed :lines syntax
            for rm in RAW_ROOT_REF_RE.finditer(line_text):
                rp = rm.group("relpath")
                parts = [p for p in rp.split("/") if p != ""]
                if ".." in parts or rp.startswith("/") or "\\" in rp:
                    errors.append(
                        {
                            "rule": "PATH_TRAVERSAL",
                            "file": fname,
                            "line": line_no,
                            "ref": rm.group(0),
                            "message": f"Path traversal rejected in {fname}:{line_no}: {rm.group(0)}",
                        }
                    )
                elif rm.start() not in matched_starts and line_text[rm.end() :].startswith(":"):
                    bad_suffix = line_text[rm.end() : rm.end() + 24].split()[0]
                    errors.append(
                        {
                            "rule": "MALFORMED_CITATION_SYNTAX",
                            "file": fname,
                            "line": line_no,
                            "ref": rm.group(0) + bad_suffix,
                            "message": f"Malformed citation syntax in {fname}:{line_no}: {rm.group(0) + bad_suffix}",
                        }
                    )

            for idx, m in enumerate(matches):
                root = m.group("root")
                relpath = m.group("relpath")
                raw_lines = m.group("lines")
                parts = [p for p in relpath.split("/") if p != ""]
                if ".." in parts:
                    # Already recorded above, skip verifying as valid citation
                    continue
                ranges, range_err = parse_line_ranges(raw_lines, relpath=relpath)
                if range_err is not None:
                    errors.append(
                        {
                            "rule": "MALFORMED_LINE_RANGE",
                            "file": fname,
                            "line": line_no,
                            "citation": m.group(0),
                            "message": f"{fname}:{line_no} {m.group(0)}: {range_err}",
                        }
                    )
                    continue

                p1, p2 = extract_context_tokens(line_text, matches, idx)
                citations.append(
                    Citation(
                        doc=fname,
                        doc_line=line_no,
                        root=root,
                        relpath=relpath,
                        raw_lines=raw_lines,
                        ranges=ranges,
                        tokens_p1=p1,
                        tokens_p2=p2,
                        raw_match=m.group(0),
                    )
                )
                unique_keys[fname].add((root, relpath, tuple(ranges)))

        counts[fname] = len(unique_keys.get(fname, set()))
        req = min_map.get(fname, 10)
        if counts.get(fname, 0) < req:
            errors.append(
                {
                    "rule": "CITATION_DENSITY_LOW",
                    "file": fname,
                    "count": counts.get(fname, 0),
                    "required": req,
                    "message": f"{fname} has {counts.get(fname, 0)} unique citations (< required {req})",
                }
            )

    return citations, counts, errors


def _build_tier2_citation_batches(
    citations: Sequence[Citation],
    local_roots: dict[str, Path] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, list[Citation]]]:
    """Partition deduplicated citations into disjoint local (l*) and remote (r*) batches."""
    local_reqs: list[dict[str, Any]] = []
    remote_reqs: list[dict[str, Any]] = []
    cit_meta: dict[str, list[Citation]] = {}
    dedup_map: dict[tuple[Any, ...], str] = {}

    for c in citations:
        sig = (c.root, c.relpath, tuple(c.ranges), tuple(c.tokens_p1), tuple(c.tokens_p2))
        if sig not in dedup_map:
            is_local = (c.root == "OMG") or (local_roots is not None)
            if is_local:
                cid = f"l{len(local_reqs)}"
            else:
                cid = f"r{len(remote_reqs)}"
            dedup_map[sig] = cid
            cit_meta[cid] = [c]
            req_entry = {
                "id": cid,
                "root": c.root,
                "relpath": c.relpath,
                "ranges": [list(r) for r in c.ranges],
                "tokens_p1": c.tokens_p1,
                "tokens_p2": c.tokens_p2,
            }
            if is_local:
                local_reqs.append(req_entry)
            else:
                remote_reqs.append(req_entry)
        else:
            cit_meta[dedup_map[sig]].append(c)

    return local_reqs, remote_reqs, cit_meta


def run_tier_2(
    texts: dict[str, str],
    load_errors: list[dict[str, Any]],
    repo_root: Path,
    min_citations: int | dict[str, int] | None,
    skip_ssh: bool,
    local_roots: dict[str, Path] | None,
    remote_results: list[dict[str, Any]] | None,
    omg_root: Path | str | None = None,
) -> tuple[TierResult, list[dict[str, Any]]]:
    """Run Tier 2 parsing, OMG: local checks, and collate KO:/EXT: remote or local_roots checks."""
    errors = list(load_errors)
    if errors:
        return (
            TierResult(tier=2, name="Citation Syntax & Source Spot-Check", passed=False, status="FAIL", errors=errors),
            [],
        )

    citations, counts, parse_errors = parse_all_citations(texts, min_citations=min_citations)
    errors.extend(parse_errors)

    local_reqs, remote_reqs, cit_meta = _build_tier2_citation_batches(citations, local_roots)

    roots_for_local: dict[str, Path] = {}
    if local_roots is not None:
        roots_for_local.update(local_roots)
    if "OMG" not in roots_for_local:
        roots_for_local["OMG"] = resolve_omg_root(repo_root, omg_root)

    local_results = verify_citations_against_local_roots(local_reqs, roots_for_local) if local_reqs else []

    warnings: list[str] = []
    all_checked_results = list(local_results)
    if local_roots is None and remote_reqs:
        if skip_ssh:
            warnings.append(f"LIVE_SSH_SKIPPED: {len(remote_reqs)} unique KO:/EXT: citations not remotely spot-checked")
        elif remote_results is not None:
            all_checked_results.extend(remote_results)

    status_counts: dict[str, int] = {}
    for res in all_checked_results:
        st = res.get("status", "UNKNOWN")
        status_counts[st] = status_counts.get(st, 0) + 1
        if not res.get("ok", False):
            refs = [f"{c.doc}:{c.doc_line} ({c.raw_match})" for c in cit_meta.get(res["id"], [])]
            errors.append(
                {
                    "rule": res.get("status", "CITATION_FAILED"),
                    "citations": refs,
                    "root": res.get("root"),
                    "relpath": res.get("relpath"),
                    "expected_tokens": res.get("expected_tokens"),
                    "snippet": res.get("snippet"),
                    "message": f"{res.get('error')} [referenced at {', '.join(refs)}]",
                }
            )

    passed = len(errors) == 0
    status = "PASS" if passed else "FAIL"
    if passed and warnings:
        status = "PASS_LIVE_SSH_SKIPPED"
    return (
        TierResult(
            tier=2,
            name="Citation Syntax & Source Spot-Check",
            passed=passed,
            status=status,
            errors=errors,
            warnings=warnings,
            details={
                "citation_counts_by_doc": counts,
                "unique_local_checked": len(local_reqs),
                "unique_remote_pending_or_checked": len(remote_reqs),
                "verification_statuses": status_counts,
            },
        ),
        remote_reqs,
    )


def _check_links_and_anchors(
    docs_dir: Path,
    repo_root: Path,
    texts: dict[str, str],
) -> tuple[int, list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    link_count = 0
    heading_cache: dict[Path, set[str]] = {}

    link_re = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
    docs_root_real = docs_dir.resolve()
    repo_root_real = repo_root.resolve()

    for fname in REQUIRED_DOCS:
        if fname not in texts:
            continue
        stripped_text, _ = strip_code_spans_preserving_lines(texts[fname])
        current_path = (docs_dir / fname).resolve()
        for line_no, line in enumerate(stripped_text.splitlines(), start=1):
            for m in link_re.finditer(line):
                raw_target = m.group(1).strip()
                # Strip optional markdown title: target "title"
                if " " in raw_target:
                    raw_target = raw_target.split(None, 1)[0]
                raw_target = raw_target.strip("<>")
                if not raw_target:
                    continue
                if re.match(r"^(?:https?|mailto|tel|ftp):", raw_target, re.IGNORECASE):
                    continue

                link_count += 1
                path_part, has_hash, frag = raw_target.partition("#")
                if path_part == "":
                    target_path = current_path
                else:
                    target_path = (current_path.parent / path_part).resolve()

                # Ensure target stays within docs_dir or repo_root
                in_docs = target_path == docs_root_real or docs_root_real in target_path.parents
                in_repo = target_path == repo_root_real or repo_root_real in target_path.parents
                if not (in_docs or in_repo):
                    errors.append(
                        {
                            "rule": "LINK_OUTSIDE_REPO",
                            "file": fname,
                            "line": line_no,
                            "target": raw_target,
                            "message": f"Relative link escapes repo/docs root at {fname}:{line_no}: {raw_target}",
                        }
                    )
                    continue

                if not target_path.exists():
                    errors.append(
                        {
                            "rule": "BROKEN_RELATIVE_LINK",
                            "file": fname,
                            "line": line_no,
                            "target": raw_target,
                            "message": f"Broken link target at {fname}:{line_no}: {raw_target} -> {target_path}",
                        }
                    )
                    continue

                if has_hash and frag:
                    if target_path.suffix.lower() != ".md" or not target_path.is_file():
                        errors.append(
                            {
                                "rule": "BROKEN_ANCHOR_TARGET",
                                "file": fname,
                                "line": line_no,
                                "target": raw_target,
                                "message": f"Anchor #{frag} on non-markdown target at {fname}:{line_no}: {raw_target}",
                            }
                        )
                        continue
                    if target_path not in heading_cache:
                        if target_path.parent.resolve() == docs_root_real and target_path.name in texts:
                            tgt_txt = texts[target_path.name]
                        else:
                            tgt_txt = target_path.read_text(encoding="utf-8", errors="replace")
                        heading_cache[target_path] = extract_heading_slugs(tgt_txt)
                    slugs = heading_cache[target_path]
                    frag_norm = frag.lower()
                    frag_collapsed = re.sub(r"-+", "-", frag_norm).strip("-")
                    if frag_norm not in slugs and frag_collapsed not in slugs:
                        errors.append(
                            {
                                "rule": "BROKEN_ANCHOR",
                                "file": fname,
                                "line": line_no,
                                "target": raw_target,
                                "message": f"Missing anchor #{frag} in {target_path.name} (referenced at {fname}:{line_no})",
                            }
                        )

    return link_count, errors


def _is_exempt_subsys_pci_id(line_text: str, pm: re.Match[str]) -> bool:
    if pm.group(1).lower() != "0000":
        return False
    prefix = line_text[max(0, pm.start() - 32) : pm.start()]
    if re.search(r"(?i)subsys(?:tem)?(?:\s*(?:id|vendor|device))?\s*[:=]?\s*$", prefix):
        return True
    if re.search(r"(?i)\b10de:2e12\b", line_text) and re.search(r"(?i)\bsubsys(?:tem)?\b", line_text):
        return True
    return False


def _check_static_runtime_grounding(texts: dict[str, str]) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    combined = "\n".join(texts[d] for d in REQUIRED_DOCS if d in texts)

    grounding_checks: list[tuple[str, list[str]]] = [
        ("GROUNDING_PCI_ID", [r"(?i)10de:2e12"]),
        ("GROUNDING_PCI_BDF", [r"000f:01:00\.0"]),
        ("GROUNDING_DRIVER_VERSION", [r"580\.173\.02"]),
        ("GROUNDING_BOOT_0", [r"(?i)0x1bb000a1"]),
        ("GROUNDING_BOOT_42", [r"(?i)0x1bba1000"]),
        ("GROUNDING_BAR0_64M", [r"\bBAR0\b[^\n]{0,80}(?:64\s*M(?:i?B)?|0x4000000)|(?:64\s*M(?:i?B)?|0x4000000)[^\n]{0,80}\bBAR0\b"]),
        ("GROUNDING_PA_41_DMA_40", [r"\b41\b[^\n]{0,60}(?:PA|phys|DMA Size)|(?:PA|phys|DMA Size)[^\n]{0,40}\b41\b"]),
        ("GROUNDING_DMA_40", [r"\b40\b[^\n]{0,60}(?:DMA|inst|page)"]),
        ("GROUNDING_UVM_ATS_MODE_1", [r"\buvm_ats_mode\s*[:=]\s*1\b"]),
        ("GROUNDING_ENABLE_GPU_FW_18", [r"(?:NVreg_)?EnableGpuFirmware\s*[:=]\s*18\b"]),
        ("GROUNDING_MODESET_0", [r"\bmodeset\s*[:=]\s*0\b"]),
    ]
    for rule, pats in grounding_checks:
        if not any(re.search(p, combined) for p in pats):
            errors.append({"rule": rule, "message": f"Missing required runtime grounding fact: {rule}"})

    # Contradiction scan across lines
    contradiction_negation_re = re.compile(
        r"(?i)\b(?:not|unlike|rather\s+than|instead\s+of|overridden|override|upstream\s+default|set\s+to\s+0\s+to\s+disable|disables|disable|whereas)\b"
    )
    pci_bdf_re = re.compile(r"\b[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]\b")
    reported_pci_contradictions: set[tuple[str, int, str]] = set()
    for fname in REQUIRED_DOCS:
        if fname not in texts:
            continue
        doc_lines = texts[fname].splitlines()
        for idx, line in enumerate(doc_lines):
            line_no = idx + 1
            if re.search(r"\buvm_ats_mode\s*[:=]\s*0\b", line) and not contradiction_negation_re.search(line):
                errors.append(
                    {
                        "rule": "RUNTIME_CONTRADICTION_UVM_ATS",
                        "file": fname,
                        "line": line_no,
                        "message": f"Contradiction at {fname}:{line_no}: uvm_ats_mode=0 (expected 1)",
                    }
                )
            for m in re.finditer(
                r"\b(?:NVreg_)?EnableGpuFirmware\s*(?:[:=]|\bis(?:\s+set\s+to)?\b|\bequals\b)\s*`?(0[xX][0-9a-fA-F]+|\d+)\b",
                line,
            ):
                val_str = m.group(1)
                val_int = int(val_str, 16) if val_str.lower().startswith("0x") else int(val_str, 10)
                if val_int != 18 and not contradiction_negation_re.search(line):
                    errors.append(
                        {
                            "rule": "RUNTIME_CONTRADICTION_ENABLE_GPU_FW",
                            "file": fname,
                            "line": line_no,
                            "message": f"Contradiction at {fname}:{line_no}: EnableGpuFirmware={val_str} (expected 18)",
                        }
                    )
            if re.search(r"(?:nvidia[-_]drm[^\n]{0,40})?\bmodeset\s*[:=]\s*1\b", line) and not contradiction_negation_re.search(line):
                kms_conf_exempt = re.search(r"(?i)nvidia-graphics-drivers-kms\.conf", line) is not None
                if not kms_conf_exempt and re.search(r"(?i)\boptions\s+nvidia[-_]drm\s+modeset\s*=\s*1\b", line):
                    prev_ctx = "\n".join(doc_lines[max(0, idx - 2) : idx])
                    if re.search(r"(?i)nvidia-graphics-drivers-kms\.conf", prev_ctx):
                        kms_conf_exempt = True
                if not kms_conf_exempt:
                    errors.append(
                        {
                            "rule": "RUNTIME_CONTRADICTION_MODESET",
                            "file": fname,
                            "line": line_no,
                            "message": f"Contradiction at {fname}:{line_no}: modeset=1 (expected 0)",
                        }
                    )
            if "000f:01:00.0" in line:
                for pm in re.finditer(r"(?i)\b10de:([0-9a-f]{4})\b", line):
                    dev_hex = pm.group(1).lower()
                    if dev_hex != "2e12" and not _is_exempt_subsys_pci_id(line, pm) and not contradiction_negation_re.search(line):
                        key = (fname, line_no, dev_hex)
                        if key not in reported_pci_contradictions:
                            reported_pci_contradictions.add(key)
                            errors.append(
                                {
                                    "rule": "RUNTIME_CONTRADICTION_PCI_ID",
                                    "file": fname,
                                    "line": line_no,
                                    "message": f"Contradiction at {fname}:{line_no}: 000f:01:00.0 paired with 10de:{pm.group(1)} (expected 2e12)",
                                }
                            )
                for adj_idx in (idx - 1, idx + 1):
                    if 0 <= adj_idx < len(doc_lines):
                        adj_line = doc_lines[adj_idx]
                        other_bdfs = [b.lower() for b in pci_bdf_re.findall(adj_line)]
                        if "000f:01:00.0" not in adj_line and not any(b != "000f:01:00.0" for b in other_bdfs):
                            for pm in re.finditer(r"(?i)\b10de:([0-9a-f]{4})\b", adj_line):
                                dev_hex = pm.group(1).lower()
                                if (
                                    dev_hex != "2e12"
                                    and not _is_exempt_subsys_pci_id(adj_line, pm)
                                    and not contradiction_negation_re.search(line)
                                    and not contradiction_negation_re.search(adj_line)
                                ):
                                    adj_line_no = adj_idx + 1
                                    key = (fname, adj_line_no, dev_hex)
                                    if key not in reported_pci_contradictions:
                                        reported_pci_contradictions.add(key)
                                        errors.append(
                                            {
                                                "rule": "RUNTIME_CONTRADICTION_PCI_ID",
                                                "file": fname,
                                                "line": adj_line_no,
                                                "message": f"Contradiction at {fname}:{adj_line_no}: 000f:01:00.0 (line {line_no}) paired with 10de:{pm.group(1)} (expected 2e12)",
                                            }
                                        )
            for vm in re.finditer(r"\b(580\.\d+\.\d+)\b", line):
                if vm.group(1) != "580.173.02" and not contradiction_negation_re.search(line):
                    errors.append(
                        {
                            "rule": "RUNTIME_CONTRADICTION_VERSION",
                            "file": fname,
                            "line": line_no,
                            "message": f"Contradiction at {fname}:{line_no}: driver version {vm.group(1)} (expected 580.173.02)",
                        }
                    )
            if re.search(r"\bBAR1\b[^\n]{0,40}\b[1-9]\d*\s*(?:MiB|GiB|MB|GB|M|G)\b", line) and not re.search(
                r"(?i)\b(?:no\s+BAR1|0\s*(?:MiB|MB|B)|absent|unused|zero[- ]FB|not\s+present|instead\s+of)\b", line
            ):
                errors.append(
                    {
                        "rule": "RUNTIME_CONTRADICTION_BAR1",
                        "file": fname,
                        "line": line_no,
                        "message": f"Contradiction at {fname}:{line_no}: non-zero BAR1 VRAM claimed on zero-FB GB20B",
                    }
                )

    return errors


def _effective_modeset_from_modprobe_d(modprobe_d: dict[str, str]) -> str | None:
    effective: str | None = None
    for path_key in sorted(modprobe_d.keys(), key=lambda p: os.path.basename(p)):
        content = modprobe_d[path_key]
        for raw_line in content.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line:
                continue
            m = re.match(r"^options\s+nvidia[-_]drm\b(.*)$", line)
            if m:
                mm = re.search(r"\bmodeset=(\S+)", m.group(1))
                if mm:
                    effective = mm.group(1)
    return effective


def _validate_live_runtime(
    runtime: dict[str, Any],
    require_nvidia_loaded: bool,
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    warnings: list[str] = []
    summary: dict[str, Any] = {}

    # 1. Always-On Hardware / Sysfs / Modinfo / Modprobe.d / Source Trees
    lspci_nn = runtime.get("lspci_nn", {})
    if lspci_nn.get("rc") != 0 or "10de:2e12" not in lspci_nn.get("stdout", "").lower():
        errors.append({"rule": "LIVE_LSPCI_NN", "message": f"lspci -nn missing 10de:2e12: {lspci_nn}"})

    sys_pci = runtime.get("sys_pci", {})
    for field, expected in (
        ("vendor", "0x10de"),
        ("device", "0x2e12"),
        ("subsystem_vendor", "0x10de"),
        ("subsystem_device", "0x0000"),
        ("class", "0x030000"),
    ):
        val = str(sys_pci.get(field, "")).strip().lower()
        if val != expected:
            errors.append({"rule": f"LIVE_SYSFS_{field.upper()}", "message": f"sysfs {field}={val!r} != {expected!r}"})

    iommu_group = str(sys_pci.get("iommu_group", ""))
    if os.path.basename(iommu_group.rstrip("/")) != "20":
        errors.append({"rule": "LIVE_IOMMU_GROUP", "message": f"iommu_group={iommu_group!r} (expected group 20)"})

    res_lines = [ln.strip() for ln in str(sys_pci.get("resource", "")).splitlines() if ln.strip()]
    if not res_lines:
        errors.append({"rule": "LIVE_SYSFS_RESOURCE", "message": "Empty sysfs PCI resource"})
    else:
        parts = res_lines[0].split()
        if len(parts) < 3:
            errors.append({"rule": "LIVE_SYSFS_RESOURCE", "message": f"Malformed BAR0 resource line: {res_lines[0]!r}"})
        else:
            start_a = int(parts[0], 16)
            end_a = int(parts[1], 16)
            bar0_size = end_a - start_a + 1
            if bar0_size != 64 * 1024 * 1024:
                errors.append({"rule": "LIVE_BAR0_SIZE", "message": f"BAR0 size={bar0_size} (expected 64 MiB)"})
        for bar_idx, bar_line in enumerate(res_lines[1:6], start=1):
            bparts = bar_line.split()
            if len(bparts) >= 2 and (int(bparts[0], 16) != 0 or int(bparts[1], 16) != 0):
                errors.append({"rule": f"LIVE_BAR{bar_idx}_NONZERO", "message": f"BAR{bar_idx} non-zero: {bar_line!r}"})

    lspci_vv = runtime.get("lspci_vv", {})
    vv_out = lspci_vv.get("stdout", "")
    if lspci_vv.get("rc") != 0 or "IOMMU group: 20" not in vv_out or "[size=64M]" not in vv_out:
        errors.append({"rule": "LIVE_LSPCI_VV", "message": "lspci -vv missing IOMMU group 20 or size=64M"})
    elif "Capabilities: <access denied>" not in vv_out:
        if "Address Translation Service (ATS)" not in vv_out or not re.search(r"ATSCtl:\s+Enable\+", vv_out):
            errors.append({"rule": "LIVE_LSPCI_ATS", "message": "lspci -vv missing ATS Enable+"})
        if "Process Address Space ID (PASID)" not in vv_out or not re.search(r"PASIDCtl:\s+Enable\+", vv_out):
            errors.append({"rule": "LIVE_LSPCI_PASID", "message": "lspci -vv missing PASID Enable+"})
        if "MSI-X:" not in vv_out or "Count=9" not in vv_out:
            errors.append({"rule": "LIVE_LSPCI_MSIX", "message": "lspci -vv missing MSI-X Count=9"})

    modinfo = runtime.get("modinfo", {})
    for mod in ("nvidia", "nvidia-uvm", "nvidia-modeset", "nvidia-drm", "nvidia-peermem"):
        minfo = modinfo.get(mod, {})
        summary_lines = "\n".join(minfo.get("summary", []))
        if minfo.get("rc") != 0 or "580.173.02" not in summary_lines:
            errors.append({"rule": f"LIVE_MODINFO_{mod.upper()}", "message": f"modinfo {mod} missing version 580.173.02"})

    if not runtime.get("ko_tree", {}).get("exists"):
        errors.append({"rule": "LIVE_KO_TREE_MISSING", "message": f"Missing {SPARK_KO_ROOT} on spark"})
    if not runtime.get("ext_tree", {}).get("exists"):
        errors.append({"rule": "LIVE_EXT_TREE_MISSING", "message": f"Missing {SPARK_EXT_ROOT} on spark"})

    lsmod_out = runtime.get("lsmod_stdout", "")
    loaded_mods = {ln.split()[0] for ln in lsmod_out.splitlines() if ln.strip() and not ln.startswith("Module")}
    sys_mod_params = runtime.get("sys_module_params", {})
    if "nvidia_drm" in loaded_mods:
        drm_modeset = str(sys_mod_params.get("/sys/module/nvidia_drm/parameters/modeset", "")).strip()
        if drm_modeset not in ("0", "N", "n"):
            errors.append({"rule": "LIVE_DRM_MODESET", "message": f"Loaded nvidia_drm modeset={drm_modeset!r} (expected 0/N)"})
        summary["nvidia_drm_modeset_source"] = f"sysfs ({drm_modeset})"
    else:
        eff_modeset = _effective_modeset_from_modprobe_d(runtime.get("modprobe_d", {}))
        if eff_modeset not in ("0", "N", "n"):
            errors.append({"rule": "LIVE_MODPROBE_MODESET", "message": f"Effective modprobe.d nvidia-drm modeset={eff_modeset!r} (expected 0)"})
        summary["nvidia_drm_modeset_source"] = f"modprobe.d ({eff_modeset})"

    # 2. Adaptive Driver-Bound Checks
    drv_link = str(runtime.get("pci_driver_link", "<UNBOUND>"))
    is_nvidia_bound = drv_link == "nvidia" or drv_link.endswith("/nvidia")
    summary["pci_driver_link"] = drv_link

    if is_nvidia_bound:
        proc_ver = str(runtime.get("proc_version", ""))
        proc_gpu = str(runtime.get("proc_gpu_info", ""))
        proc_params = str(runtime.get("proc_params", ""))

        if "580.173.02" not in proc_ver:
            errors.append({"rule": "LIVE_PROC_VERSION", "message": f"/proc/driver/nvidia/version missing 580.173.02: {proc_ver!r}"})
        if not re.search(r"DMA Size:\s*41\s*bits", proc_gpu):
            errors.append({"rule": "LIVE_PROC_DMA_SIZE", "message": f"/proc/driver/nvidia/gpus/.../information missing DMA Size: 41 bits: {proc_gpu!r}"})
        if not re.search(r"EnableGpuFirmware:\s*18\b", proc_params):
            errors.append({"rule": "LIVE_PROC_ENABLE_GPU_FW", "message": f"/proc/driver/nvidia/params missing EnableGpuFirmware: 18"})

        if "nvidia_uvm" in loaded_mods:
            uvm_ats = str(sys_mod_params.get("/sys/module/nvidia_uvm/parameters/uvm_ats_mode", "")).strip()
            if uvm_ats != "1":
                errors.append({"rule": "LIVE_UVM_ATS_MODE", "message": f"uvm_ats_mode={uvm_ats!r} (expected '1')"})
        summary["driver_bound_status"] = "NVIDIA_BOUND_VERIFIED"
    else:
        summary["driver_bound_status"] = "SKIPPED_NVIDIA_UNBOUND"
        if require_nvidia_loaded:
            errors.append(
                {
                    "rule": "NVIDIA_UNBOUND_REQUIRED_FAILED",
                    "message": f"000f:01:00.0 driver={drv_link!r} (--require-nvidia-loaded set)",
                }
            )
        else:
            warnings.append(
                f"SKIPPED_NVIDIA_UNBOUND: 000f:01:00.0 driver={drv_link!r}; "
                "/proc/driver/nvidia/* and /sys/module/nvidia_uvm/parameters/* checks skipped"
            )

    return errors, warnings, summary


def run_tier_3(
    docs_dir: Path,
    repo_root: Path,
    texts: dict[str, str],
    load_errors: list[dict[str, Any]],
    skip_ssh: bool,
    require_nvidia_loaded: bool,
    runtime_data: dict[str, Any] | None,
) -> TierResult:
    errors = list(load_errors)
    if errors:
        return TierResult(tier=3, name="Links, Anchors & Runtime Grounding", passed=False, status="FAIL", errors=errors)

    link_count, link_errors = _check_links_and_anchors(docs_dir, repo_root, texts)
    errors.extend(link_errors)

    grounding_errors = _check_static_runtime_grounding(texts)
    errors.extend(grounding_errors)

    warnings: list[str] = []
    runtime_summary: dict[str, Any] = {}
    if skip_ssh and runtime_data is None:
        warnings.append("LIVE_SSH_SKIPPED: live spark runtime probe skipped")
    elif runtime_data is not None:
        rt_errors, rt_warnings, runtime_summary = _validate_live_runtime(runtime_data, require_nvidia_loaded)
        errors.extend(rt_errors)
        warnings.extend(rt_warnings)

    passed = len(errors) == 0
    if not passed:
        status = "FAIL"
    elif skip_ssh and runtime_data is None:
        status = "PASS_LIVE_SSH_SKIPPED"
    elif runtime_summary.get("driver_bound_status") == "SKIPPED_NVIDIA_UNBOUND":
        status = "PASS_SKIPPED_NVIDIA_UNBOUND"
    else:
        status = "PASS"

    return TierResult(
        tier=3,
        name="Links, Anchors & Runtime Grounding",
        passed=passed,
        status=status,
        errors=errors,
        warnings=warnings,
        details={"relative_links_checked": link_count, "runtime": runtime_summary},
    )


def run_tier_4(docs_dir: Path, texts: dict[str, str], load_errors: list[dict[str, Any]]) -> TierResult:
    errors = list(load_errors)
    if not docs_dir.exists() or not docs_dir.is_dir():
        return TierResult(tier=4, name="Clean-Room & Safety Audit", passed=False, status="FAIL", errors=errors)

    # 1. Non-.md file scan across docs_dir
    non_md_files: list[str] = []
    for root, _dirs, files in os.walk(docs_dir):
        for fn in sorted(files):
            full = Path(root) / fn
            if full.suffix.lower() != ".md":
                rel = str(full.relative_to(docs_dir))
                non_md_files.append(rel)
                errors.append(
                    {
                        "rule": "NON_MARKDOWN_FILE",
                        "file": rel,
                        "message": f"Non-markdown file forbidden in clean-room docs dir: {rel}",
                    }
                )

    # 2. Content audits across all .md files in docs_dir
    md_files = sorted(p for p in docs_dir.rglob("*.md") if p.is_file())
    for md_path in md_files:
        rel = str(md_path.relative_to(docs_dir))
        txt = texts.get(rel) if rel in texts else md_path.read_text(encoding="utf-8", errors="replace")
        _, in_fence_per_line = strip_code_spans_preserving_lines(txt)
        lines = txt.splitlines()

        xxd_run = 0
        b64_run = 0
        b64_76_run = 0
        hex64_run = 0
        hex64_has_label = False
        multiline_hex_bytes = 0
        multiline_hex_reported = False
        disasm_run = 0

        for idx, line in enumerate(lines):
            line_no = idx + 1
            in_fence = in_fence_per_line[idx] if idx < len(in_fence_per_line) else False
            stripped = line.strip()

            # Binary/payload checks
            single_hex_byte_hit = False
            if HEX_BYTE_ARRAY_COMMA_RE.search(line) or HEX_BYTE_ARRAY_SPACE_RE.search(line):
                errors.append({"rule": "HEX_BYTE_ARRAY_PAYLOAD", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=16 hex bytes"})
                single_hex_byte_hit = True

            # Multi-line 0x.. hex byte arrays (e.g. xxd -i split across lines, including 2-byte/line arrays)
            line_hex_bytes = HEX_BYTE_TOKEN_RE.findall(line)
            if HEX_BYTE_COMMA_CHUNK_RE.search(line) or (
                len(line_hex_bytes) >= 2
                and "," in line
                and re.fullmatch(r"[\s0-9a-fA-FxX,};/*{}\[\]=]+", line)
            ):
                multiline_hex_bytes += len(line_hex_bytes)
            elif (
                multiline_hex_bytes > 0
                and 1 <= len(line_hex_bytes) <= 2
                and re.fullmatch(r"[\s0-9a-fA-FxX,};/*]+", line)
            ):
                multiline_hex_bytes += len(line_hex_bytes)
            else:
                multiline_hex_bytes = 0
                multiline_hex_reported = False

            if multiline_hex_bytes >= 16 and not multiline_hex_reported:
                multiline_hex_reported = True
                if not single_hex_byte_hit:
                    errors.append({"rule": "HEX_BYTE_ARRAY_PAYLOAD", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=16 multi-line hex bytes"})

            if LONG_HEX_BLOB_RE.search(line):
                errors.append({"rule": "LONG_HEX_BLOB", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=130-char continuous hex blob"})
            if HEX_DWORD_ARRAY_RE.search(line):
                errors.append({"rule": "HEX_DWORD_ARRAY_PAYLOAD", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=16 32-bit hex dwords"})
            if ELF_MAGIC_HEX_RE.search(line) or ELF_MAGIC_B64_RE.search(line):
                errors.append({"rule": "ELF_MAGIC_DUMP", "file": rel, "line": line_no, "message": f"{rel}:{line_no} ELF magic hex/base64 dump"})

            if XXD_LINE_RE.match(line):
                xxd_run += 1
                if xxd_run == 4:
                    errors.append({"rule": "XXD_HEX_DUMP", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=4 consecutive xxd lines"})
            else:
                xxd_run = 0

            single_b64_hit = False
            for bm in BASE64_SINGLE_LONG_RE.finditer(line):
                cand_b64 = bm.group(0)
                if not re.fullmatch(r"[0-9a-fA-F]+", cand_b64):
                    errors.append({"rule": "BASE64_BLOB_DUMP", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=120-char single-line base64 blob"})
                    single_b64_hit = True
                    break

            if BASE64_BLOB_LINE_RE.match(stripped) and not re.fullmatch(r"[0-9a-fA-F]+", stripped):
                b64_run += 1
                if b64_run == 2 and not single_b64_hit:
                    errors.append({"rule": "BASE64_BLOB_DUMP", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=2 consecutive >=120-char base64 lines"})
            else:
                b64_run = 0

            if BASE64_76_LINE_RE.match(stripped) and not re.fullmatch(r"[0-9a-fA-F]+", stripped):
                b64_76_run += 1
                if b64_76_run == 3 and not single_b64_hit:
                    errors.append({"rule": "BASE64_BLOB_DUMP", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=3 consecutive 64-119 char base64 lines"})
            else:
                b64_76_run = 0

            if HEX_64_LINE_RE.match(stripped):
                if hex64_run == 0:
                    ctx = "\n".join(lines[max(0, idx - 2) : idx + 1])
                    hex64_has_label = HASH_LABEL_RE.search(ctx) is not None
                hex64_run += 1
                if hex64_run == 3 and not hex64_has_label:
                    errors.append({"rule": "LONG_HEX_BLOB", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=3 consecutive unlabeled 64-char hex lines"})
            else:
                hex64_run = 0
                hex64_has_label = False

            if RAW_DISASM_LINE_RE.match(line):
                disasm_run += 1
                if disasm_run == 8:
                    errors.append({"rule": "RAW_DISASSEMBLY_DUMP", "file": rel, "line": line_no, "message": f"{rel}:{line_no} >=8 consecutive disassembly lines"})
            else:
                disasm_run = 0

            # Zero forbidden model references
            fm = FORBIDDEN_MODEL_RE.search(line)
            if fm:
                errors.append(
                    {
                        "rule": "FORBIDDEN_MODEL_REFERENCE",
                        "file": rel,
                        "line": line_no,
                        "match": fm.group(0),
                        "message": f"{rel}:{line_no} forbidden model reference {fm.group(0)!r}",
                    }
                )

            # Negation-aware destructive command scan
            for rule_name, pat in FORBIDDEN_SAFETY_PATTERNS:
                for sm in pat.finditer(line):
                    if in_fence:
                        allowed = FENCE_COMMENT_NEGATION_RE.search(lines[idx]) is not None
                        if not allowed:
                            j = idx - 1
                            while j >= 0:
                                if j < len(in_fence_per_line) and not in_fence_per_line[j]:
                                    break
                                if re.match(r"^\s*(?:`{3,}|~{3,})", lines[j]):
                                    break
                                if FENCE_COMMENT_NEGATION_RE.search(lines[j]):
                                    allowed = True
                                    break
                                if lines[j].strip() == "":
                                    break
                                if lines[j].lstrip().startswith(("#", "//")):
                                    j -= 1
                                    continue
                                if any(fp.search(lines[j]) for _, fp in FORBIDDEN_SAFETY_PATTERNS):
                                    j -= 1
                                    continue
                                break
                    else:
                        prefix_start = max(0, sm.start() - 60)
                        window = line[prefix_start : sm.start()]
                        clause_window = re.split(
                            r"[;!?]|\.\s+|\b(?:instead|however|but)\b|,\s*(?:and\b|then\b|run\b|execute\b|use\b|trigger\b|write\b)",
                            window,
                            flags=re.IGNORECASE,
                        )[-1]
                        allowed = PROHIBITION_RE.search(clause_window) is not None
                    if not allowed:
                        errors.append(
                            {
                                "rule": f"FORBIDDEN_DESTRUCTIVE_{rule_name}",
                                "file": rel,
                                "line": line_no,
                                "match": sm.group(0),
                                "message": f"{rel}:{line_no} unnegated forbidden command/path ({rule_name}): {sm.group(0)!r}",
                            }
                        )

    passed = len(errors) == 0
    return TierResult(
        tier=4,
        name="Clean-Room & Safety Audit",
        passed=passed,
        status="PASS" if passed else "FAIL",
        errors=errors,
        details={"markdown_files_scanned": len(md_files), "non_markdown_files": non_md_files},
    )


# ---------------------------------------------------------------------------
# Main Orchestrator Function
# ---------------------------------------------------------------------------

def verify_docs(
    docs_dir: Path | str,
    repo_root: Path | str | None = None,
    tiers: Sequence[int] | str = (1, 2, 3, 4),
    skip_ssh: bool = False,
    ssh_target: str | None = None,
    ssh_timeout: int = 8,
    require_nvidia_loaded: bool = False,
    min_citations: int | dict[str, int] | None = None,
    local_roots: dict[str, Path] | None = None,
    runtime_override: dict[str, Any] | None = None,
    ssh_backoffs: tuple[int, ...] = (15, 45),
    remote_probe_fn: Callable[..., tuple[dict[str, Any] | None, str, str | None]] | None = None,
    omg_root: Path | str | None = None,
) -> VerificationReport:
    docs_path = Path(docs_dir)
    repo_path = Path(repo_root) if repo_root is not None else DEFAULT_REPO_ROOT
    if isinstance(tiers, str):
        tiers_list = [1, 2, 3, 4] if tiers == "all" else [int(tiers)]
    else:
        tiers_list = sorted(set(int(t) for t in tiers))

    texts, raw_bytes, load_errors = _load_docs(docs_path)
    tier_results: dict[int, TierResult] = {}

    if 1 in tiers_list:
        tier_results[1] = run_tier_1(docs_path, texts, raw_bytes, load_errors)
    if 4 in tiers_list:
        tier_results[4] = run_tier_4(docs_path, texts, load_errors)

    # Pre-parse Tier 2 so we know what remote KO:/EXT: citations to batch with Tier 3 runtime probe
    need_remote_citations = (2 in tiers_list) and (not skip_ssh) and (local_roots is None) and (not load_errors)
    need_remote_runtime = (3 in tiers_list) and (not skip_ssh) and (runtime_override is None) and (not load_errors)

    remote_reqs_for_ssh: list[dict[str, Any]] = []
    if need_remote_citations:
        citations, _, _ = parse_all_citations(texts, min_citations=min_citations)
        _, remote_reqs_for_ssh, _ = _build_tier2_citation_batches(citations, local_roots=None)

    ssh_status = "LIVE_SSH_SKIPPED" if skip_ssh else "NOT_NEEDED"
    ssh_payload: dict[str, Any] | None = None
    ssh_transport_err: str | None = None

    if need_remote_citations or need_remote_runtime:
        probe_fn = remote_probe_fn if remote_probe_fn is not None else run_batched_spark_probe
        ssh_payload, ssh_status, ssh_transport_err = probe_fn(
            citations=remote_reqs_for_ssh,
            include_runtime=need_remote_runtime,
            ssh_target=ssh_target,
            ssh_timeout=ssh_timeout,
            backoffs=ssh_backoffs,
        )
        if ssh_payload is None:
            # Transport failure (exit 2)
            for t in tiers_list:
                if t not in tier_results:
                    tier_results[t] = TierResult(
                        tier=t,
                        name=f"Tier {t}",
                        passed=False,
                        status="SSH_TRANSPORT_ERROR",
                        errors=[{"rule": ssh_status, "message": ssh_transport_err or "SSH failed"}],
                    )
            return VerificationReport(
                passed=False,
                exit_code=2,
                docs_dir=str(docs_path),
                repo_root=str(repo_path),
                tiers_run=tiers_list,
                skip_ssh=skip_ssh,
                ssh_status=ssh_status,
                tier_results=tier_results,
                summary=f"SSH transport failure ({ssh_status}): {ssh_transport_err}",
            )

    if 2 in tiers_list:
        remote_results = ssh_payload.get("results", []) if ssh_payload is not None else None
        t2_res, _ = run_tier_2(
            texts=texts,
            load_errors=load_errors,
            repo_root=repo_path,
            min_citations=min_citations,
            skip_ssh=skip_ssh,
            local_roots=local_roots,
            remote_results=remote_results,
            omg_root=omg_root,
        )
        tier_results[2] = t2_res

    if 3 in tiers_list:
        rt_data = runtime_override if runtime_override is not None else (ssh_payload.get("runtime") if ssh_payload is not None else None)
        tier_results[3] = run_tier_3(
            docs_dir=docs_path,
            repo_root=repo_path,
            texts=texts,
            load_errors=load_errors,
            skip_ssh=skip_ssh,
            require_nvidia_loaded=require_nvidia_loaded,
            runtime_data=rt_data,
        )

    all_passed = all(tier_results[t].passed for t in tiers_list)
    exit_code = 0 if all_passed else 1
    parts = [f"T{t}:{tier_results[t].status}" for t in tiers_list]
    summary = f"{'PASS' if all_passed else 'FAIL'} [{' | '.join(parts)}] ssh={ssh_status}"

    return VerificationReport(
        passed=all_passed,
        exit_code=exit_code,
        docs_dir=str(docs_path),
        repo_root=str(repo_path),
        tiers_run=tiers_list,
        skip_ssh=skip_ssh,
        ssh_status=ssh_status,
        tier_results=tier_results,
        summary=summary,
    )


def _run_self_tests() -> int:
    this_dir = Path(__file__).resolve().parent
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(this_dir), pattern="test_verifier_self.py")
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="4-Tier E2E Verifier for NVIDIA 580.173.02 SM121 Docs")
    parser.add_argument("--tier", choices=("1", "2", "3", "4", "all"), default="all", help="Verification tier(s) to run")
    parser.add_argument("--docs-dir", type=Path, default=None, help="Target docs directory")
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT, help="Repository root containing docs/nvidia-580.173.02-sm121")
    parser.add_argument(
        "--omg-root",
        type=Path,
        default=None,
        help="omega-helix root for OMG:/native/gpu/*.om citations (auto-detected if omitted)",
    )
    parser.add_argument("--skip-ssh", action="store_true", help="Skip remote SSH calls (offline fixture/static checks only)")
    parser.add_argument("--ssh-target", type=str, default=None, help="Override SSH host/target (or env SM121_SPARK_SSH_TARGET)")
    parser.add_argument("--ssh-timeout", type=int, default=8, help="SSH ConnectTimeout in seconds (default: 8)")
    parser.add_argument(
        "--require-nvidia-loaded",
        action="store_true",
        help="Fail Tier 3 if 000f:01:00.0 is not bound to nvidia.ko",
    )
    parser.add_argument("--min-citations", type=int, default=None, help="Minimum citations per doc (default: 10 for 01..05, 5 for README)")
    parser.add_argument("--out-json", type=Path, default=None, help="Write structured JSON report to path")
    parser.add_argument("--self-test", action="store_true", help="Run test_verifier_self.py unittest suite")

    args = parser.parse_args(argv)
    if args.self_test:
        return _run_self_tests()

    repo_root = args.repo_root.resolve()
    docs_dir = args.docs_dir if args.docs_dir is not None else (repo_root / DEFAULT_DOCS_REL)

    report = verify_docs(
        docs_dir=docs_dir,
        repo_root=repo_root,
        tiers=args.tier,
        skip_ssh=args.skip_ssh,
        ssh_target=args.ssh_target,
        ssh_timeout=args.ssh_timeout,
        require_nvidia_loaded=args.require_nvidia_loaded,
        min_citations=args.min_citations,
        omg_root=args.omg_root,
    )

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")

    print(report.summary)
    if report.skip_ssh:
        print("LIVE_SSH_SKIPPED")
    for t in report.tiers_run:
        tr = report.tier_results[t]
        for w in tr.warnings:
            print(f"[T{t} WARN] {w}")
        for err in tr.errors[:20]:
            print(f"[T{t} FAIL] {err.get('rule')}: {err.get('message')}")
        if len(tr.errors) > 20:
            print(f"[T{t} FAIL] ... and {len(tr.errors) - 20} more errors")

    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
