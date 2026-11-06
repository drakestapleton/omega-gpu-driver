#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
# Independent checker for tests/uvm_trace.om. It does not call the Omega
# binary. It recomputes every status from the printed request, rebuilds every
# fault packet, and walks the dumped page-table bytes itself.
#
# Constants, WolframLanguageEvaluator:
#   2^12 -> 4096, 2^16 -> 65536, 2^21 -> 2097152
#   2^31 -> 2147483648, 16*4096 -> 65536
#   2^32 -> 4294967296, 2^28 -> 268435456
#   2^57 -> 144115188075855872, 2^52 -> 4503599627370496
#   BitAnd[2^52-1, BitNot[2^12-1]] -> 4503599627366400
#   BitAnd[2^52-1, BitNot[2^8-1]] -> 4503599627370240
#   2^20-1 -> 1048575
#   {2^1-1, 2^9-1, 2^8-1, 2^5-1} -> {1, 511, 255, 31}

import sys

PG4 = 4096
PG64 = 65536
PG2 = 2097152
PAGES = (PG4, PG64, PG2)
POOL = 2147483648
POOL_BYTES = 65536
VA_BASE = 4294967296
VA_WIN = 268435456
VA_MAX = 144115188075855872
PA_MAX = 4503599627370496
PDE_MASK = 4503599627366400
BIG_MASK = 4503599627370240
PN_LO = 1048575
# level lo/hi. Index 5 is PT_BIG, index 6 is PT_SMALL. Both hang off PD0.
LO = (56, 47, 38, 29, 21, 16, 12)
HI = (56, 55, 46, 37, 28, 20, 20)
# width masks for those levels: 1, 9, 9, 9, 8, 5, 9 bits.
MASK = (1, 511, 511, 511, 255, 31, 511)

UVOK = 0
UVEINVAL = 1
UVEALIGN = 2
UVEBUSY = 3
UVENOM = 4
UVENOENT = 5
UVERANGE = 6
UVIGN = 8
UVREPLAY = 9
UVCANCEL = 10
UVFATAL = 11
UVFREE = 21
UVMAPPED = 22
UVCONF = 23
UVMISS = 24


class Fail(Exception):
    pass


def die(msg):
    raise Fail(msg)


def fields(line):
    out = {}
    for part in line.split():
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = int(v)
    return out


def load64(mem, off):
    if off < 0 or off + 8 > POOL_BYTES:
        die("walk offset %d outside the pool" % off)
    return int.from_bytes(mem[off:off + 8], "little")


def in_pool(pa):
    return pa >= POOL and pa + PG4 <= POOL + POOL_BYTES and (pa & (PG4 - 1)) == 0


def index(va, lv):
    return (va >> LO[lv]) & MASK[lv]


def decode_pte(v):
    return {"pa": v & PDE_MASK, "ap": (v >> 1) & 3, "pcf": (v >> 3) & 31, "v": v & 1}


def follow_pde(v, mask):
    if v & 1:
        return None
    if ((v >> 1) & 3) == 0:
        return None
    if ((v >> 1) & 3) != 2 or ((v >> 3) & 7) != 2:
        die("PDE aperture/PCF is not SYS/2: %x" % v)
    pa = v & mask
    if not in_pool(pa):
        die("PDE address %d is outside the pool" % pa)
    return pa - POOL


