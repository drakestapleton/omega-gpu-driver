"""Check offline GB20B composition against the pinned vendor bytes and radix layout."""
import argparse
import hashlib
import struct
import subprocess
from pathlib import Path

PAGE = 4096
BASE = 1048576
FW = "32cb7cf3e77f97e92f6e92135939ccb3ba382748144569c0dfccf3338d43d963"
PARTS = {
    "bl.img": "6da8510c912ccd5a8b73f9a5cce9e0f4ea657aa430431d2f8e4874834aeadb94",
    "fmc.img": "b92f83c1250019af11162d9ee471b8fb74081ea598cf6added0bee7a3663e2be",
    "fmc.hash": "4a5854c785fa7a9ea4aaabb52f6c9838242f81506659ff413da0f4b8ac1f40bf",
    "fmc.pubkey": "54076b108ad3da65e09f675d88efd553340a0c0653cf13372f4e30dd6ab17e7c",
    "fmc.sig": "6c5fbbf096efff9d0f47d4cc70096898f059579154464e6c3b972d2e606f1334",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def span(path, digest):
    body = path.read_bytes()
    if sha(body) != digest:
        raise ValueError(f"wrong firmware input {path.name}")
    return body


def check(exe, fw, inputs):
    firmware = span(fw, FW)
    image = firmware[64:64 + 74969088]
    signature = firmware[74969199:74969199 + 4096]
    boot, fmc, fmc_hash, pubkey, signed = [span(inputs / k, v) for k, v in PARTS.items()]
    source = b"".join([image, signature, boot, fmc, fmc_hash, pubkey, signed])
    def run(mode, data):
        return subprocess.run([exe], input=bytes([mode]) + data, capture_output=True, timeout=120)
    small = run(1, source)
    assert (small.returncode, small.stdout) == (3, b""), "old capacity must refuse before output"
    for bad in (source[:-1], source + b"x"):
        refused = run(0, bad)
        assert (refused.returncode, refused.stdout) == (2, b""), "incomplete or surplus input admitted"
    regular = run(0, source)
    assert regular.returncode == 0, regular.returncode
    dirty = run(2, source)
    assert dirty.returncode == 0 and regular.stdout == dirty.stdout, "uncleared reused arena"
    aligned = run(3, source)
    assert aligned.returncode == 0 and regular.stdout == aligned.stdout, "aligned and unaligned inputs differ"
    out = memoryview(regular.stdout)
    arena, cot = out[:-868], out[-868:]
    def word(data, offset):
        return struct.unpack_from("<Q", data, offset)[0]
    def at(data, offset):
        address = word(data, offset)
        assert BASE <= address < BASE + len(arena)
        return address - BASE
    radix = at(arena, 16)
    assert word(arena, 24) == len(image)
    # Three levels; check every intermediate and leaf pointer, including the final partial page.
    pages = (len(image) + PAGE - 1) // PAGE
    levels = [(pages + 512**i - 1) // 512**i for i in (3, 2, 1, 0)]
    current = radix
    for count, children in zip(levels, levels[1:]):
        child = current + PAGE * count
        for i in range(children):
            assert at(arena, current + i * 8) == child + i * PAGE, (current, i)
        assert not any(arena[current + children * 8:child]), "nonzero radix padding"
        current = child
    assert arena[current:current + len(image)] == image, "firmware bytes changed"
    assert not any(arena[current + len(image):current + pages * PAGE])
    for data, ref, offset in [(arena, boot, 32), (arena, signature, 72), (cot, fmc, 12)]:
        start = at(data, offset)
        assert arena[start:start + len(ref)] == ref
    assert word(arena, 40) == len(boot) and word(arena, 80) == len(signature)
    assert (word(arena, 48), word(arena, 56), word(arena, 64)) == (61440, 2560, 0)
    assert struct.unpack_from("<I", cot)[0] == (3 << 30)
    assert struct.unpack_from("<HH", cot, 8) == (2, 860)
    assert cot[44:92] == fmc_hash and cot[92:476] == pubkey and cot[476:860] == signed
    assert at(arena, at(cot, 860) + 16) == 0
    print(f"PASS {len(arena)} staged bytes, {len(image)} firmware bytes, {pages} data pages, {len(cot)} COT bytes")
    print(f"arena_sha256 {sha(arena)}\ncot_sha256 {sha(cot)}")
    print("PASS undersized arena, short/trailing input, dirty high pages and aligned/unaligned copies")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("exe", "firmware", "package"):
        ap.add_argument(name, type=Path)
    args = ap.parse_args()
    check(args.exe.resolve(), args.firmware, args.package)
