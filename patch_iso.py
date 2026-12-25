#!/usr/bin/env python3
"""Tactics Ogre: Let Us Cling Together (USA / ULUS-10565) Chinese Localization Patcher.

Builds a fully localized Chinese USA ISO by migrating font, text, graphics, EFX0 animations,
and subtitled videos from a user-supplied WGF Chinese ISO (ULJM-05753) onto a user-supplied
clean USA ISO (ULUS-10565), while preserving 100% of USA gameplay/balance tables.

Zero third-party dependencies (Python 3.10+ standard library only).
"""

from __future__ import annotations

import argparse
import hashlib
import math
import shutil
import struct
import sys
import tempfile
from pathlib import Path

SECTOR_SIZE = 2048
ELF_LOAD0_OFFSET = 0xC0

# Button icon O/X swap map (WGF JP O=Confirm/X=Cancel -> USA X=Confirm/O=Cancel)
OX_MAP = {0x02: 0x03, 0x03: 0x02, 0x0F: 0x03, 0x11: 0x02}

# USA EBOOT word-wrap helper @ RVA 0x220724 (file offset 0x2207E4)
WORDWRAP_RVA = 0x220724
WORDWRAP_ORIG = [
    0x30A4FFFF,  # andi  $a0, $a1, 0xFFFF
    0x10800005,  # beq   $a0, $0, +5
    0x3405000D,  # ori   $a1, $0, 0x000D
    0x14850005,  # bne   $a0, $a1, +5
    0x00000000,  # nop
    0x03E00008,  # jr    $ra
    0x3402002D,  # ori   $v0, $0, 0x002D
    0x03E00008,  # jr    $ra
    0x34020020,  # ori   $v0, $0, 0x0020
    0x03E00008,  # jr    $ra
    0x00001025,  # or    $v0, $0, $0
]
WORDWRAP_PATCHED = [
    0x30A4FFFF,  # andi  $a0, $a1, 0xFFFF
    0x10800007,  # beq   $a0, $0, +7      (space -> 0x20)
    0x34020020,  # ori   $v0, $0, 0x0020
    0x2C810060,  # sltiu $at, $a0, 0x0060 (idx < 0x60?)
    0x10200004,  # beq   $at, $0, +4      (CJK idx >= 0x60 -> 0x2D)
    0x3402002D,  # ori   $v0, $0, 0x002D
    0x2481FFF3,  # addiu $at, $a0, -0x0D  (idx == '-'?)
    0x54200001,  # bnel  $at, $0, +1      (if not '-', $v0 = 0)
    0x00001025,  # or    $v0, $0, $0
    0x03E00008,  # jr    $ra
    0x00000000,  # nop
]

# USA EBOOT font texture pool clamp 1 MB (0x00100000) -> 1.5 MB (0x00180000)
FONT_POOL_PATCHES = [
    (0x204910, 0x3C050010, 0x3C050018),
    (0x20491C, 0x3C040010, 0x3C040018),
    (0x205398, 0x3C050010, 0x3C050018),
    (0x2053A4, 0x3C040010, 0x3C040018),
]


# ======================================================================
# ISO9660 Reader & Compact Overlay Writer
# ======================================================================

def get_both_u32(data: bytes | bytearray, off: int) -> int:
    le = struct.unpack_from("<I", data, off)[0]
    be = struct.unpack_from(">I", data, off + 4)[0]
    if le != be:
        raise ValueError(f"Invalid ISO9660 both-endian u32 at offset {off}")
    return le


def set_both_u32(buf: bytearray, off: int, value: int) -> None:
    struct.pack_into("<I", buf, off, value)
    struct.pack_into(">I", buf, off + 4, value)


def _record_name(raw: bytes) -> str:
    if raw == b"\x00":
        return "."
    if raw == b"\x01":
        return ".."
    return raw.decode("ascii", "replace").split(";", 1)[0].upper()


def _parse_record(fp, abs_off: int) -> dict | None:
    fp.seek(abs_off)
    first = fp.read(1)
    if not first or first == b"\x00":
        return None
    length = first[0]
    if length < 34:
        raise ValueError(f"Invalid ISO9660 directory record at 0x{abs_off:X}")
    fp.seek(abs_off)
    raw = fp.read(length)
    name_len = raw[32]
    return {
        "offset": abs_off,
        "length": length,
        "extent": get_both_u32(raw, 2),
        "size": get_both_u32(raw, 10),
        "flags": raw[25],
        "name": _record_name(raw[33 : 33 + name_len]),
    }