def walk_one(mem, va, page):
    tbl = 0
    for lv in range(4):
        v = load64(mem, tbl + index(va, lv) * 8)
        if v & 1:
            return UVCONF, None
        if ((v >> 1) & 3) == 0:
            return UVMISS, None
        child = follow_pde(v, PDE_MASK)
        if child is None:
            return UVCONF, None
        tbl = child
    ent = tbl + index(va, 4) * 16
    w0 = load64(mem, ent)
    w1 = load64(mem, ent + 8)
    if page == PG2:
        if w0 & 1:
            return UVMAPPED, decode_pte(w0)
        if ((w0 >> 1) & 3) or ((w1 >> 1) & 3):
            return UVCONF, None
        return UVFREE, None
    if page == PG64:
        if (w0 & 1) or ((w1 >> 1) & 3):
            return UVCONF, None
        if ((w0 >> 1) & 3) == 0:
            return UVMISS, None
        child = follow_pde(w0, BIG_MASK)
        if child is None:
            return UVCONF, None
        v = load64(mem, child + index(va, 5) * 8)
        if v & 1:
            return UVMAPPED, decode_pte(v)
        return UVFREE, None
    if (w1 & 1) or ((w0 >> 1) & 3):
        return UVCONF, None
    if ((w1 >> 1) & 3) == 0:
        return UVMISS, None
    child = follow_pde(w1, PDE_MASK)
    if child is None:
        return UVCONF, None
    v = load64(mem, child + index(va, 6) * 8)
    if v & 1:
        return UVMAPPED, decode_pte(v)
    return UVFREE, None


def collect(mem):
    found = {}

    def upper(tbl, lv, base):
        n = MASK[lv] + 1
        for i in range(n):
            v = load64(mem, tbl + i * 8)
            if v == 0:
                continue
            child = follow_pde(v, PDE_MASK)
            if child is None:
                die("upper level %d entry %d is not a PDE" % (lv, i))
            va = base | (i << LO[lv])
            if lv < 3:
                upper(child, lv + 1, va)
            else:
                pd0(child, va)

    def pd0(tbl, base):
        for i in range(256):
            w0 = load64(mem, tbl + i * 16)
            w1 = load64(mem, tbl + i * 16 + 8)
            va = base | (i << 21)
            if w0 & 1:
                found[va] = (PG2, decode_pte(w0))
            elif (w0 >> 1) & 3:
                child = follow_pde(w0, BIG_MASK)
                if child is None:
                    die("PD0 big half %d is not a PDE" % i)
                leaf(child, va, PG64, 5, 32)
            if w1 & 1:
                die("PD0 small half %d has the PTE valid bit" % i)
            if (w1 >> 1) & 3:
                child = follow_pde(w1, PDE_MASK)
                if child is None:
                    die("PD0 small half %d is not a PDE" % i)
                leaf(child, va, PG4, 6, 512)

    def leaf(tbl, base, page, lv, n):
        for j in range(n):
            v = load64(mem, tbl + j * 8)
            if v == 0:
                continue
            if (v & 1) == 0:
                die("leaf page has a non-PTE")
            found[base | (j << LO[lv])] = (page, decode_pte(v))

    upper(0, 0, 0)
    return found
def overlap(a, asz, b, bsz):
    return a < b + bsz and b < a + asz


def pool_hit(pa, sz):
    return overlap(pa, sz, POOL, POOL_BYTES)


def find_res(reservations, va):
    for r in reservations:
        if r["va"] <= va < r["va"] + r["sz"]:
            return r
    return None


def res_overlap(reservations, va, sz):
    for r in reservations:
        if overlap(va, sz, r["va"], r["sz"]):
            return True
    return False


def expect_alloc(reservations, va, sz, pg):
    if pg not in PAGES or sz == 0 or sz % pg:
        return UVEINVAL
    if va % pg:
        return UVEALIGN
    if va < VA_BASE or sz > (VA_BASE + VA_WIN) - va:
        return UVERANGE
    if res_overlap(reservations, va, sz):
        return UVEBUSY
    return UVOK


def expect_fit(reservations, sz, pg):
    if pg not in PAGES or sz == 0 or sz % pg:
        return UVEINVAL, 0
    if sz > VA_WIN:
        return UVERANGE, 0
    off = VA_BASE
    while off < VA_BASE + VA_WIN:
        if off % pg == 0 and not res_overlap(reservations, off, sz):
            if sz <= (VA_BASE + VA_WIN) - off:
                return UVOK, off
        off += pg
    return UVENOM, 0


