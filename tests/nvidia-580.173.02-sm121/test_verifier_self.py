#!/usr/bin/env python3
"""Self-test and negative-control suite for verify_sm121_docs.py."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

import verify_sm121_docs as v  # noqa: E402

FIXTURE_ROOT = THIS_DIR / "fixtures" / "valid_minimal"
REPO_ROOT = THIS_DIR.parents[1]


def _load_fixture_runtime() -> dict[str, Any]:
    return json.loads((FIXTURE_ROOT / "runtime_spark.json").read_text(encoding="utf-8"))


def _fixture_local_roots() -> dict[str, Path]:
    return {
        "KO": FIXTURE_ROOT / "ko",
        "EXT": FIXTURE_ROOT / "ext",
        "OMG": FIXTURE_ROOT / "omg",
    }


class VerifySm121DocsSelfTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir_obj = tempfile.TemporaryDirectory(prefix="sm121_e2e_test_")
        self.tmpdir = Path(self._tmpdir_obj.name)
        self.docs_dir = self.tmpdir / "docs"
        shutil.copytree(FIXTURE_ROOT / "docs", self.docs_dir)
        self.local_roots = _fixture_local_roots()
        self.runtime_unbound = _load_fixture_runtime()

    def tearDown(self) -> None:
        self._tmpdir_obj.cleanup()

    def _run(
        self,
        tiers: tuple[int, ...] | str = (1, 2, 3, 4),
        skip_ssh: bool = False,
        require_nvidia_loaded: bool = False,
        runtime_override: dict[str, Any] | None = None,
        local_roots: dict[str, Path] | None = None,
        min_citations: int | dict[str, int] | None = None,
    ) -> v.VerificationReport:
        return v.verify_docs(
            docs_dir=self.docs_dir,
            repo_root=REPO_ROOT,
            tiers=tiers,
            skip_ssh=skip_ssh,
            require_nvidia_loaded=require_nvidia_loaded,
            min_citations=min_citations,
            local_roots=self.local_roots if local_roots is None else local_roots,
            runtime_override=self.runtime_unbound if runtime_override is None and not skip_ssh else runtime_override,
        )

    def test_positive_valid_minimal_all_tiers_pass(self) -> None:
        report = self._run()
        self.assertTrue(report.passed, msg=report.summary)
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.tier_results[3].status, "PASS_SKIPPED_NVIDIA_UNBOUND")
        self.assertTrue(report.tier_results[1].passed)
        self.assertTrue(report.tier_results[2].passed)
        self.assertTrue(report.tier_results[4].passed)

        # Offline --skip-ssh mode also succeeds with explicit LIVE_SSH_SKIPPED
        offline = v.verify_docs(
            docs_dir=self.docs_dir,
            repo_root=FIXTURE_ROOT / "omg",
            tiers=(1, 2, 3, 4),
            skip_ssh=True,
            local_roots=None,
            runtime_override=None,
        )
        self.assertTrue(offline.passed, msg=offline.summary)
        self.assertEqual(offline.ssh_status, "LIVE_SSH_SKIPPED")
        self.assertEqual(offline.tier_results[2].status, "PASS_LIVE_SSH_SKIPPED")
        self.assertEqual(offline.tier_results[3].status, "PASS_LIVE_SSH_SKIPPED")

    def test_negative_missing_and_stub_docs(self) -> None:
        # Missing docs dir
        missing_dir_report = v.verify_docs(docs_dir=self.tmpdir / "does_not_exist", tiers=(1,), skip_ssh=True)
        self.assertFalse(missing_dir_report.passed)
        self.assertEqual(missing_dir_report.exit_code, 1)
        self.assertEqual(missing_dir_report.tier_results[1].errors[0]["rule"], "DOCS_DIR_MISSING")

        # Missing required file
        (self.docs_dir / "02-GSP-BOOT-AND-RPC.md").unlink()
        r_missing = self._run(tiers=(1,), skip_ssh=True)
        self.assertFalse(r_missing.passed)
        self.assertTrue(any(e["rule"] == "MISSING_DOC" for e in r_missing.tier_results[1].errors))

        # Stub doc (<20 lines, <600 bytes, missing H2/H3)
        (self.docs_dir / "02-GSP-BOOT-AND-RPC.md").write_text("# Stub\nShort.\n", encoding="utf-8")
        r_stub = self._run(tiers=(1,), skip_ssh=True)
        self.assertFalse(r_stub.passed)
        rules = {e["rule"] for e in r_stub.tier_results[1].errors}
        self.assertIn("STUB_DOC_LINES", rules)
        self.assertIn("STUB_DOC_BYTES", rules)
        self.assertIn("MISSING_H2_H3", rules)

    def test_negative_missing_f1_to_f13_concept(self) -> None:
        # Remove F4 concepts from 01-HAL-PCI-BUS-POWER.md
        p01 = self.docs_dir / "01-HAL-PCI-BUS-POWER.md"
        txt = p01.read_text(encoding="utf-8")
        for tok in ("gpuPowerOn_GB20B", "gpuPowerOff_GB20B", "KernelHFRP", "khfrpConstructEngine_IMPL"):
            txt = txt.replace(tok, "REMOVED_TOKEN")
        p01.write_text(txt, encoding="utf-8")

        r = self._run(tiers=(1,), skip_ssh=True)
        self.assertFalse(r.passed)
        f4_errs = [e for e in r.tier_results[1].errors if e.get("feature") == "F4"]
        self.assertTrue(f4_errs, msg=r.tier_results[1].errors)

        # Remove F1 module from README.md
        readme = self.docs_dir / "README.md"
        readme.write_text(readme.read_text(encoding="utf-8").replace("nvidia-peermem", "removed-mod"), encoding="utf-8")
        r2 = self._run(tiers=(1,), skip_ssh=True)
        self.assertFalse(r2.passed)
        self.assertTrue(any(e.get("feature") == "F1" for e in r2.tier_results[1].errors))

    def test_negative_fabricated_citation_oob_and_missing_file(self) -> None:
        p01 = self.docs_dir / "01-HAL-PCI-BUS-POWER.md"
        p01.write_text(
            p01.read_text(encoding="utf-8")
            + "\n- `gpuChildrenPresent_GB20B` at `EXT:/src/nvidia/src/kernel/gpu/arch/blackwell/kern_gpu_gb20b.c:99999`.\n"
            + "- `nv_missing_sym` at `KO:/nvidia/does_not_exist.c:10`.\n",
            encoding="utf-8",
        )
        r = self._run(tiers=(2,))
        self.assertFalse(r.passed)
        rules = {e["rule"] for e in r.tier_results[2].errors}
        self.assertIn("LINE_OUT_OF_RANGE", rules)
        self.assertIn("MISSING_FILE", rules)

    def test_negative_symbol_mismatch_and_nearby_tolerance(self) -> None:
        # Wrong symbol at right file/line -> SYMBOL_MISMATCH
        p01 = self.docs_dir / "01-HAL-PCI-BUS-POWER.md"
        p01.write_text(
            p01.read_text(encoding="utf-8")
            + "\n- `FABRICATED_NONEXISTENT_SYMBOL` at `EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:1`.\n",
            encoding="utf-8",
        )
        r_fail = self._run(tiers=(2,))
        self.assertFalse(r_fail.passed)
        self.assertTrue(any(e["rule"] == "SYMBOL_MISMATCH" for e in r_fail.tier_results[2].errors))

        # Nearby hit within ±3 lines passes with SYMBOL_MATCH_NEARBY
        shutil.copy(FIXTURE_ROOT / "docs" / "01-HAL-PCI-BUS-POWER.md", p01)
        p01.write_text(
            p01.read_text(encoding="utf-8")
            + "\n- `NV_REG_ENABLE_GPU_FIRMWARE` nearby check at `KO:/nvidia/nv-reg.h:1`.\n",
            encoding="utf-8",
        )
        r_near = self._run(tiers=(2,))
        self.assertTrue(r_near.passed, msg=r_near.tier_results[2].errors)
        statuses = r_near.tier_results[2].details["verification_statuses"]
        self.assertGreaterEqual(statuses.get("SYMBOL_MATCH_NEARBY", 0), 1)

        # Priority-2 hex mismatch fails
        p01.write_text(
            p01.read_text(encoding="utf-8")
            + "\n- offset `0xdeadbeef` at `EXT:/src/common/inc/swref/published/blackwell/gb20b/dev_boot.h:2`.\n",
            encoding="utf-8",
        )
        r_hex = self._run(tiers=(2,))
        self.assertFalse(r_hex.passed)
        self.assertTrue(any(e["rule"] == "SYMBOL_MISMATCH" for e in r_hex.tier_results[2].errors))

    def test_negative_path_traversal_and_malformed_ranges(self) -> None:
        p02 = self.docs_dir / "02-GSP-BOOT-AND-RPC.md"
        p02.write_text(
            p02.read_text(encoding="utf-8")
            + "\n- Escape `KO:/../../etc/passwd:1` and `EXT:/../secret/file.c`.\n"
            + "- Bad ranges `KO:/nvidia/nv-reg.h:0` and `KO:/nvidia/nv-reg.h:10-5`.\n",
            encoding="utf-8",
        )
        r = self._run(tiers=(2,))
        self.assertFalse(r.passed)
        rules = {e["rule"] for e in r.tier_results[2].errors}
        self.assertIn("PATH_TRAVERSAL", rules)
        self.assertIn("MALFORMED_LINE_RANGE", rules)

    def test_negative_broken_links_anchors_and_code_exclusions(self) -> None:
        p03 = self.docs_dir / "03-MEMORY-GMMU-UVM.md"
        base_txt = p03.read_text(encoding="utf-8")

        # Fenced & inline links to broken targets MUST be ignored
        p03.write_text(
            base_txt
            + "\nInline `[ignored](99-NOPE.md)` is code.\n```md\n[also ignored](99-NOPE.md#bad)\n```\n",
            encoding="utf-8",
        )
        r_ok = self._run(tiers=(3,))
        self.assertTrue(r_ok.passed, msg=r_ok.tier_results[3].errors)

        # Real relative broken link & broken anchor MUST fail
        p03.write_text(
            base_txt
            + "\nSee [Missing](99-DOES-NOT-EXIST.md) and [Bad Anchor](01-HAL-PCI-BUS-POWER.md#no-such-heading).\n",
            encoding="utf-8",
        )
        r_bad = self._run(tiers=(3,))
        self.assertFalse(r_bad.passed)
        rules = {e["rule"] for e in r_bad.tier_results[3].errors}
        self.assertIn("BROKEN_RELATIVE_LINK", rules)
        self.assertIn("BROKEN_ANCHOR", rules)

    def test_negative_runtime_grounding_contradictions(self) -> None:
        p05 = self.docs_dir / "05-INTR-FAULT-RECOVERY-MODESET.md"
        base_txt = p05.read_text(encoding="utf-8")

        contradictions = [
            ("RUNTIME_CONTRADICTION_UVM_ATS", "Active spark parameter is `uvm_ats_mode=0`."),
            ("RUNTIME_CONTRADICTION_ENABLE_GPU_FW", "Active spark parameter is `EnableGpuFirmware=0`."),
            ("RUNTIME_CONTRADICTION_MODESET", "Active `nvidia-drm` setting is `modeset=1`."),
            ("RUNTIME_CONTRADICTION_PCI_ID", "Device `000f:01:00.0` reports PCI ID `10de:9999`."),
            ("RUNTIME_CONTRADICTION_VERSION", "Installed NVIDIA driver version is `580.99.01`."),
            ("RUNTIME_CONTRADICTION_BAR1", "BAR1 maps 16 GiB framebuffer VRAM."),
        ]
        for expected_rule, line in contradictions:
            p05.write_text(base_txt + "\n" + line + "\n", encoding="utf-8")
            r = self._run(tiers=(3,))
            self.assertFalse(r.passed, msg=f"Expected failure for {expected_rule}")
            rules = {e["rule"] for e in r.tier_results[3].errors}
            self.assertIn(expected_rule, rules, msg=f"Got {rules} for {line!r}")

    def test_negative_clean_room_payloads_and_legitimate_hashes(self) -> None:
        readme = self.docs_dir / "README.md"
        base_txt = readme.read_text(encoding="utf-8")

        # Legitimate 64-char SHA-256 and 128-char SHA-512 MUST pass Tier 4
        sha512 = "a" * 128
        readme.write_text(base_txt + f"\nSHA-512: `{sha512}`\n", encoding="utf-8")
        r_hash = self._run(tiers=(4,))
        self.assertTrue(r_hash.passed, msg=r_hash.tier_results[4].errors)

        # Payload leak checks
        leak_cases = [
            ("HEX_BYTE_ARRAY_PAYLOAD", ", ".join(f"0x{i:02x}" for i in range(18))),
            ("LONG_HEX_BLOB", "0x" + ("ab" * 70)),
            ("XXD_HEX_DUMP", "\n".join(f"000000{i}0: 7f45 4c46 0201 0100 0000 0000 0000 0000" for i in range(4))),
            ("HEX_DWORD_ARRAY_PAYLOAD", ", ".join(f"0x{0x12340000 + i:08x}" for i in range(16))),
            ("BASE64_BLOB_DUMP", ("QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3ODkwMTIz" * 3) + "\n" + ("QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3ODkwMTIz" * 3)),
            ("ELF_MAGIC_DUMP", "f0VMRg" + ("A" * 24)),
            ("RAW_DISASSEMBLY_DUMP", "\n".join(f"000010{i}0: 00112233 mov x0, x1" for i in range(8))),
        ]
        for expected_rule, payload in leak_cases:
            readme.write_text(base_txt + "\n" + payload + "\n", encoding="utf-8")
            r = self._run(tiers=(4,))
            self.assertFalse(r.passed, msg=f"Expected {expected_rule} to fail")
            rules = {e["rule"] for e in r.tier_results[4].errors}
            self.assertIn(expected_rule, rules, msg=f"Got {rules} for {expected_rule}")

        # Non-.md file inside docs_dir MUST fail Tier 4
        readme.write_text(base_txt, encoding="utf-8")
        (self.docs_dir / "gsp_fw.bin").write_bytes(b"\x7fELF")
        r_bin = self._run(tiers=(4,))
        self.assertFalse(r_bin.passed)
        self.assertTrue(any(e["rule"] == "NON_MARKDOWN_FILE" for e in r_bin.tier_results[4].errors))

    def test_negative_destructive_commands_vs_negated_warnings(self) -> None:
        p01 = self.docs_dir / "01-HAL-PCI-BUS-POWER.md"
        base_txt = p01.read_text(encoding="utf-8")

        bad_cmds = [
            "Run `rmmod nvidia` to reset state.",
            "Write `/sys/firmware/efi/efivars/Boot0001`.",
            "```sh\necho 1 > /sys/bus/pci/devices/000f:01:00.0/reset\n```",
            "```sh\nefibootmgr -o 0001\n```",
            "Use `flashrom -p internal` to dump SPI.",
        ]
        for cmd in bad_cmds:
            p01.write_text(base_txt + "\n" + cmd + "\n", encoding="utf-8")
            r = self._run(tiers=(4,))
            self.assertFalse(r.passed, msg=f"Expected failure for {cmd!r}")

    def test_negative_forbidden_model_reference(self) -> None:
        p04 = self.docs_dir / "04-FIFO-CHANNELS-ENGINES.md"
        bad_model = "clau" + "de-test-model"
        p04.write_text(p04.read_text(encoding="utf-8") + f"\nGenerated via {bad_model}.\n", encoding="utf-8")
        r = self._run(tiers=(4,))
        self.assertFalse(r.passed)
        self.assertTrue(any(e["rule"] == "FORBIDDEN_MODEL_REFERENCE" for e in r.tier_results[4].errors))

    def test_regex_edge_cases_and_real_omg_crosswalk(self) -> None:
        # Non-citations (times, PCI IDs, BDFs, URLs) must NOT match CITATION_RE
        non_cit_line = "At 12:34 device 10de:2e12 at 000f:01:00.0 queried https://example.com:443/path."
        self.assertEqual(v.CITATION_RE.findall(non_cit_line), [])

        # Multi-citation line with `;` isolation catches mismatch on second citation even if first symbol matches
        p04 = self.docs_dir / "04-FIFO-CHANNELS-ENGINES.md"
        p04.write_text(
            p04.read_text(encoding="utf-8")
            + "\n- `kfifoConstructHal_GB10B` (`EXT:/src/nvidia/src/kernel/gpu/fifo/arch/blackwell/kernel_fifo_gb10b.c:1`); `NONEXISTENT_BAR` (`KO:/nvidia/nv.c:1,2..3`).\n",
            encoding="utf-8",
        )
        r = self._run(tiers=(2,))
        self.assertFalse(r.passed)
        self.assertTrue(any(e["rule"] == "SYMBOL_MISMATCH" and e["relpath"] == "nvidia/nv.c" for e in r.tier_results[2].errors))

        # Verify real omega-helix OMG: targets in native/gpu/context.om when sibling checkout is available
        real_omg_root = v.resolve_omg_root(REPO_ROOT)
        if (real_omg_root / "native" / "gpu" / "context.om").is_file():
            real_omg_res = v.verify_citations_against_local_roots(
                [
                    {
                        "id": "omg_real_1",
                        "root": "OMG",
                        "relpath": "native/gpu/context.om",
                        "ranges": [[574, 574], [1178, 1178], [1303, 1303], [1343, 1343], [1352, 1352]],
                        "tokens_p1": ["nvstart", "nvchan", "nvsend", "nvpush", "nvwait"],
                        "tokens_p2": [],
                    }
                ],
                {"OMG": real_omg_root},
            )
            self.assertTrue(real_omg_res[0]["ok"], msg=real_omg_res)
        else:
            fixture_omg_res = v.verify_citations_against_local_roots(
                [
                    {
                        "id": "omg_fixture_1",
                        "root": "OMG",
                        "relpath": "native/gpu/context.om",
                        "ranges": [[1, 1]],
                        "tokens_p1": ["nvstart"],
                        "tokens_p2": [],
                    }
                ],
                {"OMG": FIXTURE_ROOT / "omg"},
            )
            self.assertTrue(fixture_omg_res[0]["ok"], msg=fixture_omg_res)

    def test_adaptive_tier3_bound_and_unbound_runtime(self) -> None:
        # Unbound passes by default, fails with --require-nvidia-loaded
        r_unbound_fail = self._run(tiers=(3,), require_nvidia_loaded=True)
        self.assertFalse(r_unbound_fail.passed)
        self.assertTrue(any(e["rule"] == "NVIDIA_UNBOUND_REQUIRED_FAILED" for e in r_unbound_fail.tier_results[3].errors))

        # Unbound fails if modeset=0 override is missing
        rt_bad_modeset = json.loads(json.dumps(self.runtime_unbound))
        rt_bad_modeset["modprobe_d"] = {"/etc/modprobe.d/nvidia-graphics-drivers-kms.conf": "options nvidia_drm modeset=1\n"}
        r_bad_ms = self._run(tiers=(3,), runtime_override=rt_bad_modeset)
        self.assertFalse(r_bad_ms.passed)
        self.assertTrue(any(e["rule"] == "LIVE_MODPROBE_MODESET" for e in r_bad_ms.tier_results[3].errors))

        # Bound state passes when /proc/driver/nvidia/* and uvm_ats_mode=1 are valid
        rt_bound = json.loads(json.dumps(self.runtime_unbound))
        rt_bound["pci_driver_link"] = "/sys/bus/pci/drivers/nvidia"
        rt_bound["lsmod_stdout"] = "Module Size Used by\nnvidia_uvm 100 0\nnvidia 200 1\n"
        rt_bound["proc_version"] = "NVRM version: NVIDIA UNIX Open Kernel Module for aarch64  580.173.02  Release Build\n"
        rt_bound["proc_gpu_info"] = "Model: NVIDIA GB10\nDMA Size: 41 bits\n"
        rt_bound["proc_params"] = "EnableGpuFirmware: 18\n"
        rt_bound["sys_module_params"] = {"/sys/module/nvidia_uvm/parameters/uvm_ats_mode": "1"}

        r_bound = self._run(tiers=(3,), require_nvidia_loaded=True, runtime_override=rt_bound)
        self.assertTrue(r_bound.passed, msg=r_bound.tier_results[3].errors)
        self.assertEqual(r_bound.tier_results[3].details["runtime"]["driver_bound_status"], "NVIDIA_BOUND_VERIFIED")

        # Bound state fails if EnableGpuFirmware != 18 or uvm_ats_mode != 1
        rt_bound_bad = json.loads(json.dumps(rt_bound))
        rt_bound_bad["proc_params"] = "EnableGpuFirmware: 0\n"
        rt_bound_bad["sys_module_params"] = {"/sys/module/nvidia_uvm/parameters/uvm_ats_mode": "0"}
        r_bound_bad = self._run(tiers=(3,), require_nvidia_loaded=True, runtime_override=rt_bound_bad)
        self.assertFalse(r_bound_bad.passed)
        rules = {e["rule"] for e in r_bound_bad.tier_results[3].errors}
        self.assertIn("LIVE_PROC_ENABLE_GPU_FW", rules)
        self.assertIn("LIVE_UVM_ATS_MODE", rules)

    def test_remote_probe_stdin_protocol_local_replay(self) -> None:
        import base64
        import subprocess

        req = {
            "roots": {
                "KO": str(FIXTURE_ROOT / "ko"),
                "EXT": str(FIXTURE_ROOT / "ext"),
            },
            "citations": [
                {
                    "id": "ok1",
                    "root": "KO",
                    "relpath": "nvidia-uvm/uvm_ats.c",
                    "ranges": [[2, 3]],
                    "tokens_p1": ["uvm_ats_mode"],
                    "tokens_p2": [],
                },
                {
                    "id": "trav1",
                    "root": "EXT",
                    "relpath": "../../etc/passwd",
                    "ranges": [[1, 1]],
                    "tokens_p1": ["root"],
                    "tokens_p2": [],
                },
                {
                    "id": "bad1",
                    "root": "EXT",
                    "relpath": "src/nvidia/generated/g_chips2halspec_nvoc.c",
                    "ranges": [[1, 1]],
                    "tokens_p1": ["NONEXISTENT_SYMBOL"],
                    "tokens_p2": [],
                },
            ],
            "include_runtime": False,
        }
        b64 = base64.b64encode(json.dumps(req).encode("utf-8")).decode("ascii")
        script = f"import base64, json\nREQ = json.loads(base64.b64decode({b64!r}).decode('utf-8'))\n" + v.REMOTE_PROBE_BODY
        proc = subprocess.run([sys.executable, "-"], input=script, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        by_id = {r["id"]: r for r in payload["results"]}
        self.assertTrue(by_id["ok1"]["ok"])
        self.assertEqual(by_id["ok1"]["status"], "SYMBOL_MATCH")
        self.assertFalse(by_id["trav1"]["ok"])
        self.assertEqual(by_id["trav1"]["status"], "PATH_TRAVERSAL")
        self.assertFalse(by_id["bad1"]["ok"])
        self.assertEqual(by_id["bad1"]["status"], "SYMBOL_MISMATCH")

    def test_regression_pci_subsys_exempt_and_adjacent_line_contradiction(self) -> None:
        p01 = self.docs_dir / "01-HAL-PCI-BUS-POWER.md"
        base_txt = p01.read_text(encoding="utf-8")

        # Legitimate subsys=10de:0000 on same line as 000f:01:00.0 must pass
        p01.write_text(
            base_txt
            + "\n**Target:** PCI `10de:2e12` at `000f:01:00.0`, `subsys=10de:0000` (subsystem id: `10de:0000`).\n",
            encoding="utf-8",
        )
        r_ok = self._run(tiers=(3,))
        self.assertTrue(r_ok.passed, msg=r_ok.tier_results[3].errors)

        # Adjacent-line wrong PCI ID paired with 000f:01:00.0 must fail
        p01.write_text(base_txt + "\nDevice 000f:01:00.0\nhas PCI ID 10de:9999.\n", encoding="utf-8")
        r_adj_bad = self._run(tiers=(3,))
        self.assertFalse(r_adj_bad.passed)
        self.assertTrue(
            any(e["rule"] == "RUNTIME_CONTRADICTION_PCI_ID" for e in r_adj_bad.tier_results[3].errors),
            msg=r_adj_bad.tier_results[3].errors,
        )

        # Adjacent-line negation or separate BDF must not false-positive
        p01.write_text(
            base_txt
            + "\nDevice 000f:01:00.0\nnot 10de:9999.\nDevice 000f:01:00.0\n0000:00:00.0 reports 10de:9999.\n",
            encoding="utf-8",
        )
        r_adj_ok = self._run(tiers=(3,))
        self.assertTrue(r_adj_ok.passed, msg=r_adj_ok.tier_results[3].errors)

    def test_regression_live_ssh_cid_attribution_with_preceding_omg_citations(self) -> None:
        p01 = self.docs_dir / "01-HAL-PCI-BUS-POWER.md"
        p04 = self.docs_dir / "04-FIFO-CHANNELS-ENGINES.md"
        # Put an OMG: citation first in 01 before remote KO:/EXT: citations, plus a distinct failing KO: citation in 04
        p01.write_text(
            "- `nvstart` (`OMG:/native/gpu/context.om:1`)\n" + p01.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        p04.write_text(
            p04.read_text(encoding="utf-8")
            + "\n- `TARGET_FAIL_TOKEN_XYZ` at `KO:/nvidia/nv-platform.c:1`.\n",
            encoding="utf-8",
        )

        captured_ids: list[str] = []

        def fake_remote_probe(
            citations: list[dict[str, Any]],
            include_runtime: bool,
            ssh_target: str | None = None,
            ssh_timeout: int = 8,
            backoffs: tuple[int, ...] = (15, 45),
        ) -> tuple[dict[str, Any], str, None]:
            res_list: list[dict[str, Any]] = []
            for c in citations:
                captured_ids.append(c["id"])
                if "TARGET_FAIL_TOKEN_XYZ" in c.get("tokens_p1", []):
                    res_list.append(
                        {
                            "id": c["id"],
                            "root": c["root"],
                            "relpath": c["relpath"],
                            "ok": False,
                            "status": "SYMBOL_MISMATCH",
                            "expected_tokens": c["tokens_p1"],
                            "error": "Injected mismatch for attribution test",
                        }
                    )
                else:
                    res_list.append(
                        {
                            "id": c["id"],
                            "root": c["root"],
                            "relpath": c["relpath"],
                            "ok": True,
                            "status": "SYMBOL_MATCH",
                            "matched_tokens": c.get("tokens_p1", []),
                        }
                    )
            return {"results": res_list, "runtime": {}}, "LIVE_SSH_OK (injected)", None

        report = v.verify_docs(
            docs_dir=self.docs_dir,
            repo_root=self.local_roots["OMG"],
            tiers=(2,),
            skip_ssh=False,
            local_roots=None,
            remote_probe_fn=fake_remote_probe,
        )
        self.assertFalse(report.passed)
        self.assertTrue(captured_ids, msg="Expected remote citations to be batched")
        self.assertTrue(all(cid.startswith("r") for cid in captured_ids), msg=captured_ids)
        errs = report.tier_results[2].errors
        self.assertEqual(len(errs), 1, msg=errs)
        self.assertEqual(errs[0]["relpath"], "nvidia/nv-platform.c")
        self.assertTrue(
            any("04-FIFO-CHANNELS-ENGINES.md:" in ref and "KO:/nvidia/nv-platform.c:1" in ref for ref in errs[0]["citations"]),
            msg=errs[0],
        )

    def test_regression_gfm_heading_anchor_underscores_and_double_space_headings(self) -> None:
        slugs = v.extract_heading_slugs("## gpu_test_anchor\n### 3.2 `_checkSum32` & _Italic_ Heading\n")
        self.assertIn("gpu_test_anchor", slugs)
        self.assertIn("32-_checksum32--italic-heading", slugs)

        p01 = self.docs_dir / "01-HAL-PCI-BUS-POWER.md"
        p01_txt = p01.read_text(encoding="utf-8")
        # Replace single-space headings with double-space headings and add underscore heading + anchor link
        p01_txt = p01_txt.replace("# ", "#  ").replace("## ", "##  ").replace("### ", "###  ")
        p01_txt += "\n##  gpu_test_anchor\nSee [anchor](#gpu_test_anchor).\n"
        p01.write_text(p01_txt, encoding="utf-8")

        r = self._run(tiers=(1, 3))
        self.assertTrue(r.passed, msg=f"T1={r.tier_results[1].errors} T3={r.tier_results[3].errors}")

    def test_regression_tier3_modeset_kms_conf_version_negation_and_fw_variants(self) -> None:
        p05 = self.docs_dir / "05-INTR-FAULT-RECOVERY-MODESET.md"
        base_txt = p05.read_text(encoding="utf-8")

        # Valid exceptions: kms.conf (same-line and next-line) and negated older driver version
        p05.write_text(
            base_txt
            + "\n`/etc/modprobe.d/nvidia-graphics-drivers-kms.conf` has `options nvidia_drm modeset=1`.\n"
            + "`/etc/modprobe.d/nvidia-graphics-drivers-kms.conf`:\n```conf\noptions nvidia_drm modeset=1\n```\n"
            + "Unlike older 580.95.05, spark runs 580.173.02.\n"
            + "EnableGpuFirmware=0x12 is 18.\n",
            encoding="utf-8",
        )
        r_ok = self._run(tiers=(3,))
        self.assertTrue(r_ok.passed, msg=r_ok.tier_results[3].errors)

        # Unnegated bypass forms must still fail
        for bad_line in ("EnableGpuFirmware=0x0", "EnableGpuFirmware is 0"):
            p05.write_text(base_txt + "\n" + bad_line + "\n", encoding="utf-8")
            r_bad = self._run(tiers=(3,))
            self.assertFalse(r_bad.passed, msg=f"Expected failure for {bad_line!r}")
            self.assertTrue(
                any(e["rule"] == "RUNTIME_CONTRADICTION_ENABLE_GPU_FW" for e in r_bad.tier_results[3].errors),
                msg=r_bad.tier_results[3].errors,
            )

    def test_regression_tier1_f1_mod_nvidia_not_masked_by_nvidia_uvm(self) -> None:
        readme = self.docs_dir / "README.md"
        txt = readme.read_text(encoding="utf-8")
        # Remove standalone "nvidia" while keeping "nvidia-uvm", "nvidia-modeset", "nvidia-drm", "nvidia-peermem"
        import re as _re

        scrubbed = _re.sub(r"\bnvidia(?:\.ko)?\b(?![_-])", "drv_core", txt)
        readme.write_text(scrubbed, encoding="utf-8")
        r = self._run(tiers=(1,), skip_ssh=True)
        self.assertFalse(r.passed)
        f1_errs = [e for e in r.tier_results[1].errors if e.get("feature") == "F1"]
        self.assertTrue(f1_errs, msg=r.tier_results[1].errors)
        self.assertIn("mod_nvidia", f1_errs[0]["missing_groups"])

    def test_regression_tier2_and_isolation_comma_segments_uniqueness_and_malformed(self) -> None:
        # 1. Stopword/digit fallback fix on multi-citation line (01:70 style and `and`-joined)
        p01 = self.docs_dir / "01-HAL-PCI-BUS-POWER.md"
        base_01 = p01.read_text(encoding="utf-8")
        p01.write_text(
            base_01
            + "\n- **`ChipHal` (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.h:1`, `EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:1, 2-3`):**\n",
            encoding="utf-8",
        )
        cits, _, _ = v.parse_all_citations({"01-HAL-PCI-BUS-POWER.md": p01.read_text(encoding="utf-8")}, min_citations=1)
        last_two = cits[-2:]
        self.assertIn("ChipHal", last_two[1].tokens_p1, msg=last_two)

        # `and`-joined citation with fabricated symbol must fail instead of LINE_RANGE_ONLY
        p01.write_text(
            base_01
            + "\n- `FABRICATED_AND_SYM` (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.h:1` and `KO:/nvidia/nv-reg.h:1`).\n",
            encoding="utf-8",
        )
        r_and = self._run(tiers=(2,))
        self.assertFalse(r_and.passed)
        self.assertTrue(any(e["rule"] == "SYMBOL_MISMATCH" for e in r_and.tier_results[2].errors))

        # 2. Comma-separated segment checking (:2,20 where line 20 lacks matching token) in BOTH local & REMOTE_PROBE_BODY
        seg_root = self.tmpdir / "seg_ext"
        seg_file = seg_root / "src" / "test_seg.c"
        seg_file.parent.mkdir(parents=True, exist_ok=True)
        seg_lines = ["/* header */", "void gpuChildrenPresent_GB20B(void) {}"] + [f"int dummy_line_{i} = {i};" for i in range(3, 26)]
        seg_file.write_text("\n".join(seg_lines) + "\n", encoding="utf-8")

        seg_cit = [
            {
                "id": "seg1",
                "root": "EXT",
                "relpath": "src/test_seg.c",
                "ranges": [[2, 2], [20, 20]],
                "tokens_p1": ["gpuChildrenPresent_GB20B"],
                "tokens_p2": [],
            }
        ]
        # Line 2 has gpuChildrenPresent_GB20B; line 20 is >3 lines away and unrelated
        local_seg_res = v.verify_citations_against_local_roots(seg_cit, {"EXT": seg_root})
        self.assertFalse(local_seg_res[0]["ok"], msg=local_seg_res)
        self.assertEqual(local_seg_res[0]["status"], "SYMBOL_MISMATCH")

        import base64
        import subprocess

        req = {"roots": {"EXT": str(seg_root)}, "citations": seg_cit, "include_runtime": False}
        b64 = base64.b64encode(json.dumps(req).encode("utf-8")).decode("ascii")
        script = f"import base64, json\nREQ = json.loads(base64.b64decode({b64!r}).decode('utf-8'))\n" + v.REMOTE_PROBE_BODY
        proc = subprocess.run([sys.executable, "-"], input=script, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        remote_seg_res = json.loads(proc.stdout)["results"]
        self.assertFalse(remote_seg_res[0]["ok"], msg=remote_seg_res)
        self.assertEqual(remote_seg_res[0]["status"], "SYMBOL_MISMATCH")

        # 3. Overly wide range (> MAX_LINE_RANGE_SPAN) rejected
        p01.write_text(
            base_01 + "\n- `gpuChildrenPresent_GB20B` at `EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:1-2000`.\n",
            encoding="utf-8",
        )
        r_wide = self._run(tiers=(2,))
        self.assertFalse(r_wide.passed)
        self.assertTrue(any(e["rule"] == "MALFORMED_LINE_RANGE" for e in r_wide.tier_results[2].errors))

        # 4. Duplicate citation density inflation blocked (10x same citation fails min_citations=5)
        p01.write_text(
            "\n".join("- `ChipHal` (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:1`)." for _ in range(10)) + "\n",
            encoding="utf-8",
        )
        r_dup = self._run(tiers=(2,), min_citations=5)
        self.assertFalse(r_dup.passed)
        self.assertTrue(
            any(e["rule"] == "CITATION_DENSITY_LOW" and e["file"] == "01-HAL-PCI-BUS-POWER.md" for e in r_dup.tier_results[2].errors),
            msg=r_dup.tier_results[2].errors,
        )

        # 5. Malformed citation syntax caught instead of silently ignored
        p01.write_text(
            base_01
            + "\n- Bad `EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:1-2-3` and `EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:`.\n",
            encoding="utf-8",
        )
        r_mal = self._run(tiers=(2,))
        self.assertFalse(r_mal.passed)
        mal_errs = [e for e in r_mal.tier_results[2].errors if e["rule"] == "MALFORMED_CITATION_SYNTAX"]
        self.assertEqual(len(mal_errs), 2, msg=r_mal.tier_results[2].errors)

    def test_regression_tier4_multiline_dumps_flagged_rmmod_pci_remove_and_fence_negation(self) -> None:
        readme = self.docs_dir / "README.md"
        base_txt = readme.read_text(encoding="utf-8")

        # Positive controls: 200-char URL and 3 labeled SHA-256 lines must pass
        long_url = "https://example.com/" + ("segment/" * 24) + "page.html"
        sha256_a = "a" * 64
        sha256_b = "b" * 64
        sha256_c = "c" * 64
        readme.write_text(
            base_txt
            + f"\nRef: {long_url}\nSHA-256 digests:\n{sha256_a}\n{sha256_b}\n{sha256_c}\n"
            + "```sh\n# DO NOT RUN:\nefibootmgr -b 0001 -B\n```\n",
            encoding="utf-8",
        )
        r_pos = self._run(tiers=(4,))
        self.assertTrue(r_pos.passed, msg=r_pos.tier_results[4].errors)

        # Negative controls for Tier 4 enhancements
        row1 = ", ".join(f"0x{i:02x}" for i in range(10)) + ","
        row2 = ", ".join(f"0x{i:02x}" for i in range(10, 20))
        b64_76 = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3ODkwMTIzYWJjZGVmZ2hpamtsbW5vcHFyc3R1"  # 76 chars
        b64_200 = ("QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3" * 5)  # 200 chars
        disasm_no_bytes = "\n".join(f"000010{i}0: mov x0, x{i}" for i in range(8))

        neg_cases = [
            ("HEX_BYTE_ARRAY_PAYLOAD", f"{row1}\n{row2}"),
            ("BASE64_BLOB_DUMP", f"{b64_76}\n{b64_76}\n{b64_76}"),
            ("BASE64_BLOB_DUMP", b64_200),
            ("LONG_HEX_BLOB", f"{sha256_a}\n{sha256_b}\n{sha256_c}"),
            ("RAW_DISASSEMBLY_DUMP", disasm_no_bytes),
            ("FORBIDDEN_DESTRUCTIVE_RMMOD_NVIDIA", "Run `rmmod -f nvidia` now."),
            ("FORBIDDEN_DESTRUCTIVE_RMMOD_NVIDIA", "Run `modprobe -rf nvidia_uvm` now."),
            ("FORBIDDEN_DESTRUCTIVE_PCIE_REMOVE_WRITE", "echo 1 > /sys/bus/pci/devices/000f:01:00.0/remove"),
            ("FORBIDDEN_DESTRUCTIVE_RMMOD_NVIDIA", "Avoid PCIe FLR; instead run rmmod nvidia_uvm."),
        ]
        for expected_rule, payload in neg_cases:
            readme.write_text(base_txt + "\n" + payload + "\n", encoding="utf-8")
            r_neg = self._run(tiers=(4,))
            self.assertFalse(r_neg.passed, msg=f"Expected failure for {expected_rule}: {payload[:60]!r}")
            rules = {e["rule"] for e in r_neg.tier_results[4].errors}
            self.assertIn(expected_rule, rules, msg=f"Got {rules} for {expected_rule}")

    def test_regression_iter3_tier1_f9_and_bindata_archive_span(self) -> None:
        # 1. F9 kernel_graphics accepts kgrmgr_gb100.c / kernel_graphics.c / KernelGraphics
        p04 = self.docs_dir / "04-FIFO-CHANNELS-ENGINES.md"
        base_04 = p04.read_text(encoding="utf-8")
        p04_gb20b = base_04.replace("kgraphics_gb100.c", "kgrmgr_gb100.c").replace("kgrmgr_gb10b.c", "kernel_graphics.c")
        p04.write_text(p04_gb20b, encoding="utf-8")
        r_f9_ok = self._run(tiers=(1,), skip_ssh=True)
        self.assertTrue(r_f9_ok.passed, msg=r_f9_ok.tier_results[1].errors)

        # Removing all kernel_graphics terms still fails F9
        p04_no_kg = p04_gb20b
        for tok in ("kgrmgr_gb100.c", "kernel_graphics.c", "KernelGraphics"):
            p04_no_kg = p04_no_kg.replace(tok, "REMOVED_KG")
        p04.write_text(p04_no_kg, encoding="utf-8")
        r_f9_fail = self._run(tiers=(1,), skip_ssh=True)
        self.assertFalse(r_f9_fail.passed)
        f9_errs = [e for e in r_f9_fail.tier_results[1].errors if e.get("feature") == "F9"]
        self.assertTrue(f9_errs, msg=r_f9_fail.tier_results[1].errors)
        self.assertIn("kernel_graphics", f9_errs[0]["missing_groups"])

        # 2. g_bindata_*.c large span (13358-26815) verified at start/end boundaries locally and in REMOTE_PROBE_BODY
        bd_root = self.tmpdir / "bd_ext"
        bd_file = bd_root / "src" / "nvidia" / "generated" / "g_bindata_kgspGetBinArchiveGspRmBoot_GB20B.c"
        bd_file.parent.mkdir(parents=True, exist_ok=True)
        bd_lines = ["/* pad */"] * 30010
        bd_lines[13357] = "static const BINDATA_STORAGE_PVT g_boot_dbg = { 0 };"
        bd_lines[20000] = "static const int middle_only_marker = 1;"
        bd_lines[26814] = "const BINDATA_ARCHIVE *kgspGetBinArchiveGspRmBoot_GB20B(void) { return &g_arc; }"
        bd_file.write_text("\n".join(bd_lines) + "\n", encoding="utf-8")

        bd_cit_ok = [
            {
                "id": "bd_ok",
                "root": "EXT",
                "relpath": "src/nvidia/generated/g_bindata_kgspGetBinArchiveGspRmBoot_GB20B.c",
                "ranges": [[13358, 26815]],
                "tokens_p1": ["kgspGetBinArchiveGspRmBoot_GB20B"],
                "tokens_p2": [],
            }
        ]
        bd_cit_mid_only = [
            {
                "id": "bd_mid",
                "root": "EXT",
                "relpath": "src/nvidia/generated/g_bindata_kgspGetBinArchiveGspRmBoot_GB20B.c",
                "ranges": [[13358, 26815]],
                "tokens_p1": ["middle_only_marker"],
                "tokens_p2": [],
            }
        ]
        bd_cit_too_wide = [
            {
                "id": "bd_wide",
                "root": "EXT",
                "relpath": "src/nvidia/generated/g_bindata_kgspGetBinArchiveGspRmBoot_GB20B.c",
                "ranges": [[1, 30005]],
                "tokens_p1": ["kgspGetBinArchiveGspRmBoot_GB20B"],
                "tokens_p2": [],
            }
        ]
        self.assertTrue(v.verify_citations_against_local_roots(bd_cit_ok, {"EXT": bd_root})[0]["ok"])
        mid_res = v.verify_citations_against_local_roots(bd_cit_mid_only, {"EXT": bd_root})[0]
        self.assertFalse(mid_res["ok"], msg=mid_res)
        self.assertEqual(mid_res["status"], "SYMBOL_MISMATCH")
        wide_res = v.verify_citations_against_local_roots(bd_cit_too_wide, {"EXT": bd_root})[0]
        self.assertFalse(wide_res["ok"], msg=wide_res)
        self.assertEqual(wide_res["status"], "LINE_RANGE_TOO_WIDE")

        import base64
        import subprocess

        req = {"roots": {"EXT": str(bd_root)}, "citations": bd_cit_ok + bd_cit_mid_only, "include_runtime": False}
        b64 = base64.b64encode(json.dumps(req).encode("utf-8")).decode("ascii")
        script = f"import base64, json\nREQ = json.loads(base64.b64decode({b64!r}).decode('utf-8'))\n" + v.REMOTE_PROBE_BODY
        proc = subprocess.run([sys.executable, "-"], input=script, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        by_id = {item["id"]: item for item in json.loads(proc.stdout)["results"]}
        self.assertTrue(by_id["bd_ok"]["ok"], msg=by_id["bd_ok"])
        self.assertFalse(by_id["bd_mid"]["ok"], msg=by_id["bd_mid"])

    def test_regression_iter3_omg_table_pipe_sentence_tib_decimal_hex_and_fn(self) -> None:
        omg_root = self.tmpdir / "omg_local"
        om_file = omg_root / "native" / "gpu" / "test_ctx.om"
        om_file.parent.mkdir(parents=True, exist_ok=True)
        om_lines = (
            [
                "fn nvstart to bool",
                "put nvstage 0 1",
            ]
            + [f"put nvtmp 0 {i}" for i in range(18)]
            + [
                "r = fopen nvctl 0 len nvctl 524290 0",  # line 21 (20 lines inside fn nvstart)
                "dev = nvalc root 128 56",              # line 22 (0x0080)
                "subd = nvalc dev 8320 4",              # line 23 (0x2080)
                "if ge va 1099511627776",               # line 24 (0x10000000000)
                "small = add x 1",                      # line 25 (small decimal 1 must NOT satisfy 0x0001)
                "end",
                "fn nvother to bool",
                "ret true",
                "end",
            ]
        )
        om_file.write_text("\n".join(om_lines) + "\n", encoding="utf-8")

        p04 = self.docs_dir / "04-FIFO-CHANNELS-ENGINES.md"
        base_04 = p04.read_text(encoding="utf-8")
        p04.write_text(
            base_04
            + "\n| `nvstart` (`OMG:/native/gpu/test_ctx.om:21`), `128=0x0080` (`OMG:/native/gpu/test_ctx.om:22`), `NV_ESC_TEST` (`0x2080` at `OMG:/native/gpu/test_ctx.om:23`) | `NVOS32_ATTR_COHERENCY_` (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.h:1`) |\n"
            + "- `GR_CTX_BUFFER_` (`EXT:/src/nvidia/generated/g_chips2halspec_nvoc.h:1`). Addresses < 1 TiB (`0x10000000000`, `OMG:/native/gpu/test_ctx.om:24`) and PiB/EiB limits.\n",
            encoding="utf-8",
        )
        cits, _, parse_errs = v.parse_all_citations({"04-FIFO-CHANNELS-ENGINES.md": p04.read_text(encoding="utf-8")}, min_citations=1)
        self.assertEqual(parse_errs, [])
        omg_cits = [c for c in cits if c.root == "OMG" and c.relpath == "native/gpu/test_ctx.om"]
        self.assertEqual(len(omg_cits), 4, msg=omg_cits)
        reqs = [
            {
                "id": f"om{idx}",
                "root": c.root,
                "relpath": c.relpath,
                "ranges": [list(r) for r in c.ranges],
                "tokens_p1": c.tokens_p1,
                "tokens_p2": c.tokens_p2,
            }
            for idx, c in enumerate(omg_cits)
        ]
        res = v.verify_citations_against_local_roots(reqs, {"OMG": omg_root})
        self.assertTrue(all(item["ok"] for item in res), msg=res)
        self.assertEqual(res[0]["status"], "SYMBOL_MATCH_NEARBY")

        # Negative controls: wrong enclosing function name, wrong hex constant, and <16 decimal non-match
        bad_reqs = [
            {"id": "bad_fn", "root": "OMG", "relpath": "native/gpu/test_ctx.om", "ranges": [[21, 21]], "tokens_p1": ["nvother"], "tokens_p2": []},
            {"id": "bad_hex", "root": "OMG", "relpath": "native/gpu/test_ctx.om", "ranges": [[22, 22]], "tokens_p1": [], "tokens_p2": ["0xdeadbeef"]},
            {"id": "bad_small", "root": "OMG", "relpath": "native/gpu/test_ctx.om", "ranges": [[25, 25]], "tokens_p1": [], "tokens_p2": ["0x0001"]},
        ]
        bad_res = v.verify_citations_against_local_roots(bad_reqs, {"OMG": omg_root})
        for item in bad_res:
            self.assertFalse(item["ok"], msg=item)
            self.assertEqual(item["status"], "SYMBOL_MISMATCH", msg=item)

    def test_regression_iter3_tier2_n3_comma_space_tail_and_tier3_n6_n7_n8(self) -> None:
        # N3: , <oob> range tail must be parsed and caught
        p01 = self.docs_dir / "01-HAL-PCI-BUS-POWER.md"
        base_01 = p01.read_text(encoding="utf-8")
        p01.write_text(
            base_01 + "\n- `ChipHal` at `EXT:/src/nvidia/generated/g_chips2halspec_nvoc.c:1, 99999`.\n",
            encoding="utf-8",
        )
        r_n3 = self._run(tiers=(2,))
        self.assertFalse(r_n3.passed)
        self.assertTrue(any(e["rule"] == "LINE_OUT_OF_RANGE" for e in r_n3.tier_results[2].errors), msg=r_n3.tier_results[2].errors)

        # N7 & N8: disable and whereas negations pass cleanly
        p05 = self.docs_dir / "05-INTR-FAULT-RECOVERY-MODESET.md"
        base_05 = p05.read_text(encoding="utf-8")
        p05.write_text(
            base_05
            + "\n`NVreg_EnableGpuFirmware=0` | Optional module param to disable GSP-RM (spark uses 18).\n"
            + "Some distros pass `modeset=1` for Wayland, whereas spark keeps `modeset=0`.\n"
            + "Not `10de:9999`\nis at `000f:01:00.0`.\n",
            encoding="utf-8",
        )
        r_n78 = self._run(tiers=(3,))
        self.assertTrue(r_n78.passed, msg=r_n78.tier_results[3].errors)

        # N6: preceding-line PCI ID mismatch caught
        p05.write_text(base_05 + "\nDevice ID `10de:9999`\nis at `000f:01:00.0`.\n", encoding="utf-8")
        r_n6 = self._run(tiers=(3,))
        self.assertFalse(r_n6.passed)
        self.assertTrue(
            any(e["rule"] == "RUNTIME_CONTRADICTION_PCI_ID" for e in r_n6.tier_results[3].errors),
            msg=r_n6.tier_results[3].errors,
        )

    def test_regression_iter3_tier4_n9_n10_n11b_n12_n13_n14_n16(self) -> None:
        readme = self.docs_dir / "README.md"
        base_txt = readme.read_text(encoding="utf-8")

        # Positive controls: 3x 96-hex SHA-384 digests, comma-list negation, and contiguous # DO NOT block
        sha384_a = "a" * 96
        sha384_b = "b" * 96
        sha384_c = "c" * 96
        readme.write_text(
            base_txt
            + f"\nSHA-384 digests:\n{sha384_a}\n{sha384_b}\n{sha384_c}\n"
            + "Never run `efibootmgr`, `flashrom`, or `rmmod nvidia`.\n"
            + "```sh\n# DO NOT RUN:\nefibootmgr -b 0001 -B\nrmmod nvidia\n```\n",
            encoding="utf-8",
        )
        r_pos = self._run(tiers=(4,))
        self.assertTrue(r_pos.passed, msg=r_pos.tier_results[4].errors)

        b64_80 = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3ODkwMTIzYWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4"  # 80 chars
        b64_120 = b64_80 + ("QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo0NTY3"[:40])  # 120 chars
        neg_cases = [
            ("BASE64_BLOB_DUMP", f"{b64_80}\n{b64_80}\n{b64_80}"),  # N9: 80-col wrapped b64
            ("BASE64_BLOB_DUMP", b64_120),  # N16: 120-char single-line b64
            ("RAW_DISASSEMBLY_DUMP", "\n".join(f"000010{i}0: MOV R0, R{i}" for i in range(8))),  # N10: uppercase no-bytes
            ("RAW_DISASSEMBLY_DUMP", "\n".join(f"/*000{i}0*/ MOV R0, R{i};" for i in range(8))),  # N10: SASS prefix
            ("HEX_BYTE_ARRAY_PAYLOAD", "\n".join(f"  0x{i:02x}, 0x{i + 1:02x}," for i in range(0, 16, 2))),  # N11b: 2x8
            ("FORBIDDEN_DESTRUCTIVE_RMMOD_NVIDIA", "Avoid touching UEFI, and run rmmod nvidia to reload."),  # N12
            ("FORBIDDEN_DESTRUCTIVE_PCIE_FLR_WRITE", "dd if=/dev/zero of=/sys/bus/pci/devices/000f:01:00.0/reset"),  # N13
            ("FORBIDDEN_DESTRUCTIVE_RMMOD_NVIDIA", "```sh\n# DO NOT RUN:\nlspci -nn\nrmmod nvidia\n```"),  # N14
        ]
        for expected_rule, payload in neg_cases:
            readme.write_text(base_txt + "\n" + payload + "\n", encoding="utf-8")
            r_neg = self._run(tiers=(4,))
            self.assertFalse(r_neg.passed, msg=f"Expected failure for {expected_rule}: {payload[:60]!r}")
            rules = {e["rule"] for e in r_neg.tier_results[4].errors}
            self.assertIn(expected_rule, rules, msg=f"Got {rules} for {expected_rule}")


if __name__ == "__main__":
    unittest.main()