def _iter_children(fp, directory: dict):
    start = directory["extent"] * SECTOR_SIZE
    size = directory["size"]
    pos = 0
    while pos < size:
        fp.seek(start + pos)
        first = fp.read(1)
        if not first:
            raise ValueError("Truncated ISO9660 directory")
        length = first[0]
        if length == 0:
            pos = ((pos // SECTOR_SIZE) + 1) * SECTOR_SIZE
            continue
        yield _parse_record(fp, start + pos)
        pos += length


def find_iso_record(fp, iso_path: str) -> dict:
    parts = [p.upper() for p in iso_path.strip("/").split("/") if p]
    fp.seek(16 * SECTOR_SIZE)
    pvd = fp.read(SECTOR_SIZE)
    if len(pvd) != SECTOR_SIZE or pvd[0] != 1 or pvd[1:6] != b"CD001":
        raise ValueError("Invalid ISO9660 image (missing PVD)")
    cur = _parse_record(fp, 16 * SECTOR_SIZE + 156)
    for idx, part in enumerate(parts):
        found = next((c for c in _iter_children(fp, cur) if c["name"] == part), None)
        if found is None:
            raise FileNotFoundError(f"Path not found in ISO: {iso_path}")
        if idx < len(parts) - 1 and not (found["flags"] & 2):
            raise ValueError(f"Not a directory in ISO: {part}")
        cur = found
    return cur


def read_iso_file(fp, iso_path: str) -> bytes:
    rec = find_iso_record(fp, iso_path)
    fp.seek(rec["extent"] * SECTOR_SIZE)
    data = fp.read(rec["size"])
    if len(data) != rec["size"]:
        raise ValueError(f"Short read for {iso_path}")
    return data


def extract_iso_file(fp, iso_path: str, dest: Path) -> int:
    rec = find_iso_record(fp, iso_path)
    fp.seek(rec["extent"] * SECTOR_SIZE)
    rem = rec["size"]
    with dest.open("wb") as out:
        while rem > 0:
            chunk = fp.read(min(rem, 4 * 1024 * 1024))
            if not chunk:
                raise ValueError(f"Short read while extracting {iso_path}")
            out.write(chunk)
            rem -= len(chunk)
    return rec["size"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pack_iso_overlay(source_iso: Path, output_iso: Path, overlays: list[tuple[str, Path]]) -> None:
    resolved = []
    with source_iso.open("rb") as src:
        for iso_path, local_path in overlays:
            rec = find_iso_record(src, iso_path)
            resolved.append((iso_path, local_path, rec))

    shutil.copyfile(source_iso, output_iso)
    expected_hashes: dict[str, str] = {}

    with output_iso.open("r+b") as out:
        end = out.seek(0, 2)
        append_pos = math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE

        for iso_path, local_path, rec in resolved:
            new_sz = local_path.stat().st_size
            old_alloc = math.ceil(rec["size"] / SECTOR_SIZE) * SECTOR_SIZE
            h = sha256_file(local_path)
            expected_hashes[iso_path] = h

            if new_sz <= old_alloc:
                extent = rec["extent"]
                out.seek(extent * SECTOR_SIZE)
                with local_path.open("rb") as pf:
                    shutil.copyfileobj(pf, out, length=8 * 1024 * 1024)
                rem = old_alloc - new_sz
                if rem > 0:
                    out.write(b"\x00" * rem)
                mode = "IN-PLACE"
            else:
                if append_pos > end:
                    out.seek(end)
                    out.write(b"\x00" * (append_pos - end))
                extent = append_pos // SECTOR_SIZE
                out.seek(append_pos)
                with local_path.open("rb") as pf:
                    shutil.copyfileobj(pf, out, length=8 * 1024 * 1024)
                end = append_pos + new_sz
                append_pos = math.ceil(end / SECTOR_SIZE) * SECTOR_SIZE
                mode = "APPEND  "

            out.seek(rec["offset"])
            raw = bytearray(out.read(rec["length"]))
            set_both_u32(raw, 2, extent)
            set_both_u32(raw, 10, new_sz)
            out.seek(rec["offset"])
            out.write(raw)
            print(f"  {iso_path:30s} {mode} LBA={extent:7d} size={new_sz:11,d} SHA256={h[:12]}...")

        final_sectors = math.ceil(append_pos / SECTOR_SIZE)
        out.truncate(final_sectors * SECTOR_SIZE)
        sec = 16
        while True:
            out.seek(sec * SECTOR_SIZE)
            desc = bytearray(out.read(SECTOR_SIZE))
            if len(desc) != SECTOR_SIZE or desc[1:6] != b"CD001":
                raise ValueError("Invalid ISO volume descriptor sequence")
            if desc[0] in (1, 2):
                set_both_u32(desc, 80, final_sectors)
                out.seek(sec * SECTOR_SIZE)
                out.write(desc)
            if desc[0] == 255:
                break
            sec += 1

    print("[Verify] Reading back all 22 overlaid files from output ISO...")
    with output_iso.open("rb") as img:
        for iso_path, _, _ in resolved:
            rec = find_iso_record(img, iso_path)
            img.seek(rec["extent"] * SECTOR_SIZE)
            h = hashlib.sha256()
            rem = rec["size"]
            while rem > 0:
                chunk = img.read(min(rem, 1 << 20))
                if not chunk:
                    raise ValueError(f"Short readback for {iso_path}")
                h.update(chunk)
                rem -= len(chunk)
            if h.hexdigest() != expected_hashes[iso_path]:
                raise ValueError(f"SHA-256 readback mismatch for {iso_path}")


# ======================================================================
# Game Container Helpers (FILETABLE, 600:5, pakd, xlce, 0000.BIN)
# ======================================================================

def parse_filetable(data: bytes) -> dict[int, dict]:
    magic, name_cnt, dir_cnt, unk06, ft_off, total_sz = struct.unpack_from("<HHHHII", data, 0)
    if magic != 0x1EF1 or unk06 != 4:
        raise ValueError("Invalid FILETABLE.BIN header")
    pos = 0x44 + name_cnt * 8
    dirs = []
    for _ in range(dir_cnt):
        did, is_enc, blk_sz, base_off, _, is_inst, batch_cnt, _, _, batch_off, _ = struct.unpack_from(
            "<HBBIBBHHHII", data, pos
        )
        pos += 24
        dirs.append(
            {
                "id": did,
                "is_enc": is_enc,
                "blk_sz": blk_sz,
                "base_off": base_off,
                "is_inst": is_inst,
                "batch_cnt": batch_cnt,
                "batch_off": batch_off,
            }
        )
    total_batches = sum(d["batch_cnt"] for d in dirs)
    batches = []
    for _ in range(total_batches):
        bfid, fcnt, raw = struct.unpack_from("<HHI", data, pos)
        pos += 8
        batches.append((bfid, fcnt, raw & 0x1FFFFFFF, (raw >> 29) & 7))
    if pos != ft_off:
        raise ValueError(f"FILETABLE offset mismatch: 0x{pos:X} != 0x{ft_off:X}")
    ft_data = data[ft_off:total_sz]
    out = {}
    for dr in dirs:
        bbase = dr["batch_off"] // 8
        blk_bytes = 0x800 << dr["blk_sz"] if dr["blk_sz"] else 0x800
        files = {}
        entry_locs = {}
        for i in range(dr["batch_cnt"]):
            bfid, fcnt, foff, flags = batches[bbase + i]
            p = foff
            for j in range(fcnt):
                fid = bfid + j
                abs_p = ft_off + p
                if flags == 2:
                    doff, dsz = struct.unpack_from("<HH", ft_data, p)
                    p += 4
                elif flags == 3:
                    doff, dsz = struct.unpack_from("<HI", ft_data, p)
                    p += 6
                elif flags == 4:
                    doff, dsz = struct.unpack_from("<IH", ft_data, p)
                    p += 6
                elif flags == 5:
                    doff, dsz = struct.unpack_from("<II", ft_data, p)
                    p += 8
                else:
                    raise ValueError(f"Unsupported FILETABLE batch flags: {flags}")
                files[fid] = (doff * blk_bytes, dsz)
                entry_locs[fid] = (abs_p, flags, blk_bytes)
        dr["files"] = files
        dr["entry_locs"] = entry_locs
        out[dr["id"]] = dr
    return out


def patch_filetable_entry(buf: bytearray, entry_loc: tuple[int, int, int], new_byte_off: int, new_size: int) -> None:
    abs_p, flags, blk_bytes = entry_loc
    if new_byte_off % blk_bytes != 0:
        raise ValueError(f"Offset 0x{new_byte_off:X} not aligned to 0x{blk_bytes:X}")
    blk_off = new_byte_off // blk_bytes
    if flags == 2:
        struct.pack_into("<HH", buf, abs_p, blk_off, new_size)
    elif flags == 3:
        struct.pack_into("<HI", buf, abs_p, blk_off, new_size)
    elif flags == 4:
        struct.pack_into("<IH", buf, abs_p, blk_off, new_size)
    elif flags == 5:
        struct.pack_into("<II", buf, abs_p, blk_off, new_size)
    else:
        raise ValueError(f"Unsupported FILETABLE flags: {flags}")


def parse_600_5(data: bytes) -> list[tuple[int, bytes]]:
    cnt = struct.unpack_from("<I", data, 0)[0]
    ids = list(struct.unpack_from(f"<{cnt}I", data, 4))
    sizes = list(struct.unpack_from(f"<{cnt}I", data, 4 + cnt * 4))
    hdr_end = 4 + cnt * 8
    pos = hdr_end
    blocks = []
    for tid, sz in zip(ids, sizes):
        chunk = data[pos : pos + sz]
        if len(chunk) != sz:
            raise ValueError(f"Truncated 600:5 block id={tid}")
        blocks.append((tid, chunk))
        rel_end = (pos - hdr_end) + sz
        pos = hdr_end + ((rel_end + 15) & ~15)
    return blocks


def pack_600_5(blocks: list[tuple[int, bytes]]) -> bytes:
    cnt = len(blocks)
    out = bytearray()
    out += struct.pack("<I", cnt)
    for tid, _ in blocks:
        out += struct.pack("<I", tid)
    for _, chunk in blocks:
        out += struct.pack("<I", len(chunk))
    hdr_end = len(out)
    for i, (_, chunk) in enumerate(blocks):
        out += chunk
        if i < cnt - 1:
            rel = len(out) - hdr_end
            out += b"\x00" * ((-rel) & 15)
    return bytes(out)


def build_char_to_bytes_from_id0(id0_chunk: bytes) -> dict[str, bytes]:
    cnt = len(id0_chunk) // 2
    cps = struct.unpack_from(f"<{cnt}H", id0_chunk, 0)
    c2b: dict[str, bytes] = {}
    for idx, cp in enumerate(cps):
        ch = chr(cp)
        if idx < 223:
            raw = bytes([idx + 0x20])
        else:
            adj = idx + 0x20
            hi, lo = divmod(adj, 255)
            raw = bytes([hi, lo])
        if ch not in c2b:
            c2b[ch] = raw
    return c2b


def encode_wgf_str(text: str, c2b: dict[str, bytes]) -> bytes:
    out = bytearray()
    for ch in text:
        out.extend(c2b[ch])
    out.append(0)
    return bytes(out)


def parse_pakd_exact(data: bytes) -> tuple[list[bytes], bytes, int]:
    if data[:4] != b"pakd":
        raise ValueError("Not a pakd container")
    cnt = struct.unpack_from("<I", data, 4)[0]
    offs = list(struct.unpack_from(f"<{cnt + 1}I", data, 8))
    meta_start = 8 + (cnt + 1) * 4
    data_start = offs[0]
    meta = data[meta_start:data_start]
    entries = [data[offs[i] : offs[i + 1]] for i in range(cnt)]
    return entries, meta, data_start


def repack_pakd_exact(entries: list[bytes], meta: bytes, data_start: int) -> bytes:
    cnt = len(entries)
    expected_meta = data_start - (8 + (cnt + 1) * 4)
    assert len(meta) == expected_meta
    offs = []
    body = bytearray()
    cur = data_start
    for e in entries:
        offs.append(cur)
        body.extend(e)
        pad = (-len(e)) & 15
        if pad:
            body.extend(b"\x00" * pad)
        cur += len(e) + pad
    offs.append(cur)

    out = bytearray()
    out.extend(b"pakd")
    out.extend(struct.pack("<I", cnt))
    for o in offs:
        out.extend(struct.pack("<I", o))
    out.extend(meta)
    assert len(out) == data_start
    out.extend(body)
    return bytes(out)


def read_cstr_bytes(buf: bytes, off: int) -> bytes:
    if off == 0 or off >= len(buf):
        return b""
    end = buf.find(b"\x00", off)
    if end < 0:
        raise ValueError(f"Unterminated string at 0x{off:X}")
    return buf[off : end + 1]


def swap_ox_in_xlce(tbl: bytes) -> tuple[bytes, int]:
    if b"\xff\x8a" not in tbl or tbl[:4] != b"xlce":
        return tbl, 0
    cnt, doff, rsz = struct.unpack_from("<iii", tbl, 4)
    pool_start = doff + cnt * rsz
    if pool_start >= len(tbl):
        return tbl, 0
    buf = bytearray(tbl)
    n = len(buf)
    i = pool_start
    swaps = 0
    while i < n:
        c = buf[i]
        if c == 0:
            i += 1
            continue
        if c == 0xFF and i + 1 < n:
            if buf[i + 1] == 0x8A and i + 2 < n:
                b_id = buf[i + 2]
                if b_id in OX_MAP:
                    buf[i + 2] = OX_MAP[b_id]
                    swaps += 1
                i += 3
                continue
            i += 2
            continue
        if 0x01 <= c <= 0x1F and i + 1 < n:
            i += 2
        else:
            i += 1
    return bytes(buf), swaps


def swap_ox_in_emes(emes: bytes) -> tuple[bytes, int]:
    if b"\xff\x8a" not in emes or emes[:4] != b"EMES":
        return emes, 0
    buf = bytearray(emes)
    n = len(buf)
    swaps = 0
    i = 16
    while i + 2 < n:
        if buf[i] == 0xFF and buf[i + 1] == 0x8A and buf[i + 2] in OX_MAP:
            buf[i + 2] = OX_MAP[buf[i + 2]]
            swaps += 1
            i += 3
        else:
            i += 1
    return bytes(buf), swaps


def patch_xlce_strings(tbl: bytes, overrides: dict[tuple[int, int], bytes]) -> bytes:
    cnt, doff, rsz = struct.unpack_from("<iii", tbl, 4)
    assert doff == 16 and rsz % 4 == 0
    cols = rsz // 4
    tbl_end = doff + cnt * rsz
    pool_start = (tbl_end + 15) & ~15
    pool = bytearray()
    cache: dict[bytes, int] = {}

    def add_str(raw_z: bytes) -> int:
        if not raw_z:
            return 0
        if raw_z in cache:
            return cache[raw_z]
        off = pool_start + len(pool)
        pool.extend(raw_z)
        cache[raw_z] = off
        return off

    records = bytearray()
    for r in range(cnt):
        vals = list(struct.unpack_from(f"<{cols}I", tbl, doff + r * rsz))
        for c in range(cols):
            if (r, c) in overrides:
                vals[c] = add_str(overrides[(r, c)])
            elif tbl_end <= vals[c] < len(tbl):
                vals[c] = add_str(read_cstr_bytes(tbl, vals[c]))
        records.extend(struct.pack(f"<{cols}I", *vals))

    out = bytearray()
    out.extend(b"xlce")
    out.extend(struct.pack("<iii", cnt, doff, rsz))
    out.extend(records)
    out.extend(b"\x00" * (pool_start - len(out)))
    out.extend(pool)
    out.extend(b"\x00" * ((-len(out)) & 15))
    return bytes(out)


def merge_tail_extended_8b_xlce(wgf_tbl: bytes, usa_tbl: bytes) -> bytes:
    wcnt, wdoff, wrsz = struct.unpack_from("<iii", wgf_tbl, 4)
    ucnt, udoff, ursz = struct.unpack_from("<iii", usa_tbl, 4)
    assert wdoff == 16 and udoff == 16 and wrsz == 8 and ursz == 8 and wcnt < ucnt

    pool_start = (udoff + ucnt * ursz + 15) & ~15
    pool = bytearray()
    cache: dict[bytes, int] = {}

    def add_str(raw_z: bytes) -> int:
        if not raw_z:
            raw_z = b"\x00"
        if raw_z in cache:
            return cache[raw_z]
        off = pool_start + len(pool)
        pool.extend(raw_z)
        cache[raw_z] = off
        return off

    records = bytearray()
    for r in range(ucnt):
        if r < wcnt:
            o0, o1 = struct.unpack_from("<II", wgf_tbl, wdoff + r * 8)
            s0, s1 = read_cstr_bytes(wgf_tbl, o0), read_cstr_bytes(wgf_tbl, o1)
        else:
            o0, o1 = struct.unpack_from("<II", usa_tbl, udoff + r * 8)
            s0, s1 = read_cstr_bytes(usa_tbl, o0), read_cstr_bytes(usa_tbl, o1)
        records.extend(struct.pack("<II", add_str(s0), add_str(s1)))

    out = bytearray()
    out.extend(b"xlce")
    out.extend(struct.pack("<iii", ucnt, udoff, ursz))
    out.extend(records)
    out.extend(b"\x00" * (pool_start - len(out)))
    out.extend(pool)
    out.extend(b"\x00" * ((-len(out)) & 15))
    return bytes(out)


def relocate_03e8_table27(wgf_tbl: bytes, usa_tbl: bytes) -> bytes:
    """Relocate WGF 03E8 #27 (2,856 rows, 12B/row) into USA #27 (2,857 rows; USA inserts empty row 2785)."""
    wcnt, wdoff, wrsz = struct.unpack_from("<iii", wgf_tbl, 4)
    ucnt, udoff, ursz = struct.unpack_from("<iii", usa_tbl, 4)
    assert (wcnt, wdoff, wrsz) == (2856, 16, 12)
    assert (ucnt, udoff, ursz) == (2857, 16, 12)

    pool_start = (udoff + ucnt * ursz + 15) & ~15
    pool = bytearray()
    cache: dict[bytes, int] = {}

    def add_str(raw_z: bytes) -> int:
        if not raw_z:
            raw_z = b"\x00"
        if raw_z in cache:
            return cache[raw_z]
        off = pool_start + len(pool)
        pool.extend(raw_z)
        cache[raw_z] = off
        return off

    empty_off = add_str(b"\x00")
    records = bytearray()
    for ur in range(ucnt):
        if ur < 2785:
            wr = ur
            _, o1, o2 = struct.unpack_from("<3I", wgf_tbl, wdoff + wr * 12)
            s1, s2 = read_cstr_bytes(wgf_tbl, o1), read_cstr_bytes(wgf_tbl, o2)
            records.extend(struct.pack("<3I", 0, add_str(s1) if s1 else empty_off, add_str(s2) if s2 else empty_off))
        elif ur == 2785:
            records.extend(struct.pack("<3I", 0, empty_off, empty_off))
        else:
            wr = ur - 1
            _, o1, o2 = struct.unpack_from("<3I", wgf_tbl, wdoff + wr * 12)
            s1, s2 = read_cstr_bytes(wgf_tbl, o1), read_cstr_bytes(wgf_tbl, o2)
            records.extend(struct.pack("<3I", 0, add_str(s1) if s1 else empty_off, add_str(s2) if s2 else empty_off))

    out = bytearray()
    out.extend(b"xlce")
    out.extend(struct.pack("<iii", ucnt, udoff, ursz))
    out.extend(records)
    out.extend(b"\x00" * (pool_start - len(out)))
    out.extend(pool)
    out.extend(b"\x00" * ((-len(out)) & 15))
    return bytes(out)


def convert_900_20_sub1_8b_to_12b(wgf_tbl: bytes, usa_tbl: bytes) -> bytes:
    wcnt, wdoff, wrsz = struct.unpack_from("<iii", wgf_tbl, 4)
    ucnt, udoff, ursz = struct.unpack_from("<iii", usa_tbl, 4)
    assert wcnt == ucnt and wdoff == 16 and udoff == 16 and wrsz == 8 and ursz == 12

    pool_start = (udoff + ucnt * ursz + 15) & ~15
    pool = bytearray()
    cache: dict[bytes, int] = {}

    def add_str(raw_z: bytes) -> int:
        if not raw_z:
            return 0
        if raw_z in cache:
            return cache[raw_z]
        off = pool_start + len(pool)
        pool.extend(raw_z)
        cache[raw_z] = off
        return off

    records = bytearray()
    for r in range(ucnt):
        wid, wptr = struct.unpack_from("<II", wgf_tbl, wdoff + r * 8)
        uid, _, _ = struct.unpack_from("<III", usa_tbl, udoff + r * 12)
        assert wid == uid, f"Speaker ID mismatch at row {r}: WGF={wid} vs USA={uid}"
        soff = add_str(read_cstr_bytes(wgf_tbl, wptr))
        records.extend(struct.pack("<III", uid, soff, soff))

    out = bytearray()
    out.extend(b"xlce")
    out.extend(struct.pack("<iii", ucnt, udoff, ursz))
    out.extend(records)
    out.extend(b"\x00" * (pool_start - len(out)))
    out.extend(pool)
    out.extend(b"\x00" * ((-len(out)) & 15))
    return bytes(out)


def patch_0000_bin(src_0000: bytes, replacements: dict[tuple[int, int], bytes]) -> bytes:
    cnt = struct.unpack_from("<I", src_0000, 0)[0]
    entries = []
    pos = 4
    for _ in range(cnt):
        did, fid, sz = struct.unpack_from("<HHI", src_0000, pos)
        pos += 8
        entries.append((did, fid, sz))
    payloads = []
    for did, fid, sz in entries:
        chunk = src_0000[pos : pos + sz]
        pos += sz
        if (did, fid) in replacements:
            chunk = replacements[(did, fid)]
        payloads.append((did, fid, chunk))
    assert pos == len(src_0000)

    out = bytearray()
    out.extend(struct.pack("<I", cnt))
    for did, fid, chunk in payloads:
        out.extend(struct.pack("<HHI", did, fid, len(chunk)))
    for _, _, chunk in payloads:
        out.extend(chunk)
    return bytes(out)


def write_in_sector_slot(
    bin_buf: bytearray,
    uoff: int,
    usz: int,
    new_data: bytes,
    blk_bytes: int,
    next_off: int | None,
) -> tuple[int, bool]:
    if len(new_data) <= usz:
        bin_buf[uoff : uoff + usz] = new_data + b"\x00" * (usz - len(new_data))
        return usz, False
    alloc_end = ((uoff + usz + blk_bytes - 1) // blk_bytes) * blk_bytes
    if next_off is not None and alloc_end > next_off:
        alloc_end = next_off
    max_sz = alloc_end - uoff
    if len(new_data) > max_sz:
        raise RuntimeError(f"Slot overflow at 0x{uoff:X}: new={len(new_data)} > max={max_sz}")
    bin_buf[uoff : uoff + len(new_data)] = new_data
    rem = alloc_end - (uoff + len(new_data))
    if rem > 0:
        bin_buf[uoff + len(new_data) : alloc_end] = b"\x00" * rem
    return len(new_data), True


# ======================================================================
# EBOOT Patching
# ======================================================================

def locate_decrypted_eboot(usa_fp, usa_iso: Path, explicit_eboot: Path | None) -> bytes:
    if explicit_eboot is not None:
        raw = explicit_eboot.read_bytes()
        if raw[:4] != b"\x7fELF":
            raise ValueError(f"--eboot file is not a decrypted ELF (magic={raw[:4]!r}): {explicit_eboot}")
        return raw

    iso_eboot = read_iso_file(usa_fp, "/PSP_GAME/SYSDIR/EBOOT.BIN")
    if iso_eboot[:4] == b"\x7fELF":
        print("[EBOOT] USA ISO already contains a decrypted ELF EBOOT.BIN.")
        return iso_eboot

    # Auto-search common PPSSPP dump locations / filenames
    candidates = [
        Path.cwd() / "ULUS10565.BIN",
        Path.cwd() / "EBOOT_DEC.BIN",
        usa_iso.parent / "ULUS10565.BIN",
        usa_iso.parent / "EBOOT_DEC.BIN",
    ]
    for cand in candidates:
        if cand.is_file():
            raw = cand.read_bytes()
            if raw[:4] == b"\x7fELF":
                print(f"[EBOOT] Auto-detected decrypted USA EBOOT: {cand}")
                return raw

    raise RuntimeError(
        "美版源 ISO 中的 EBOOT.BIN 为加密格式 (~PSP)，需要解密版 EBOOT.BIN 才能打中文折行与字库扩容补丁。\n"
        "请用 PPSSPP 一键导出：\n"
        "  1. 在 PPSSPP 中打开：游戏设置 -> 工具 -> 开发者工具 -> 勾选「转储解密后的 EBOOT.BIN」\n"
        "  2. 启动一次原版美版 ISO，关闭游戏\n"
        "  3. 从 PPSSPP\\memstick\\PSP\\SYSTEM\\DUMP\\ 找到 ULUS10565.BIN，放到本工具同目录（或通过 --eboot 指定）后重新运行。\n"
    )


def patch_usa_eboot(raw_elf: bytes) -> bytes:
    data = bytearray(raw_elf)
    if data[:4] != b"\x7fELF":
        raise ValueError("Source EBOOT must be a decrypted ELF")

    ww_off = ELF_LOAD0_OFFSET + WORDWRAP_RVA
    actual_ww = list(struct.unpack_from(f"<{len(WORDWRAP_ORIG)}I", data, ww_off))
    if actual_ww != WORDWRAP_ORIG:
        raise ValueError("Unexpected instructions at word-wrap RVA 0x220724 (is this clean ULUS-10565 v1.00?)")
    struct.pack_into(f"<{len(WORDWRAP_PATCHED)}I", data, ww_off, *WORDWRAP_PATCHED)

    for rva, exp, rep in FONT_POOL_PATCHES:
        off = ELF_LOAD0_OFFSET + rva
        cur = struct.unpack_from("<I", data, off)[0]
        if cur != exp:
            raise ValueError(f"Unexpected instruction at font-pool RVA 0x{rva:X}: 0x{cur:08X} != 0x{exp:08X}")
        struct.pack_into("<I", data, off, rep)

    # 1) Disable separate allocation for slot 5 (id=140) at RVA 0x205AAC (file 0x205B6C):
    #    ori a0, zero, 140 -> addiu a0, zero, -1 (saves 393 KB VRAM + 356 KB in 0000.BIN)
    if struct.unpack_from("<I", data, 0x205B6C)[0] != 0x3404008C:
        raise ValueError("Unexpected instruction at EBOOT slot5 RVA 0x205AAC")
    struct.pack_into("<I", data, 0x205B6C, 0x2404FFFF)

    # 2) Keep get_evict_mask (RVA 0x204F90) intact so World Map blur & scene transitions safely
    #    back up font VRAM pages to RAM instead of overwriting Page 2 / slot 0 with noise.
    #    Clamp all 4 slot loops from 6 -> 5 (get_evict_mask, calc_evict_bytes, evict_fonts, restore_fonts)
    #    because bit 0x20 (1<<5) is overloaded by 816(fmgr) and slot 5 shares slot 1's pages_arr/ge_list;
    #    without clamping all 4 loops, evicting 816(fmgr) double-evicts & double-frees slot 1!
    for rva, exp, rep in (
        (0x205028, 0x2A840006, 0x2A840005),  # get_evict_mask:   slti a0, s4, 6 -> 5
        (0x205124, 0x29660006, 0x29660005),  # calc_evict_bytes: slti a2, t3, 6 -> 5
        (0x205324, 0x2A640006, 0x2A640005),  # evict_fonts:      slti a0, s3, 6 -> 5
        (0x205514, 0x2A640006, 0x2A640005),  # restore_fonts:    slti a0, s3, 6 -> 5
    ):
        if struct.unpack_from("<I", data, ELF_LOAD0_OFFSET + rva)[0] != exp:
            raise ValueError(f"Unexpected slot-loop bound at RVA 0x{rva:X}")
        struct.pack_into("<I", data, ELF_LOAD0_OFFSET + rva, rep)

    # 3) Hook epilogue of bind_font_slot (RVA 0x20393C) -> reloc-free cave inside build_font_ge_list (RVA 0x204C8C)
    #    Copies slot 1 (id=60) 64-byte descriptor to slot 5 (id=140) right after slot 1 binds.
    #    build_font_ge_list returns s0 (= g_fmgr + slot*64) in v0, avoiding `bgezal zero, +1`
    #    (which PPSSPP 1.x legacy x86_64 JIT optimizes away without writing ra).
    if struct.unpack_from("<2I", data, ELF_LOAD0_OFFSET + 0x20393C) != (0x8FB00000, 0x8FB10004):
        raise ValueError("Unexpected instructions at EBOOT bind_font_slot epilogue RVA 0x20393C")
    struct.pack_into("<2I", data, ELF_LOAD0_OFFSET + 0x20393C, 0x100004D3, 0x00000000)  # b 0x204C8C; nop

    # 4) Standard PSP GE TEXADDR0 font page switching (works out-of-the-box on all PPSSPP versions & real PSP):
    #    - Disables mipmapping in the static font GE init list (TMODE maxMipmapLevel 7->0, TFILTER LINEAR).
    #    - Compacts build_font_ge_list tail (0x204C38..0x204C8C) to emit level 0 only, keep slot 5's ge_list
    #      pointer in sync when slot 1 is rebuilt during evict/restore, and return s0 in v0.
    #    - Places slot5_cave (0x204C8C..0x204CB8) and emit_font_page (0x204CB8..0x204D18, with write_tex0 at 0x204CE0)
    #      entirely inside build_font_ge_list's freed tail (0 PRX reloc collisions, no other functions touched).
    #    - Replaces all 14 dynamic GE_CMD_TEXLEVEL (0xC8) sites with PC-relative `bal 0x204CB8`.
    if struct.unpack_from("<I", data, ELF_LOAD0_OFFSET + 0x2B3A14)[0] != 0xC2070001:
        raise ValueError("Unexpected TMODE instruction at RVA 0x2B3A14")
    if struct.unpack_from("<I", data, ELF_LOAD0_OFFSET + 0x2B3A24)[0] != 0xC6000105:
        raise ValueError("Unexpected TFILTER instruction at RVA 0x2B3A24")
    struct.pack_into("<I", data, ELF_LOAD0_OFFSET + 0x2B3A14, 0xC2000001)
    struct.pack_into("<I", data, ELF_LOAD0_OFFSET + 0x2B3A24, 0xC6000101)

    if struct.unpack_from("<2I", data, ELF_LOAD0_OFFSET + 0x204C38) != (0x34070000, 0x9204013C):
        raise ValueError("Unexpected instructions in build_font_ge_list tail at RVA 0x204C38")
    build_ge_and_caves = [
        # --- Compact build_font_ge_list tail (0x204C38..0x204C8C, 21 words) ---
        0x8E060138,  # 0x204C38: lw    a2, 312(s0)        # pages_arr
        0x10C0000A,  # 0x204C3C: beq   a2, zero, 0x204C68 # NULL guard for empty slots
        0x00402825,  # 0x204C40: or    a1, v0, zero       # delay slot: a1 = list_ptr
        0x8E080238,  # 0x204C44: lw    t0, 568(s0)        # slot(i+4).pages_arr
        0x50C80001,  # 0x204C48: beql  a2, t0, 0x204C50   # if slot 1 -> slot 5 shares pages_arr
        0xAE02021C,  # 0x204C4C: sw    v0, 540(s0)        #   sync slot 5's ge_list ptr (delay slot)
        0x04110023,  # 0x204C50: bal   0x204CE0           # write_tex0(a1=list_ptr, a2=vram_addr)
        0x8CC60010,  # 0x204C54: lw    a2, 16(a2)         # delay slot: a2 = vram_addr (Page 0)
        0x3C04B800,  # 0x204C58: lui   a0, 0xB800
        0x34840909,  # 0x204C5C: ori   a0, a0, 0x0909     # TEXSIZE0 (512x512)
        0xACA40008,  # 0x204C60: sw    a0, 8(a1)
        0x24A5000C,  # 0x204C64: addiu a1, a1, 12         # advance a1 past 3 commands
        0x3C04CB00,  # 0x204C68: lui   a0, 0xCB00         # empty: TFLUSH
        0xACA40000,  # 0x204C6C: sw    a0, 0(a1)
        0x3C040B00,  # 0x204C70: lui   a0, 0x0B00         # RET
        0xACA40004,  # 0x204C74: sw    a0, 4(a1)
        0x02001025,  # 0x204C78: or    v0, s0, zero       # return slot ptr (g_fmgr + slot*64) in v0
        0x8FB00000,  # 0x204C7C: lw    s0, 0(sp)
        0x8FBF0004,  # 0x204C80: lw    ra, 4(sp)
        0x03E00008,  # 0x204C84: jr    ra
        0x27BD0010,  # 0x204C88: addiu sp, sp, 16
        # --- slot5_cave (0x204C8C..0x204CB8, 11 words) ---
        0x24080001,  # 0x204C8C: addiu t0, zero, 1
        0x16080006,  # 0x204C90: bne   s0, t0, 0x204CAC
        0x24090040,  # 0x204C94: addiu t1, zero, 64      # delay slot
        0x2529FFFC,  # 0x204C98: addiu t1, t1, -4        # loop:
        0x00495021,  # 0x204C9C: addu  t2, v0, t1        # v0 = g_fmgr + 0x40
        0x8D4B011C,  # 0x204CA0: lw    t3, 0x011C(t2)    # slot 1
        0x1520FFFC,  # 0x204CA4: bne   t1, zero, 0x204C98
        0xAD4B021C,  # 0x204CA8: sw    t3, 0x021C(t2)    # slot 5 (delay slot)
        0x8FB00000,  # 0x204CAC: lw    s0, 0(sp)         # done:
        0x1000FB24,  # 0x204CB0: b     0x203944
        0x8FB10004,  # 0x204CB4: lw    s1, 4(sp)         # delay slot
    ]
    struct.pack_into(f"<{len(build_ge_and_caves)}I", data, ELF_LOAD0_OFFSET + 0x204C38, *build_ge_and_caves)

    # Keep cur_slot (fmgr + 880) updated at the other two font-slot bind sites (0x20429C and 0x204324)
    if struct.unpack_from("<2I", data, ELF_LOAD0_OFFSET + 0x20429C) != (0x8CE800D4, 0x25080008):
        raise ValueError("Unexpected instructions at font bind site RVA 0x20429C")
    struct.pack_into("<2I", data, ELF_LOAD0_OFFSET + 0x20429C, 0xACE60370, 0x25280008)

    orig_4324 = list(struct.unpack_from("<18I", data, ELF_LOAD0_OFFSET + 0x204324))
    if (orig_4324[0], orig_4324[15], orig_4324[16], orig_4324[17]) != (
        0x00063180,
        0xACC50004,
        0x8C8500D4,
        0x24A50008,
    ):
        raise ValueError("Unexpected instructions at font bind site RVA 0x204324")
    struct.pack_into(
        "<18I", data, ELF_LOAD0_OFFSET + 0x204324, 0xAC860370, *orig_4324[:16], 0x24C50008
    )

    helper_rva = 0x204CB8
    emit_page_insns = [
        0x8C860370,  # lw    a2, 880(a0)      # cur_slot
        0x00063180,  # sll   a2, a2, 6        # cur_slot * 64
        0x00863021,  # addu  a2, a0, a2       # fmgr + cur_slot * 64
        0x8CC60138,  # lw    a2, 312(a2)      # pages_arr
        0x00052940,  # sll   a1, a1, 5        # page * 32
        0x00C53021,  # addu  a2, a2, a1       # &pages_arr[page]
        0x8CC60010,  # lw    a2, 16(a2)       # vram_addr
        0x8C8500D4,  # lw    a1, 212(a0)      # dl_ptr
        0x24A10008,  # addiu at, a1, 8        # dl_ptr + 8
        0xAC8100D4,  # sw    at, 212(a0)      # fmgr->dl_ptr = dl_ptr + 8
        0x00062602,  # srl   a0, a2, 24       # vram >> 24
        0x3084000F,  # andi  a0, a0, 0x0F     # (vram >> 24) & 0xF
        0x3484A800,  # ori   a0, a0, 0xA800   # 0x0000A80X
        0x00042400,  # sll   a0, a0, 16       # 0xA80X0000
        0x34840200,  # ori   a0, a0, 0x0200   # TEXBUFWIDTH0 (bufw=512)
        0xACA40000,  # sw    a0, 0(a1)
        0x00063200,  # sll   a2, a2, 8
        0x00063202,  # srl   a2, a2, 8        # vram & 0xFFFFFF
        0x3C01A000,  # lui   at, 0xA000
        0x00C13025,  # or    a2, a2, at       # TEXADDR0
        0xACA60004,  # sw    a2, 4(a1)
        0x3C01CB00,  # lui   at, 0xCB00       # TFLUSH
        0x03E00008,  # jr    ra
        0xACA10008,  # sw    at, 8(a1)        # delay slot
    ]
    struct.pack_into(f"<{len(emit_page_insns)}I", data, ELF_LOAD0_OFFSET + helper_rva, *emit_page_insns)

    reg_num = {"a0": 4, "a1": 5, "t1": 9, "s0": 16, "s1": 17, "s3": 19, "s5": 21}
    page_switch_sites = [
        (0x2067E4, 0x2067FC, "s3", "s0", None),
        (0x206BFC, 0x206C14, "s3", "s0", None),
        (0x2085FC, 0x208618, "s1", "s0", 0x8FA70090),
        (0x209C64, 0x209C80, "s1", "s0", 0x8FA70090),
        (0x20A488, 0x20A4A0, "s1", "s5", None),
        (0x20A9B0, 0x20A9C8, "s1", "s5", None),
        (0x20C4CC, 0x20C4E8, "s1", "s0", 0x8FA60068),
        (0x20DC24, 0x20DC3C, "s1", "s0", None),
        (0x20F810, 0x20F828, "s1", "s0", None),
        (0x210F00, 0x210F18, "s1", "s0", None),
        (0x212C1C, 0x212C34, "s1", "s0", None),
        (0x21448C, 0x2144A4, "s1", "t1", None),
        (0x219B08, 0x219B20, "s1", "s0", None),
        (0x21B298, 0x21B2B0, "s1", "s0", None),
    ]
    for bnel_pc, sw_pc, fmgr_reg, page_reg, extra in page_switch_sites:
        nwords = (sw_pc - bnel_pc) // 4 + 1
        orig = list(struct.unpack_from(f"<{nwords}I", data, ELF_LOAD0_OFFSET + bnel_pc))
        if (orig[0] >> 26) != 21 or orig[-1] != 0xAC850000:
            raise ValueError(f"Unexpected font page-switch instructions at RVA 0x{bnel_pc:X}")
        if extra is not None and extra not in orig:
            raise ValueError(f"Expected scheduled load 0x{extra:08X} missing at RVA 0x{bnel_pc:X}")
        bal_diff = (helper_rva - (bnel_pc + 8)) >> 2
        patched = [
            (reg_num[fmgr_reg] << 21) | (4 << 11) | 0x25,  # or a0, fmgr_reg, zero
            (1 << 26) | (0x11 << 16) | (bal_diff & 0xFFFF),  # bal emit_font_page
            (reg_num[page_reg] << 21) | (5 << 11) | 0x25,  # or a1, page_reg, zero (delay slot)
        ]
        if extra is not None:
            patched.append(extra)
        while len(patched) < nwords:
            patched.append(0x00000000)
        struct.pack_into(f"<{nwords}I", data, ELF_LOAD0_OFFSET + bnel_pc, *patched)

    return bytes(data)


# ======================================================================
# Main Patching Pipeline
# ======================================================================

def validate_source_isos(usa_fp, wgf_fp) -> None:
    usa_sfo = read_iso_file(usa_fp, "/PSP_GAME/PARAM.SFO")
    wgf_sfo = read_iso_file(wgf_fp, "/PSP_GAME/PARAM.SFO")
    if b"ULUS10565" not in usa_sfo:
        raise ValueError("USA ISO does not appear to be Tactics Ogre USA (ULUS-10565)")
    if b"ULJM05753" not in wgf_sfo:
        raise ValueError("WGF ISO does not appear to be Tactics Ogre JP/WGF (ULJM-05753)")
    print("[Check] Source ISOs validated: USA=ULUS10565, WGF=ULJM05753.")


def build_patched_iso(usa_iso: Path, wgf_iso: Path, out_iso: Path, eboot_path: Path | None) -> None:
    if out_iso.exists():
        raise FileExistsError(f"Output ISO already exists (refusing to overwrite): {out_iso}")

    with usa_iso.open("rb") as usa_fp, wgf_iso.open("rb") as wgf_fp, tempfile.TemporaryDirectory(
        prefix="to_usa_cn_"
    ) as tmp:
        tmp_dir = Path(tmp)
        validate_source_isos(usa_fp, wgf_fp)

        # 1. EBOOT.BIN
        print("[1/9] Patching USA EBOOT.BIN (CJK word-wrap + 1.5 MB font texture pool)...")
        dec_eboot = locate_decrypted_eboot(usa_fp, usa_iso, eboot_path)
        patched_eboot = patch_usa_eboot(dec_eboot)
        p_eboot = tmp_dir / "EBOOT.BIN"
        p_eboot.write_bytes(patched_eboot)

        # Parse FILETABLE.BIN from both ISOs
        wgf_ft = parse_filetable(read_iso_file(wgf_fp, "/PSP_GAME/USRDIR/FILETABLE.BIN"))
        ft_buf = bytearray(read_iso_file(usa_fp, "/PSP_GAME/USRDIR/FILETABLE.BIN"))
        usa_ft = parse_filetable(bytes(ft_buf))

        preload_updates: dict[tuple[int, int], bytes] = {}
        overlays: list[tuple[str, Path]] = [("/PSP_GAME/SYSDIR/EBOOT.BIN", p_eboot)]

        # 2. Fonts (0258.BIN & 600:5)
        print("[2/9] Building Chinese font bundle (0258.BIN & 600:5 + merged CLUT id=20)...")
        wgf_0000 = read_iso_file(wgf_fp, "/PSP_GAME/USRDIR/0000.BIN")
        w5_sz_0000 = struct.unpack_from("<I", wgf_0000, 8)[0]
        wgf_block_map = dict(parse_600_5(wgf_0000[0x54 : 0x54 + w5_sz_0000]))
        c2b = build_char_to_bytes_from_id0(wgf_block_map[0])

        usa_0258 = read_iso_file(usa_fp, "/PSP_GAME/USRDIR/0258.BIN")
        wgf_0258 = read_iso_file(wgf_fp, "/PSP_GAME/USRDIR/0258.BIN")
        u5_off, u5_sz = usa_ft[600]["files"][5]
        usa_block_map = dict(parse_600_5(usa_0258[u5_off : u5_off + u5_sz]))

        # Merge id=20 CLUT: keep USA 17-row header & rows 15-16, copy WGF rows 0-14 (fixes speech bubble clarity)
        merged_id20 = bytearray(usa_block_map[20])
        merged_id20[16 : 16 + 15 * 64] = wgf_block_map[20][16 : 16 + 15 * 64]
        usa_block_map[20] = bytes(merged_id20)

        usa_order = [0, 100, 20, 30, 40, 60, 90, 140, 50, 10, 120, 130]
        keep_usa_ids = {10, 20, 120, 140}
        new_f5_blocks = []
        for tid in usa_order:
            if tid in keep_usa_ids:
                new_f5_blocks.append((tid, usa_block_map[tid]))
            else:
                new_f5_blocks.append((tid, wgf_block_map[tid]))
        new_f5 = pack_600_5(new_f5_blocks)
        preload_updates[(600, 5)] = new_f5

        blk_bytes_600 = 0x800 << usa_ft[600]["blk_sz"]
        fid_payloads = {5: new_f5}
        for fid in range(6, 13):
            if fid == 8:
                fid_payloads[8] = wgf_block_map[50]
            elif fid == 9:
                fid_payloads[9] = wgf_block_map[60]
            else:
                off, sz = wgf_ft[600]["files"][fid]
                fid_payloads[fid] = wgf_0258[off : off + sz]
        fid_payloads[13] = wgf_block_map[60]

        new_0258 = bytearray()
        for fid in range(5, 14):
            if len(new_0258) % blk_bytes_600 != 0:
                new_0258 += b"\x00" * (blk_bytes_600 - (len(new_0258) % blk_bytes_600))
            off = len(new_0258)
            payload = fid_payloads[fid]
            new_0258 += payload
            patch_filetable_entry(ft_buf, usa_ft[600]["entry_locs"][fid], off, len(payload))
        p_0258 = tmp_dir / "0258.BIN"
        p_0258.write_bytes(new_0258)
        overlays.append(("/PSP_GAME/USRDIR/0258.BIN", p_0258))

        # 3. 03E8.BIN (Battle / Equipment / Skills / Classes text tables; 41 gameplay tables preserved 100% USA)
        print("[3/9] Migrating 03E8.BIN (6 text tables; 41 USA gameplay/stat tables preserved)...")
        w3e8 = read_iso_file(wgf_fp, "/PSP_GAME/USRDIR/03E8.BIN")
        u3e8 = read_iso_file(usa_fp, "/PSP_GAME/USRDIR/03E8.BIN")
        wsubs_3e8, _, _ = parse_pakd_exact(w3e8)
        usubs_3e8, umeta_3e8, udstart_3e8 = parse_pakd_exact(u3e8)
        for tid in (7, 20, 38, 39, 40):
            assert struct.unpack_from("<iii", wsubs_3e8[tid], 4) == struct.unpack_from("<iii", usubs_3e8[tid], 4)
            usubs_3e8[tid], _ = swap_ox_in_xlce(wsubs_3e8[tid])
        reloc_27 = relocate_03e8_table27(wsubs_3e8[27], usubs_3e8[27])
        # Fix WGF swapped Iron/Steel Ingot names, unify ring names, and rename Heal/Major Heal -> 治療/群体治療
        t27_overrides = {
            (547, 1): encode_wgf_str("敏捷指輪", c2b),
            (548, 1): encode_wgf_str("敏捷指輪+1", c2b),
            (551, 1): encode_wgf_str("智力指輪", c2b),
            (552, 1): encode_wgf_str("智力指輪+1", c2b),
            (801, 1): encode_wgf_str("治療", c2b),
            (802, 1): encode_wgf_str("治療Ⅱ", c2b),
            (803, 1): encode_wgf_str("治療Ⅲ", c2b),
            (804, 1): encode_wgf_str("治療Ⅳ", c2b),
            (805, 1): encode_wgf_str("群体治療", c2b),
            (806, 1): encode_wgf_str("群体治療Ⅱ", c2b),
            (807, 1): encode_wgf_str("群体治療Ⅲ", c2b),
            (2072, 1): encode_wgf_str("治療呪文書", c2b),
            (2073, 1): encode_wgf_str("治療呪文書Ⅱ", c2b),
            (2074, 1): encode_wgf_str("治療呪文書Ⅲ", c2b),
            (2075, 1): encode_wgf_str("治療呪文書Ⅳ", c2b),
            (2076, 1): encode_wgf_str("群体治療呪文書", c2b),
            (2077, 1): encode_wgf_str("群体治療呪文書Ⅱ", c2b),
            (2078, 1): encode_wgf_str("群体治療呪文書Ⅲ", c2b),
            (2262, 1): encode_wgf_str("鉄錠", c2b),
            (2265, 1): encode_wgf_str("鋼錠", c2b),
        }
        reloc_27 = patch_xlce_strings(reloc_27, t27_overrides)
        usubs_3e8[27], _ = swap_ox_in_xlce(reloc_27)
        new_3e8 = repack_pakd_exact(usubs_3e8, umeta_3e8, udstart_3e8)
        assert len(new_3e8) <= len(u3e8)
        new_3e8 += b"\x00" * (len(u3e8) - len(new_3e8))
        p_03e8 = tmp_dir / "03E8.BIN"
        p_03e8.write_bytes(new_3e8)
        overlays.append(("/PSP_GAME/USRDIR/03E8.BIN", p_03e8))

        # 4. 01F4.BIN (Menu UI text fid 10241 + Calendar fix + O/X swap + 347 banner graphics fid 50000+)
        print("[4/9] Migrating 01F4.BIN (20 menu text tables + calendar/O-X fixes + 347 banner graphics)...")
        w500 = read_iso_file(wgf_fp, "/PSP_GAME/USRDIR/01F4.BIN")
        u500 = bytearray(read_iso_file(usa_fp, "/PSP_GAME/USRDIR/01F4.BIN"))
        wo41, wz41 = wgf_ft[500]["files"][10241]
        uo41, uz41 = usa_ft[500]["files"][10241]
        wp41, _, _ = parse_pakd_exact(w500[wo41 : wo41 + wz41])
        up41, umeta41, udstart41 = parse_pakd_exact(bytes(u500[uo41 : uo41 + uz41]))
        for i in range(20):
            wh = struct.unpack_from("<iii", wp41[i], 4)
            uh = struct.unpack_from("<iii", up41[i], 4)
            up41[i] = wp41[i] if wh == uh else merge_tail_extended_8b_xlce(wp41[i], up41[i])
        # Fix calendar date in #8: "第22日 火龙之月"
        cal_overrides = {
            (95, 0): encode_wgf_str("第", c2b),
            (96, 0): encode_wgf_str("日 ", c2b),
        }
        zhiyue = encode_wgf_str("之月", c2b)[:-1]
        for mr in range(97, 112):
            moff = struct.unpack_from("<I", up41[8], 16 + mr * 8)[0]
            cal_overrides[(mr, 0)] = read_cstr_bytes(up41[8], moff)[:-1] + zhiyue + b"\x00"
        up41[8] = patch_xlce_strings(up41[8], cal_overrides)
        for i in range(20):
            up41[i], _ = swap_ox_in_xlce(up41[i])
        new_10241 = repack_pakd_exact(up41, umeta41, udstart41)
        _, grew = write_in_sector_slot(u500, uo41, uz41, new_10241, 0x800, None)
        assert not grew
        preload_updates[(500, 10241)] = bytes(u500[uo41 : uo41 + uz41])

        for fid in sorted(usa_ft[500]["files"]):
            if fid < 50000:
                continue
            wo, wz = wgf_ft[500]["files"][fid]
            uo, uz = usa_ft[500]["files"][fid]
            wb, ub = w500[wo : wo + wz], bytes(u500[uo : uo + uz])
            if wb != ub and wb[:4] == b"\x00\x00\x00\x00" and ub[:4] == b"\x00\x00\x00\x00":
                assert wz == uz and wb[:32] == ub[:32]
                u500[uo : uo + uz] = wb
        p_01f4 = tmp_dir / "01F4.BIN"
        p_01f4.write_bytes(u500)
        overlays.append(("/PSP_GAME/USRDIR/01F4.BIN", p_01f4))
        del w500, u500

        # 5. 02BC.BIN (Warren Report: 10 text tables + stats overlap fix + 523 illustrations)
        print("[5/9] Migrating 02BC.BIN (10 Warren Report text tables + 523 graphics)...")
        w700 = read_iso_file(wgf_fp, "/PSP_GAME/USRDIR/02BC.BIN")
        u700 = bytearray(read_iso_file(usa_fp, "/PSP_GAME/USRDIR/02BC.BIN"))
        wr_targets = {0: [0, 3, 4, 5, 6], 1: [0, 1, 2, 3, 4]}
        for fid in sorted(usa_ft[700]["files"]):
            wo, wz = wgf_ft[700]["files"][fid]
            uo, uz = usa_ft[700]["files"][fid]
            wb, ub = w700[wo : wo + wz], bytes(u700[uo : uo + uz])
            if wb == ub:
                continue
            if wb[:4] == b"pakd" and ub[:4] == b"pakd":
                wsubs, _, _ = parse_pakd_exact(wb)
                usubs, umeta, udstart = parse_pakd_exact(ub)
                assert len(wsubs) == len(usubs)
                changed = False
                if fid in wr_targets:
                    for sidx in wr_targets[fid]:
                        ws = wsubs[sidx]
                        assert struct.unpack_from("<iii", ws, 4) == struct.unpack_from("<iii", usubs[sidx], 4)
                        if fid == 0 and sidx == 0:
                            ws = patch_xlce_strings(ws, {(65, 0): b"\x00", (66, 0): b"\x00"})
                        usubs[sidx], _ = swap_ox_in_xlce(ws)
                        changed = True
                for i, (ws, us) in enumerate(zip(wsubs, usubs)):
                    if ws != us and ws[:4] == b"\x00\x00\x00\x00" and us[:4] == b"\x00\x00\x00\x00":
                        assert len(ws) == len(us) and ws[:32] == us[:32]
                        usubs[i] = ws
                        changed = True
                if changed:
                    new_pak = repack_pakd_exact(usubs, umeta, udstart)
                    _, grew = write_in_sector_slot(u700, uo, uz, new_pak, 0x800, None)
                    assert not grew
            elif wb[:4] == b"\x00\x00\x00\x00" and ub[:4] == b"\x00\x00\x00\x00":
                assert len(wb) == len(ub) and wb[:32] == ub[:32]
                u700[uo : uo + uz] = wb
        p_02bc = tmp_dir / "02BC.BIN"
        p_02bc.write_bytes(u700)
        overlays.append(("/PSP_GAME/USRDIR/02BC.BIN", p_02bc))
        del w700, u700

        # 6. 0384..038D.BIN (All chapter story dialogues: 1,606 EMES + speaker names + defeat lines)
        print("[6/9] Migrating 0384..038D.BIN (1,606 EMES chapter dialogues + speaker/defeat tables)...")
        for d in range(900, 910):
            bin_name = f"{d:04X}.BIN"
            iso_p = f"/PSP_GAME/USRDIR/{bin_name}"
            wbin = read_iso_file(wgf_fp, iso_p)
            ubin = bytearray(read_iso_file(usa_fp, iso_p))
            u_sorted = sorted(usa_ft[d]["files"].items(), key=lambda kv: kv[1][0])
            next_off = {
                fid: (u_sorted[i + 1][1][0] if i + 1 < len(u_sorted) else len(ubin))
                for i, (fid, _) in enumerate(u_sorted)
            }
            for fid in sorted(usa_ft[d]["files"]):
                wo, wz = wgf_ft[d]["files"][fid]
                uo, uz = usa_ft[d]["files"][fid]
                wb, ub = wbin[wo : wo + wz], bytes(ubin[uo : uo + uz])
                if wb == ub or wb[:4] != b"pakd" or ub[:4] != b"pakd":
                    continue
                wsubs, _, _ = parse_pakd_exact(wb)
                usubs, umeta, udstart = parse_pakd_exact(ub)
                changed = False
                if d == 900 and fid == 20:
                    usubs[1] = convert_900_20_sub1_8b_to_12b(wsubs[1], usubs[1])
                    assert struct.unpack_from("<iii", wsubs[6], 4) == struct.unpack_from("<iii", usubs[6], 4)
                    usubs[6], _ = swap_ox_in_xlce(wsubs[6])
                    changed = True
                elif d == 908 and fid == 710:
                    ws, us = wsubs[18], usubs[19]
                    assert ws[:4] == b"EMES" and us[:4] == b"EMES"
                    assert struct.unpack_from("<3I", ws, 0) == struct.unpack_from("<3I", us, 0)
                    usubs[19], _ = swap_ox_in_emes(ws)
                    changed = True
                else:
                    assert len(wsubs) == len(usubs)
                    for sidx, (ws, us) in enumerate(zip(wsubs, usubs)):
                        if ws != us and ws[:4] == b"EMES" and us[:4] == b"EMES":
                            assert struct.unpack_from("<3I", ws, 0) == struct.unpack_from("<3I", us, 0)
                            usubs[sidx], _ = swap_ox_in_emes(ws)
                            changed = True
                if changed:
                    new_pak = repack_pakd_exact(usubs, umeta, udstart)
                    new_sz, grew = write_in_sector_slot(ubin, uo, uz, new_pak, 0x800, next_off[fid])
                    if grew:
                        patch_filetable_entry(ft_buf, usa_ft[d]["entry_locs"][fid], uo, new_sz)
                    if d == 900 and fid in (10, 20):
                        preload_updates[(900, fid)] = bytes(ubin[uo : uo + new_sz])
            p_ch = tmp_dir / bin_name
            p_ch.write_bytes(ubin)
            overlays.append((iso_p, p_ch))

        # 7. Remaining graphics, EFX0 animations, prologue narration, and subtitled PSMF videos
        print("[7/9] Migrating 0352, 00C8 (Tarot Q&A EFX0), 07D0 (videos), 0A28 (PNGs), 0A8C (prologue)...")
        # 0352.BIN
        w850 = read_iso_file(wgf_fp, "/PSP_GAME/USRDIR/0352.BIN")
        u850 = bytearray(read_iso_file(usa_fp, "/PSP_GAME/USRDIR/0352.BIN"))
        for fid in sorted(usa_ft[850]["files"]):
            wo, wz = wgf_ft[850]["files"][fid]
            uo, uz = usa_ft[850]["files"][fid]
            wb, ub = w850[wo : wo + wz], bytes(u850[uo : uo + uz])
            if wb == ub or wb[:4] != b"pakd" or ub[:4] != b"pakd":
                continue
            wsubs, _, _ = parse_pakd_exact(wb)
            usubs, umeta, udstart = parse_pakd_exact(ub)
            changed = False
            for i, (ws, us) in enumerate(zip(wsubs, usubs)):
                if ws != us and len(ws) == len(us) and ws[:32] == us[:32]:
                    usubs[i] = ws
                    changed = True
            if changed:
                u850[uo : uo + uz] = repack_pakd_exact(usubs, umeta, udstart)
        p_0352 = tmp_dir / "0352.BIN"
        p_0352.write_bytes(u850)
        overlays.append(("/PSP_GAME/USRDIR/0352.BIN", p_0352))
        del w850, u850

        # 00C8.BIN (stream directly from WGF ISO)
        p_00c8 = tmp_dir / "00C8.BIN"
        extract_iso_file(wgf_fp, "/PSP_GAME/USRDIR/00C8.BIN", p_00c8)
        for fid in sorted(usa_ft[200]["files"]):
            wo, wz = wgf_ft[200]["files"][fid]
            patch_filetable_entry(ft_buf, usa_ft[200]["entry_locs"][fid], wo, wz)
        overlays.append(("/PSP_GAME/USRDIR/00C8.BIN", p_00c8))

        # 07D0.BIN (stream directly from WGF ISO)
        p_07d0 = tmp_dir / "07D0.BIN"
        extract_iso_file(wgf_fp, "/PSP_GAME/USRDIR/07D0.BIN", p_07d0)
        wo1, wz1 = wgf_ft[2000]["files"][1]
        patch_filetable_entry(ft_buf, usa_ft[2000]["entry_locs"][1], wo1, wz1)
        overlays.append(("/PSP_GAME/USRDIR/07D0.BIN", p_07d0))

        # 0A28.BIN
        p_0a28 = tmp_dir / "0A28.BIN"
        extract_iso_file(wgf_fp, "/PSP_GAME/USRDIR/0A28.BIN", p_0a28)
        for fid in sorted(usa_ft[2600]["files"]):
            wo, wz = wgf_ft[2600]["files"][fid]
            patch_filetable_entry(ft_buf, usa_ft[2600]["entry_locs"][fid], wo, wz)
        overlays.append(("/PSP_GAME/USRDIR/0A28.BIN", p_0a28))

        # 0A8C.BIN (fid 1 prologue narration only; keep USA fid 0 credits)
        w27 = read_iso_file(wgf_fp, "/PSP_GAME/USRDIR/0A8C.BIN")
        u27 = bytearray(read_iso_file(usa_fp, "/PSP_GAME/USRDIR/0A8C.BIN"))
        wo, wz = wgf_ft[2700]["files"][1]
        uo, uz = usa_ft[2700]["files"][1]
        _, grew = write_in_sector_slot(u27, uo, uz, w27[wo : wo + wz], 0x800, None)
        assert not grew
        p_0a8c = tmp_dir / "0A8C.BIN"
        p_0a8c.write_bytes(u27)
        overlays.append(("/PSP_GAME/USRDIR/0A8C.BIN", p_0a8c))

        # 8. Sync 0000.BIN & FILETABLE.BIN
        print("[8/9] Syncing preload bundle 0000.BIN & FILETABLE.BIN...")
        usa_0000 = read_iso_file(usa_fp, "/PSP_GAME/USRDIR/0000.BIN")
        new_0000 = patch_0000_bin(usa_0000, preload_updates)
        patch_filetable_entry(ft_buf, usa_ft[0]["entry_locs"][0], 0, len(new_0000))
        p_0000 = tmp_dir / "0000.BIN"
        p_0000.write_bytes(new_0000)
        p_ft = tmp_dir / "FILETABLE.BIN"
        p_ft.write_bytes(ft_buf)
        overlays.append(("/PSP_GAME/USRDIR/0000.BIN", p_0000))
        overlays.append(("/PSP_GAME/USRDIR/FILETABLE.BIN", p_ft))

        # 9. Pack compact output ISO & verify SHA-256 readback
        print(f"[9/9] Packing output ISO -> {out_iso} ...")
        overlays.sort(key=lambda item: item[0])
        pack_iso_overlay(usa_iso, out_iso, overlays)

    print(f"\nSUCCESS: {out_iso} ({out_iso.stat().st_size:,} bytes)")
    print("Ready to play out of the box on PPSSPP (PC / Android / iOS) and real PSP hardware!")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Build Chinese-localized Tactics Ogre USA (ULUS-10565) or One Vision v1.11d ISO."
    )
    ap.add_argument(
        "--usa",
        required=True,
        type=Path,
        help="Path to clean USA ISO (ULUS-10565) or One Vision v1.11d ISO (when --ov is set)",
    )
    ap.add_argument("--wgf", required=True, type=Path, help="Path to WGF Chinese ISO (ULJM-05753)")
    ap.add_argument("-o", "--out", required=True, type=Path, help="Output ISO file path")
    ap.add_argument(
        "--eboot",
        type=Path,
        default=None,
        help="Optional path to decrypted USA EBOOT.BIN (e.g. ULUS10565.BIN dumped by PPSSPP)",
    )
    ap.add_argument(
        "--ov",
        action="store_true",
        help="Patch One Vision v1.11d ISO (preserves all OV gameplay/balance data + 2,897 OV Chinese entries)",
    )
    args = ap.parse_args()
    try:
        if args.ov:
            import patch_ov

            patch_ov.build_ov_patched_iso(args.usa, args.wgf, args.out, args.eboot)
        else:
            build_patched_iso(args.usa, args.wgf, args.out, args.eboot)
        return 0
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