def expect_bind(reservations, va, pa):
    r = find_res(reservations, va)
    if r is None:
        return UVENOENT
    if pa % r["pg"]:
        return UVEALIGN
    if pa >= PA_MAX or pool_hit(pa, r["pg"]):
        return UVERANGE
    return UVOK


def expect_map(mem, va, pa, sz, pg, ap, pcf):
    if pg not in PAGES or sz == 0 or sz > pg * 8 or sz % pg:
        return UVEINVAL
    if va % pg or pa % pg:
        return UVEALIGN
    if va >= VA_MAX or sz > VA_MAX - va:
        return UVERANGE
    if pa >= PA_MAX or sz > PA_MAX - pa or pool_hit(pa, sz):
        return UVERANGE
    if ap > 3 or pcf > 31:
        return UVEINVAL
    off = 0
    while off < sz:
        rc, _ = walk_one(mem, va + off, pg)
        if rc == UVMAPPED or rc == UVCONF:
            return UVEBUSY
        off += pg
    return UVOK


def expect_unmap(mem, va, sz, pg):
    if pg not in PAGES or sz == 0 or sz > pg * 8 or sz % pg:
        return UVEINVAL
    if va % pg:
        return UVEALIGN
    if va >= VA_MAX or sz > VA_MAX - va:
        return UVERANGE
    off = 0
    while off < sz:
        rc, _ = walk_one(mem, va + off, pg)
        if rc != UVMAPPED:
            return UVENOENT
        off += pg
    return UVOK


def encode_pkt(va, ts, typ, rep, acc, en, val, cli):
    raw = bytearray(32)

    def put(n, v):
        raw[n * 4:n * 4 + 4] = (v & 0xFFFFFFFF).to_bytes(4, "little")

    put(2, ((va >> 12) & PN_LO) << 12)
    put(3, va >> 32)
    put(4, ts & 0xFFFFFFFF)
    put(5, ts >> 32)
    w = typ & 31
    w |= (rep & 1) << 7
    w |= (cli & 127) << 8
    w |= (acc & 15) << 16
    w |= (en & 1) << 30
    w |= (val & 1) << 31
    put(7, w)
    return raw.hex()


def decode_pkt(hexbytes):
    raw = bytes.fromhex(hexbytes)
    if len(raw) != 32:
        die("packet is %d bytes" % len(raw))

    def get(n):
        return int.from_bytes(raw[n * 4:n * 4 + 4], "little")

    w2, w3, w7 = get(2), get(3), get(7)
    pn = (w2 >> 12) | (w3 << 20)
    return {
        "va": pn << 12,
        "ts": get(4) | (get(5) << 32),
        "typ": w7 & 31,
        "rep": (w7 >> 7) & 1,
        "cli": (w7 >> 8) & 127,
        "acc": (w7 >> 16) & 15,
        "en": (w7 >> 30) & 1,
        "val": (w7 >> 31) & 1,
    }


def policy(reservations, pkt):
    if pkt["val"] == 0:
        return UVIGN
    if pkt["en"] == 0 or pkt["rep"] == 0 or pkt["typ"] >= 3:
        return UVFATAL
    r = find_res(reservations, pkt["va"])
    if r is None or r["pa"] == 0:
        return UVCANCEL
    if r["ro"] and pkt["acc"] in (1, 2):
        return UVFATAL
    return UVREPLAY


def replay_leaf(reservations, va):
    r = find_res(reservations, va)
    off = (va - r["va"]) & ~(r["pg"] - 1)
    pcf = 4 if r["ro"] else 0
    return r["va"] + off, r["pa"] + off, r["pg"], pcf


def check(text):
    lines = [ln.rstrip("\n") for ln in text.splitlines() if ln.strip()]
    if not lines or lines[-1] != "DONE rc=0":
        die("trace does not end with DONE rc=0")
    mem = bytearray(POOL_BYTES)
    reservations = []
    leaves = {}
    prev_sum = None
    saw = {"overlap": 0, "misalign": 0, "range": 0, "replay": 0, "fatal": 0, "ignore": 0, "cancel": 0, "ro": 0}
    i = 0
    while i < len(lines):
        line = lines[i]
        kind = line.split()[0]
        f = fields(line)
        if kind == "INIT":
            if f.get("rc") != UVOK:
                die("INIT rc %s" % f.get("rc"))
        elif kind == "ALLOC":
            exp = expect_alloc(reservations, f["va"], f["sz"], f["pg"])
            if f["rc"] != exp:
                die("ALLOC rc %d, checker wants %d (%s)" % (f["rc"], exp, line))
            if exp == UVOK:
                reservations.append({"va": f["va"], "sz": f["sz"], "pg": f["pg"], "pa": 0, "ro": 0})
            if exp == UVEBUSY:
                saw["overlap"] += 1
            if exp == UVEALIGN:
                saw["misalign"] += 1
            if exp == UVERANGE:
                saw["range"] += 1
        elif kind == "FIT":
            exp, va = expect_fit(reservations, f["sz"], f["pg"])
            if f["rc"] != exp or (exp == UVOK and f["va"] != va):
                die("FIT rc %d va %s, checker wants %d va %d" % (f["rc"], f.get("va"), exp, va))
            if exp == UVOK:
                reservations.append({"va": va, "sz": f["sz"], "pg": f["pg"], "pa": 0, "ro": 0})
        elif kind == "BIND":
            exp = expect_bind(reservations, f["va"], f["pa"])
            if f["rc"] != exp:
                die("BIND rc %d, checker wants %d (%s)" % (f["rc"], exp, line))
            if exp == UVOK:
                find_res(reservations, f["va"])["pa"] = f["pa"]
            if exp == UVEALIGN:
                saw["misalign"] += 1
        elif kind == "PROT":
            r = find_res(reservations, f["va"])
            exp = UVOK if r is not None else UVENOENT
            if f["rc"] != exp:
                die("PROT rc %d, checker wants %d" % (f["rc"], exp))
            if exp == UVOK:
                r["ro"] = f["ro"]
        elif kind == "MAP":
            exp = expect_map(mem, f["va"], f["pa"], f["sz"], f["pg"], f["ap"], f["pcf"])
            if f["rc"] != exp:
                die("MAP rc %d, checker wants %d (%s)" % (f["rc"], exp, line))
            if exp == UVOK:
                off = 0
                while off < f["sz"]:
                    leaves[f["va"] + off] = (f["pa"] + off, f["pg"], f["ap"], f["pcf"])
                    off += f["pg"]
            if exp == UVEBUSY:
                saw["overlap"] += 1
            if exp == UVEALIGN:
                saw["misalign"] += 1
            if exp == UVERANGE:
                saw["range"] += 1
        elif kind == "UNMAP":
            exp = expect_unmap(mem, f["va"], f["sz"], f["pg"])
            if f["rc"] != exp:
                die("UNMAP rc %d, checker wants %d (%s)" % (f["rc"], exp, line))
            if exp == UVOK:
                off = 0
                while off < f["sz"]:
                    del leaves[f["va"] + off]
                    off += f["pg"]
            if exp == UVEALIGN:
                saw["misalign"] += 1
        elif kind == "ENC":
            if i + 3 >= len(lines):
                die("truncated fault block")
            pkt = lines[i + 1]
            dec = fields(lines[i + 2])
            serve = fields(lines[i + 3])
            if not pkt.startswith("PKT") or not lines[i + 2].startswith("DEC") or not lines[i + 3].startswith("SERVE"):
                die("fault block is not ENC/PKT/DEC/SERVE")
            expect_hex = encode_pkt(f["va"], f["ts"], f["typ"], f["rep"], f["acc"], f["en"], f["val"], f["cli"])
            if pkt[3:] != expect_hex:
                die("packet bytes differ from the independent encoder")
            got = decode_pkt(pkt[3:])
            for k in ("va", "ts", "typ", "rep", "acc", "en", "val", "cli"):
                if dec.get(k) != got[k]:
                    die("DEC %s is %s, packet says %s" % (k, dec.get(k), got[k]))
            act = policy(reservations, got)
            if serve.get("act") != act or serve.get("rc") != act:
                die("SERVE act %s rc %s, checker wants %d" % (serve.get("act"), serve.get("rc"), act))
            if act == UVREPLAY:
                saw["replay"] += 1
                leaf_va, leaf_pa, leaf_pg, leaf_pcf = replay_leaf(reservations, got["va"])
                rc, _ = walk_one(mem, leaf_va, leaf_pg)
                if rc != UVMAPPED:
                    leaves[leaf_va] = (leaf_pa, leaf_pg, 2, leaf_pcf)
            elif act == UVFATAL:
                saw["fatal"] += 1
            elif act == UVIGN:
                saw["ignore"] += 1
            elif act == UVCANCEL:
                saw["cancel"] += 1
            i += 3
        elif kind == "SUM":
            prev_sum = f.get("SUM")
            if prev_sum is None:
                # "SUM 1294" has no '='; fields() missed it.
                prev_sum = int(line.split()[1])
        elif kind == "DUMP":
            words = {}
            i += 1
            while i < len(lines) and lines[i] != "ENDDUMP":
                if not lines[i].startswith("W "):
                    die("dump has a non-word line: %s" % lines[i])
                parts = lines[i].split()
                words[int(parts[1])] = parts[2]
                i += 1
            mem = bytearray(POOL_BYTES)
            total = 0
            for idx, hx in words.items():
                if len(hx) != 16:
                    die("word %d is not 16 hex digits" % idx)
                v = int(hx, 16)
                raw = v.to_bytes(8, "little")
                off = idx * 8
                mem[off:off + 8] = raw
                total += sum(raw)
            if prev_sum is None or total != prev_sum:
                die("SUM %s does not match the dumped bytes %d" % (prev_sum, total))
            found = collect(mem)
            if set(found) != set(leaves):
                die("walk found %s, requests require %s" % (sorted(found), sorted(leaves)))
            for va, (pa, pg, ap, pcf) in leaves.items():
                got_pg, got = found[va]
                if got_pg != pg or got["pa"] != pa or got["ap"] != ap or got["pcf"] != pcf or got["v"] != 1:
                    die("VA %d walks to %s, request was pa %d pg %d ap %d pcf %d" % (va, got, pa, pg, ap, pcf))
                if pcf == 4:
                    saw["ro"] += 1
        elif kind == "WALK":
            rc, got = walk_one(mem, f["va"], f["pg"])
            if f["rc"] != rc:
                die("WALK rc %d, independent walk wants %d (%s)" % (f["rc"], rc, line))
            if rc == UVMAPPED:
                if got["pa"] != f["pa"] or got["ap"] != f["ap"] or got["pcf"] != f["pcf"] or got["v"] != f["v"]:
                    die("WALK fields differ from the independent decode (%s)" % line)
            elif f["pa"] != 0 or f["v"] != 0:
                die("unmapped WALK carries a physical address (%s)" % line)
        elif kind == "DONE":
            if f.get("rc") != 0:
                die("DONE rc")
        elif kind in ("PKT", "DEC", "SERVE", "ENDDUMP", "W"):
            die("unexpected %s outside its block" % kind)
        else:
            die("unknown line %s" % line)
        i += 1
    for name in ("overlap", "misalign", "range", "replay", "fatal", "ignore", "cancel", "ro"):
        if saw[name] < 1:
            die("negative control missing: %s" % name)
    return len(lines)


def main():
    if len(sys.argv) != 2:
        sys.stderr.write("usage: uvm_check.py TRACE\n")
        return 2
    try:
        n = check(open(sys.argv[1], "r", encoding="utf-8").read())
    except Fail as e:
        sys.stderr.write("uvm_check: FAIL %s\n" % e)
        return 1
    sys.stdout.write("uvm_check: PASS (%d lines, independent walk)\n" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
