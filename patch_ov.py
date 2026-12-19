#!/usr/bin/env python3
"""One Vision v1.11d Chinese Localization Patcher (2-ISO mode, zero external deps).

Inputs (user-supplied):
  - One Vision v1.11d USA ISO (ULUS-10565)
  - WGF Chinese ISO (ULJM-05753)
  - Optional decrypted USA EBOOT.BIN (ULUS10565.BIN) if OV ISO's EBOOT is encrypted

Bundled open-source data (in ov_data/):
  - 5 OV Chinese translation CSVs (2,897 OV-specific entries, 0 English fallback)
  - ov_03e8_27_wgf_map.json (pure-integer WGF row reuse map; eliminates 3rd vanilla ISO)
  - ov_glyphs.bin (zlib-compressed 216 pre-rendered 16x16 4bpp glyphs:
      id=50 1px-outlined + id=60 Noto Sans SC Medium [SIL OFL 1.1])
"""

from __future__ import annotations

import csv
import json
import re
import struct
import sys
import tempfile
import zlib
from pathlib import Path

import patch_iso as pi

def get_ov_data_dir() -> Path:
    """Locate bundled ov_data/ directory (works both in source tree and PyInstaller onefile EXE)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        p = Path(sys._MEIPASS) / "ov_data"  # type: ignore[attr-defined]
        if p.is_dir():
            return p
    return Path(__file__).resolve().parent / "ov_data"


class FontTableManager:
    """Manages WGF 600:5 id=0 (UTF-16LE codepoint table) and appends new glyphs beyond index 2682."""

    def __init__(self, orig_id0: bytes, char_remap: dict[str, str]) -> None:
        self.orig_count = len(orig_id0) // 2
        self.cps: list[int] = list(struct.unpack(f"<{self.orig_count}H", orig_id0))
        self.wgf_map: dict[int, int] = {}
        for idx, cp in enumerate(self.cps):
            if cp not in self.wgf_map:
                self.wgf_map[cp] = idx
        self.char_remap = char_remap
        self.added_chars: list[tuple[int, str]] = []
        self.next_slot = 2682

    def resolve_index(self, ch: str) -> int:
        if ch in self.char_remap:
            mapped = ord(self.char_remap[ch])
            if mapped in self.wgf_map:
                return self.wgf_map[mapped]
        cp = ord(ch)
        if cp in self.wgf_map:
            return self.wgf_map[cp]
        idx = self.next_slot
        if idx >= 3072:
            raise RuntimeError(f"Font atlas capacity exceeded (3,072 max) while adding {ch!r}")
        self.next_slot += 1
        if idx < len(self.cps):
            self.cps[idx] = cp
        else:
            self.cps.append(cp)
        self.wgf_map[cp] = idx
        self.added_chars.append((idx, ch))
        return idx

    @staticmethod
    def idx_to_bytes(idx: int) -> bytes:
        # Tactics Ogre 2-byte encoding: idx = hi * 255 + lo - 32, lo in [1..255] (never 0x00 NUL!)
        if idx < 223:
            return bytes([idx + 0x20])
        hi, lo = divmod(idx + 0x20 - 1, 255)
        lo += 1
        assert 1 <= hi <= 0xFB and 1 <= lo <= 0xFF
        return bytes([hi, lo])

    def encode_text(self, text: str) -> bytes:
        out = bytearray()
        i = 0
        n = len(text)
        while i < n:
            if text.startswith("\\n", i):
                out.extend(b"\xff\x80")
                i += 2
                continue
            if text.startswith("<DENAM>", i):
                out.extend(b"\xff\x93")
                i += 7
                continue
            if text.startswith("<BTN:", i):
                end = text.find(">", i)
                if end > i:
                    b_id = int(text[i + 5 : end], 16)
                    b_id = pi.OX_MAP.get(b_id, b_id)
                    out.extend(bytes([0xFF, 0x8A, b_id]))
                    i = end + 1
                    continue
            if text.startswith("<ZOMBIE>", i):
                end = text.find("</ZOMBIE>", i)
                if end > i:
                    inner = self.encode_text(text[i + 8 : end])[:-1]
                    assert len(inner) + 3 <= 255
                    out.extend(bytes([0xFF, 0x95, 0x02, 0x01, len(inner) + 3]))
                    out.extend(inner)
                    out.extend(b"\xff\x96")
                    i = end + 9
                    continue
            if text.startswith("<FF:", i):
                end = text.find(">", i)
                if end > i:
                    parts = text[i + 4 : end].split(":")
                    out.append(0xFF)
                    out.append(int(parts[0], 16))
                    if len(parts) > 1:
                        out.extend(bytes.fromhex(parts[1]))
                    i = end + 1
                    continue
            ch = text[i]
            if ch == "\n":
                out.extend(b"\xff\x80")
            elif ch == "\r":
                pass
            else:
                idx = self.resolve_index(ch)
                out.extend(self.idx_to_bytes(idx))
            i += 1
        out.append(0)
        return bytes(out)

    def build_id0_bytes(self) -> bytes:
        return struct.pack(f"<{len(self.cps)}H", *self.cps)


def load_prerendered_glyphs(glyphs_path: Path) -> dict[int, tuple[bytes, bytes]]:
    """Load zlib-compressed pre-rendered 16x16 4bpp glyphs (cp -> (id50_128B, id60_128B))."""
    raw = zlib.decompress(glyphs_path.read_bytes())
    if raw[:4] != b"OVG1":
        raise ValueError(f"Invalid glyph pack header in {glyphs_path}")
    count = struct.unpack_from("<H", raw, 4)[0]
    pos = 6
    table: dict[int, tuple[bytes, bytes]] = {}
    for _ in range(count):
        cp = struct.unpack_from("<I", raw, pos)[0]
        g50 = raw[pos + 4 : pos + 132]
        g60 = raw[pos + 132 : pos + 260]
        table[cp] = (g50, g60)
        pos += 260
    return table


def unpack_grid_4bpp(buf_128: bytes) -> list[list[int]]:
    grid = [[0] * 16 for _ in range(16)]
    for y in range(16):
        row = grid[y]
        base = y * 8
        for x in range(0, 16, 2):
            b = buf_128[base + x // 2]
            row[x] = b & 0xF
            row[x + 1] = b >> 4
    return grid


def write_glyph_to_swizzled_page(page_buf: bytearray, local_idx: int, grid: list[list[int]]) -> None:
    """Write a 16x16 4bpp glyph into a 512x512 PSP GE swizzled texture page."""
    gx = (local_idx % 32) * 16
    gy = (local_idx // 32) * 16
    for dy in range(16):
        y = gy + dy
        for dx in range(16):
            x = gx + dx
            bx = x // 2
            block_idx = (y // 8) * 16 + (bx // 16)
            in_block = (y % 8) * 16 + (bx % 16)
            off = block_idx * 128 + in_block
            val = grid[dy][dx] & 0xF
            if x % 2 == 0:
                page_buf[off] = (page_buf[off] & 0xF0) | val
            else:
                page_buf[off] = (page_buf[off] & 0x0F) | (val << 4)


def expand_wgf_font_block(
    orig_block: bytes,
    added_chars: list[tuple[int, str]],
    glyph_table: dict[int, tuple[bytes, bytes]],
    antialiased: bool,
) -> bytes:
    """Expand WGF id=50 or id=60 from 2,686 glyphs (page2 512x320) to 512x512 using pre-rendered glyphs."""
    if not added_chars:
        return orig_block

    orig_nglyphs = struct.unpack_from("<I", orig_block, 8)[0]
    assert orig_nglyphs == 2686
    p0_hdr_off = len(orig_block) - (131088 + 131088 + 81936)
    assert p0_hdr_off == 0xB28

    max_idx = max(idx for idx, _ in added_chars)
    new_nglyphs = max(orig_nglyphs, max_idx + 1)
    rem = (p0_hdr_off - orig_nglyphs + new_nglyphs) % 8
    if rem:
        new_nglyphs += 8 - rem
    assert new_nglyphs <= 3072

    p2_h = 512
    p2_bytes = 512 * p2_h // 2

    head_and_widths = bytearray(orig_block[:p0_hdr_off])
    struct.pack_into("<I", head_and_widths, 8, new_nglyphs)
    assert head_and_widths[0x14:0x18] == bytes.fromhex("10400100")
    head_and_widths[0x14:0x18] = struct.pack("<BHB", 0x10, p2_h, 0)

    extra_w = new_nglyphs - orig_nglyphs
    head_and_widths.extend(bytes([13]) * extra_w)
    w_base = p0_hdr_off - orig_nglyphs
    for idx, _ in added_chars:
        if idx < orig_nglyphs:
            head_and_widths[w_base + idx] = 13

    p0_and_p1 = orig_block[p0_hdr_off : p0_hdr_off + 131088 + 131088]
    p2_orig_off = p0_hdr_off + 131088 + 131088
    p2_hdr = struct.pack("<4I", 512, p2_h, p2_bytes, p2_bytes)
    p2_pixels = bytearray(orig_block[p2_orig_off + 16 :])
    assert len(p2_pixels) == 81920
    p2_pixels.extend(b"\x00" * (p2_bytes - len(p2_pixels)))

    slot_idx = 1 if antialiased else 0
    for idx, ch in added_chars:
        assert idx >= 2048
        cp = ord(ch)
        if cp not in glyph_table:
            raise KeyError(f"Character {ch!r} (U+{cp:04X}) missing from ov_glyphs.bin")
        grid = unpack_grid_4bpp(glyph_table[cp][slot_idx])
        write_glyph_to_swizzled_page(p2_pixels, idx - 2048, grid)

    out = bytes(head_and_widths) + p0_and_p1 + p2_hdr + bytes(p2_pixels)
    assert len(out) <= 0x64000, f"Expanded font ({len(out)}) exceeds EBOOT 0x64000 cap!"
    return out


def norm_en(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip())


def decode_en_raw(b: bytes) -> str:
    out = []
    i = 0
    n = len(b)
    while i < n and b[i] != 0:
        c = b[i]
        if c == 0xFC and i + 5 < n:
            i += 6
            continue
        if c == 0xFF and i + 1 < n:
            op = b[i + 1]
            if op == 0x80:
                out.append("\\n")
                i += 2
            elif op == 0x8A and i + 2 < n:
                out.append(f"<BTN:{b[i+2]:02X}>")
                i += 3
            elif op == 0x93:
                out.append("<DENAM>")
                i += 2
            elif op == 0x81 and i + 3 < n:
                i += 4
            elif op == 0xA9:
                i += 2
            elif op in (0x84, 0x85, 0x9A) and i + 3 < n:
                out.append(f"<FF:{op:02X}:{b[i+2]:02X}{b[i+3]:02X}>")
                i += 4
            else:
                out.append(f"<FF:{op:02X}>")
                i += 2
            continue
        if 32 <= c < 127:
            out.append(chr(c))
            i += 1
        elif 0x01 <= c <= 0x1F and i + 1 < n:
            out.append(f"<{c:02X}{b[i+1]:02X}>")
            i += 2
        else:
            out.append(f"<{c:02X}>")
            i += 1
    return "".join(out)


def read_cstr(buf: bytes, off: int) -> bytes:
    if off == 0 or off >= len(buf):
        return b""
    end = buf.find(b"\x00", off)
    return buf[off:end] if end >= 0 else b""


def load_batch1_csv(path: Path) -> dict[tuple[str, int, int], str]:
    out: dict[tuple[str, int, int], str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            zh = row["ov_zh"].strip()
            if zh:
                out[(row["table"], int(row["row"]), int(row["col"]))] = zh
    return out


def load_dedup_csv(path: Path, en_col: str, zh_col: str) -> dict[str, str]:
    out: dict[str, str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            en = norm_en(row[en_col])
            zh = row[zh_col].strip()
            if en and zh:
                out[en] = zh
    return out


def get_preload(b0000: bytes, target: tuple[int, int]) -> bytes:
    cnt = struct.unpack_from("<I", b0000, 0)[0]
    pos = 4 + cnt * 8
    for i in range(cnt):
        d, f, sz = struct.unpack_from("<HHI", b0000, 4 + i * 8)
        chunk = b0000[pos : pos + sz]
        pos += sz
        if (d, f) == target:
            return chunk
    raise KeyError(f"Preload entry {target} not found in 0000.BIN")


def rebuild_xlce_generic(tbl: bytes, row_overrides: dict[tuple[int, int], bytes]) -> bytes:
    cnt, doff, rsz = struct.unpack_from("<iii", tbl, 4)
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
            if (r, c) in row_overrides:
                vals[c] = add_str(row_overrides[(r, c)])
            elif tbl_end <= vals[c] < len(tbl):
                vals[c] = add_str(pi.read_cstr_bytes(tbl, vals[c]))
        records.extend(struct.pack(f"<{cols}I", *vals))

    out = bytearray()
    out.extend(b"xlce")
    out.extend(struct.pack("<iii", cnt, doff, rsz))
    out.extend(records)
    out.extend(b"\x00" * (pool_start - len(out)))
    out.extend(pool)
    out.extend(b"\x00" * ((-len(out)) & 15))
    return bytes(out)


def patch_ov_eboot(dec_eboot: bytes) -> bytes:
    """Apply clean USA EBOOT patches + zero-VRAM-overhead slot5->slot1 sharing (790 KB total VRAM)."""
    eb_buf = bytearray(pi.patch_usa_eboot(dec_eboot))

    # 1) Disable separate allocation for slot 5 (id=140) at RVA 0x205AAC (file 0x205B6C):
    #    ori a0, zero, 140 -> addiu a0, zero, -1 (saves 393 KB VRAM + 356 KB in 0000.BIN)
    if struct.unpack_from("<I", eb_buf, 0x205B6C)[0] != 0x3404008C:
        raise ValueError("Unexpected instruction at EBOOT slot5 RVA 0x205AAC")
    struct.pack_into("<I", eb_buf, 0x205B6C, 0x2404FFFF)

    # 2) Disable font VRAM eviction in get_evict_mask (RVA 0x204F90, file 0x205050):
    #    Total font VRAM is only 790 KB (0x0413CB60..0x04200000), safely above every framebuffer.
    if struct.unpack_from("<2I", eb_buf, 0x205050) != (0x27BDFFE0, 0xAFB00000):
        raise ValueError("Unexpected instructions at EBOOT get_evict_mask RVA 0x204F90")
    struct.pack_into("<2I", eb_buf, 0x205050, 0x03E00008, 0x00001025)

    # 3) Hook epilogue of bind_font_slot (RVA 0x20393C, file 0x2039FC) -> reloc-free cave at RVA 0x204FE0
    #    Copies slot 1 (id=60) 64-byte descriptor to slot 5 (id=140) right after slot 1 binds.
    if struct.unpack_from("<2I", eb_buf, 0x2039FC) != (0x8FB00000, 0x8FB10004):
        raise ValueError("Unexpected instructions at EBOOT bind_font_slot epilogue RVA 0x20393C")
    struct.pack_into("<2I", eb_buf, 0x2039FC, 0x100005A8, 0x00000000)

    cave_insns = [
        0x24080001,  # 0x204FE0: addiu t0, zero, 1
        0x16080008,  # 0x204FE4: bne   s0, t0, done (0x205008)
        0x00000000,  # 0x204FE8: nop
        0x8E287A00,  # 0x204FEC: lw    t0, 0x7A00(s1)   # fmgr (s1=0x08AB0000 -> 0x08AB7A00!)
        0x24090040,  # 0x204FF0: addiu t1, zero, 64     # 64 bytes (16 words)
        0x2529FFFC,  # 0x204FF4: addiu t1, t1, -4       # loop:
        0x01095021,  # 0x204FF8: addu  t2, t0, t1
        0x8D4B015C,  # 0x204FFC: lw    t3, 0x015C(t2)   # slot 1
        0x1520FFFC,  # 0x205000: bne   t1, zero, loop
        0xAD4B025C,  # 0x205004: sw    t3, 0x025C(t2)   # slot 5 (delay slot)
        0x8FB00000,  # 0x205008: lw    s0, 0(sp)        # done:
        0x1000FA4D,  # 0x20500C: b     0x203944
        0x8FB10004,  # 0x205010: lw    s1, 4(sp)        # delay slot
    ]
    struct.pack_into(f"<{len(cave_insns)}I", eb_buf, 0x2050A0, *cave_insns)
    return bytes(eb_buf)


def build_ov_patched_iso(ov_iso: Path, wgf_iso: Path, out_iso: Path, eboot_path: Path | None) -> None:
    if out_iso.exists():
        raise FileExistsError(f"Output ISO already exists (refusing to overwrite): {out_iso}")

    ov_data = get_ov_data_dir()
    if not ov_data.is_dir():
        raise FileNotFoundError(f"Missing bundled OV data directory: {ov_data}")

    trans_warren = load_batch1_csv(ov_data / "batch1_warren_02bc.csv")
    trans_menu = load_batch1_csv(ov_data / "batch1_menu_10241.csv")
    trans_classes = load_batch1_csv(ov_data / "batch1_classes_03e8_7.csv")
    trans_names = load_dedup_csv(ov_data / "ov_names.csv", "OV新增英文名", "中文译名(初译待审校)")
    trans_descs = load_dedup_csv(ov_data / "ov_descs.csv", "OV新增英文说明", "中文说明(已译)")
    wgf_row_map: list[list[int]] = json.loads((ov_data / "ov_03e8_27_wgf_map.json").read_text(encoding="utf-8"))
    char_remap: dict[str, str] = json.loads((ov_data / "ov_char_remap.json").read_text(encoding="utf-8"))
    glyph_table = load_prerendered_glyphs(ov_data / "ov_glyphs.bin")

    with ov_iso.open("rb") as ofp, wgf_iso.open("rb") as wfp, tempfile.TemporaryDirectory(
        prefix="to_ov_cn_"
    ) as tmp:
        tmp_dir = Path(tmp)
        pi.validate_source_isos(ofp, wfp)

        wft = pi.parse_filetable(pi.read_iso_file(wfp, "/PSP_GAME/USRDIR/FILETABLE.BIN"))
        ft_buf = bytearray(pi.read_iso_file(ofp, "/PSP_GAME/USRDIR/FILETABLE.BIN"))
        oft = pi.parse_filetable(bytes(ft_buf))

        wgf_0000 = pi.read_iso_file(wfp, "/PSP_GAME/USRDIR/0000.BIN")
        w5_sz = struct.unpack_from("<I", wgf_0000, 8)[0]
        wgf_block_map = dict(pi.parse_600_5(wgf_0000[0x54 : 0x54 + w5_sz]))
        fm = FontTableManager(wgf_block_map[0], char_remap)

        preload_updates: dict[tuple[int, int], bytes] = {}
        overlays: list[tuple[str, Path]] = []

        # 1. Patch EBOOT.BIN
        print("[1/9] Patching EBOOT.BIN (word-wrap + 1.5 MB pool + slot5 shares slot1 VRAM [790 KB])...")
        dec_eboot = pi.locate_decrypted_eboot(ofp, ov_iso, eboot_path)
        p_eboot = tmp_dir / "EBOOT.BIN"
        p_eboot.write_bytes(patch_ov_eboot(dec_eboot))
        overlays.append(("/PSP_GAME/SYSDIR/EBOOT.BIN", p_eboot))

        # 2. 03E8.BIN — Preserve ALL 41 OV gameplay/stat tables; merge 6 Chinese text tables
        print("[2/9] Merging 03E8.BIN (41 OV gameplay tables 100% preserved + 6 Chinese text tables)...")
        w3e8_subs = pi.parse_pakd_exact(pi.read_iso_file(wfp, "/PSP_GAME/USRDIR/03E8.BIN"))[0]
        o3e8_raw = pi.read_iso_file(ofp, "/PSP_GAME/USRDIR/03E8.BIN")
        o3e8_subs, ometa_3e8, odstart_3e8 = pi.parse_pakd_exact(o3e8_raw)

        for tid in (20, 38, 39, 40):
            o3e8_subs[tid], _ = pi.swap_ox_in_xlce(w3e8_subs[tid])

        cls_overrides = {(r, c): fm.encode_text(zh) for (_, r, c), zh in trans_classes.items()}
        merged_7 = rebuild_xlce_generic(w3e8_subs[7], cls_overrides)
        o3e8_subs[7], _ = pi.swap_ox_in_xlce(merged_7)

        # #27 using precomputed WGF reuse row map (no vanilla USA ISO required!)
        o27, w27 = o3e8_subs[27], w3e8_subs[27]
        ocnt27 = struct.unpack_from("<i", o27, 4)[0]
        if ocnt27 != len(wgf_row_map):
            raise ValueError(
                f"03E8 #27 row count mismatch ({ocnt27} != {len(wgf_row_map)}). "
                "Please ensure the input ISO is One Vision v1.11d."
            )

        pool_start_27 = (16 + ocnt27 * 12 + 15) & ~15
        pool_27 = bytearray()
        cache_27: dict[bytes, int] = {}

        def add_str_27(raw_z: bytes) -> int:
            if not raw_z:
                raw_z = b"\x00"
            if raw_z in cache_27:
                return cache_27[raw_z]
            off = pool_start_27 + len(pool_27)
            pool_27.extend(raw_z)
            cache_27[raw_z] = off
            return off

        empty_27 = add_str_27(b"\x00")
        recs_27 = bytearray()
        reused_cnt = translated_cnt = fallback_en_cnt = 0

        for ur in range(ocnt27):
            _, oo1, oo2 = struct.unpack_from("<3I", o27, 16 + ur * 12)
            m1, m2 = wgf_row_map[ur]

            # Col 1 (Name)
            if m1 == -2:
                s1 = b"\x00"
            elif m1 >= 0:
                _, wo1, _ = struct.unpack_from("<3I", w27, 16 + m1 * 12)
                s1 = pi.read_cstr_bytes(w27, wo1)
                reused_cnt += 1
            else:
                on = norm_en(decode_en_raw(read_cstr(o27, oo1)))
                if on in trans_names:
                    s1 = fm.encode_text(trans_names[on])
                    translated_cnt += 1
                else:
                    s1 = pi.read_cstr_bytes(o27, oo1)
                    fallback_en_cnt += 1

            # Col 2 (Description)
            if m2 == -2:
                s2 = b"\x00"
            elif m2 >= 0:
                _, _, wo2 = struct.unpack_from("<3I", w27, 16 + m2 * 12)
                s2 = pi.read_cstr_bytes(w27, wo2)
                reused_cnt += 1
            else:
                od = norm_en(decode_en_raw(read_cstr(o27, oo2)))
                if od in trans_descs:
                    s2 = fm.encode_text(trans_descs[od])
                    translated_cnt += 1
                else:
                    s2 = pi.read_cstr_bytes(o27, oo2)
                    fallback_en_cnt += 1

            recs_27.extend(
                struct.pack(
                    "<3I",
                    0,
                    add_str_27(s1) if s1 != b"\x00" else empty_27,
                    add_str_27(s2) if s2 != b"\x00" else empty_27,
                )
            )

        out_27 = bytearray(b"xlce")
        out_27.extend(struct.pack("<iii", ocnt27, 16, 12))
        out_27.extend(recs_27)
        out_27.extend(b"\x00" * (pool_start_27 - len(out_27)))
        out_27.extend(pool_27)
        out_27.extend(b"\x00" * ((-len(out_27)) & 15))
        o3e8_subs[27], _ = pi.swap_ox_in_xlce(bytes(out_27))
        print(f"  03E8 #27: WGF_reused={reused_cnt}, OV_translated={translated_cnt}, fallback_en={fallback_en_cnt}")

        new_3e8 = pi.repack_pakd_exact(o3e8_subs, ometa_3e8, odstart_3e8)
        assert len(new_3e8) <= len(o3e8_raw), f"03E8 overflow: {len(new_3e8)} > {len(o3e8_raw)}"
        new_3e8 += b"\x00" * (len(o3e8_raw) - len(new_3e8))
        p_03e8 = tmp_dir / "03E8.BIN"
        p_03e8.write_bytes(new_3e8)
        overlays.append(("/PSP_GAME/USRDIR/03E8.BIN", p_03e8))

        # 3. 01F4.BIN & 500:10241
        print("[3/9] Merging 01F4.BIN & 500:10241 (preserving OV #26/#27/#33 configs + OV menu translations)...")
        ov_0000 = pi.read_iso_file(ofp, "/PSP_GAME/USRDIR/0000.BIN")
        o41_raw = get_preload(ov_0000, (500, 10241))
        o41_subs, ometa41, odstart41 = pi.parse_pakd_exact(o41_raw)
        w500 = pi.read_iso_file(wfp, "/PSP_GAME/USRDIR/01F4.BIN")
        u500 = bytearray(pi.read_iso_file(ofp, "/PSP_GAME/USRDIR/01F4.BIN"))
        wo41, wz41 = wft[500]["files"][10241]
        oo41, oz41 = oft[500]["files"][10241]
        wp41 = pi.parse_pakd_exact(w500[wo41 : wo41 + wz41])[0]

        for i in range(20):
            wh = struct.unpack_from("<iii", wp41[i], 4)
            oh = struct.unpack_from("<iii", o41_subs[i], 4)
            base_tbl = wp41[i] if wh == oh else pi.merge_tail_extended_8b_xlce(wp41[i], o41_subs[i])
            overrides: dict[tuple[int, int], bytes] = {}
            for (tkey, r, c), zh in trans_menu.items():
                if tkey == f"10241#{i}":
                    overrides[(r, c)] = fm.encode_text(zh)
            if i == 8:
                overrides[(95, 0)] = fm.encode_text("第")
                overrides[(96, 0)] = fm.encode_text("日 ")
                zhiyue = fm.encode_text("之月")[:-1]
                for mr in range(97, 112):
                    moff = struct.unpack_from("<I", base_tbl, 16 + mr * 8)[0]
                    overrides[(mr, 0)] = pi.read_cstr_bytes(base_tbl, moff)[:-1] + zhiyue + b"\x00"
            if overrides:
                base_tbl = rebuild_xlce_generic(base_tbl, overrides)
            o41_subs[i], _ = pi.swap_ox_in_xlce(base_tbl)

        new_10241 = pi.repack_pakd_exact(o41_subs, ometa41, odstart41)
        _, grew = pi.write_in_sector_slot(u500, oo41, oz41, new_10241, 0x800, None)
        assert not grew, f"500:10241 overflow: {len(new_10241)} > {oz41}"
        preload_updates[(500, 10241)] = bytes(u500[oo41 : oo41 + oz41])

        for fid in sorted(oft[500]["files"]):
            if fid < 50000:
                continue
            wo, wz = wft[500]["files"][fid]
            oo, oz = oft[500]["files"][fid]
            wb, ob = w500[wo : wo + wz], bytes(u500[oo : oo + oz])
            if wb != ob and wb[:4] == b"\x00\x00\x00\x00" and ob[:4] == b"\x00\x00\x00\x00":
                assert wz == oz and wb[:32] == ob[:32]
                u500[oo : oo + oz] = wb
        p_01f4 = tmp_dir / "01F4.BIN"
        p_01f4.write_bytes(u500)
        overlays.append(("/PSP_GAME/USRDIR/01F4.BIN", p_01f4))
        del w500, u500

        # 4. 02BC.BIN (Warren Report + OV Deneb shop schedule + 523 graphics)
        print("[4/9] Merging 02BC.BIN (Warren Report + OV Deneb shop schedule + 523 graphics)...")
        w700 = pi.read_iso_file(wfp, "/PSP_GAME/USRDIR/02BC.BIN")
        o700 = bytearray(pi.read_iso_file(ofp, "/PSP_GAME/USRDIR/02BC.BIN"))
        wr_targets = {0: [0, 3, 4, 5, 6], 1: [0, 1, 2, 3, 4]}
        for fid in sorted(oft[700]["files"]):
            wo, wz = wft[700]["files"][fid]
            oo, oz = oft[700]["files"][fid]
            wb, ob = w700[wo : wo + wz], bytes(o700[oo : oo + oz])
            if wb == ob:
                continue
            if wb[:4] == b"pakd" and ob[:4] == b"pakd":
                wsubs = pi.parse_pakd_exact(wb)[0]
                osubs, ometa, odstart = pi.parse_pakd_exact(ob)
                changed = False
                if fid in wr_targets:
                    for sidx in wr_targets[fid]:
                        ws = wsubs[sidx]
                        if fid == 0 and sidx == 0:
                            ws = pi.patch_xlce_strings(ws, {(65, 0): b"\x00", (66, 0): b"\x00"})
                        elif fid == 1 and sidx == 3:
                            ov_wr = {(r, c): fm.encode_text(zh) for (_, r, c), zh in trans_warren.items()}
                            ws = rebuild_xlce_generic(ws, ov_wr)
                        osubs[sidx], _ = pi.swap_ox_in_xlce(ws)
                        changed = True
                for i, (ws, os_) in enumerate(zip(wsubs, osubs)):
                    if ws != os_ and ws[:4] == b"\x00\x00\x00\x00" and os_[:4] == b"\x00\x00\x00\x00":
                        if len(ws) == len(os_) and ws[:32] == os_[:32]:
                            osubs[i] = ws
                            changed = True
                if changed:
                    new_pak = pi.repack_pakd_exact(osubs, ometa, odstart)
                    _, grew = pi.write_in_sector_slot(o700, oo, oz, new_pak, 0x800, None)
                    assert not grew
            elif wb[:4] == b"\x00\x00\x00\x00" and ob[:4] == b"\x00\x00\x00\x00":
                if len(wb) == len(ob) and wb[:32] == ob[:32]:
                    o700[oo : oo + oz] = wb
        p_02bc = tmp_dir / "02BC.BIN"
        p_02bc.write_bytes(o700)
        overlays.append(("/PSP_GAME/USRDIR/02BC.BIN", p_02bc))
        del w700, o700

        # 5. 0384..038D.BIN (Preserve all OV battle/event configs + 1,606 Chinese EMES)
        print("[5/9] Migrating 0384..038D.BIN (preserving all OV battle configs + 1,606 Chinese EMES)...")
        for d in range(900, 910):
            bin_name = f"{d:04X}.BIN"
            iso_p = f"/PSP_GAME/USRDIR/{bin_name}"
            wbin = pi.read_iso_file(wfp, iso_p)
            obin = bytearray(pi.read_iso_file(ofp, iso_p))
            o_sorted = sorted(oft[d]["files"].items(), key=lambda kv: kv[1][0])
            next_off = {
                fid: (o_sorted[i + 1][1][0] if i + 1 < len(o_sorted) else len(obin))
                for i, (fid, _) in enumerate(o_sorted)
            }
            for fid in sorted(oft[d]["files"]):
                wo, wz = wft[d]["files"][fid]
                oo, oz = oft[d]["files"][fid]
                wb, ob = wbin[wo : wo + wz], bytes(obin[oo : oo + oz])
                if wb == ob or wb[:4] != b"pakd" or ob[:4] != b"pakd":
                    continue
                wsubs = pi.parse_pakd_exact(wb)[0]
                osubs, ometa, odstart = pi.parse_pakd_exact(ob)
                changed = False
                if d == 900 and fid == 20:
                    osubs[1] = pi.convert_900_20_sub1_8b_to_12b(wsubs[1], osubs[1])
                    osubs[6], _ = pi.swap_ox_in_xlce(wsubs[6])
                    changed = True
                elif d == 908 and fid == 710:
                    ws, os_ = wsubs[18], osubs[19]
                    assert ws[:4] == b"EMES" and os_[:4] == b"EMES"
                    osubs[19], _ = pi.swap_ox_in_emes(ws)
                    changed = True
                else:
                    assert len(wsubs) == len(osubs)
                    for sidx, (ws, os_) in enumerate(zip(wsubs, osubs)):
                        if ws != os_ and ws[:4] == b"EMES" and os_[:4] == b"EMES":
                            osubs[sidx], _ = pi.swap_ox_in_emes(ws)
                            changed = True
                if changed:
                    new_pak = pi.repack_pakd_exact(osubs, ometa, odstart)
                    new_sz, grew = pi.write_in_sector_slot(obin, oo, oz, new_pak, 0x800, next_off[fid])
                    if grew:
                        pi.patch_filetable_entry(ft_buf, oft[d]["entry_locs"][fid], oo, new_sz)
                    if d == 900 and fid in (10, 20):
                        preload_updates[(900, fid)] = bytes(obin[oo : oo + new_sz])
            p_ch = tmp_dir / bin_name
            p_ch.write_bytes(obin)
            overlays.append((iso_p, p_ch))

        # 6. Remaining graphics/videos (0352, 00C8, 07D0, 0A8C; keep OV's 0A28/09C4)
        print("[6/9] Migrating 0352, 00C8 (Tarot Q&A EFX0), 07D0 (videos), 0A8C (prologue)...")
        w850 = pi.read_iso_file(wfp, "/PSP_GAME/USRDIR/0352.BIN")
        o850 = bytearray(pi.read_iso_file(ofp, "/PSP_GAME/USRDIR/0352.BIN"))
        for fid in sorted(oft[850]["files"]):
            wo, wz = wft[850]["files"][fid]
            oo, oz = oft[850]["files"][fid]
            wb, ob = w850[wo : wo + wz], bytes(o850[oo : oo + oz])
            if wb == ob or wb[:4] != b"pakd" or ob[:4] != b"pakd":
                continue
            wsubs = pi.parse_pakd_exact(wb)[0]
            osubs, ometa, odstart = pi.parse_pakd_exact(ob)
            changed = False
            for i, (ws, os_) in enumerate(zip(wsubs, osubs)):
                if ws != os_ and len(ws) == len(os_) and ws[:32] == os_[:32]:
                    osubs[i] = ws
                    changed = True
            if changed:
                o850[oo : oo + oz] = pi.repack_pakd_exact(osubs, ometa, odstart)
        p_0352 = tmp_dir / "0352.BIN"
        p_0352.write_bytes(o850)
        overlays.append(("/PSP_GAME/USRDIR/0352.BIN", p_0352))
        del w850, o850

        p_00c8 = tmp_dir / "00C8.BIN"
        pi.extract_iso_file(wfp, "/PSP_GAME/USRDIR/00C8.BIN", p_00c8)
        for fid in sorted(oft[200]["files"]):
            wo, wz = wft[200]["files"][fid]
            pi.patch_filetable_entry(ft_buf, oft[200]["entry_locs"][fid], wo, wz)
        overlays.append(("/PSP_GAME/USRDIR/00C8.BIN", p_00c8))

        p_07d0 = tmp_dir / "07D0.BIN"
        pi.extract_iso_file(wfp, "/PSP_GAME/USRDIR/07D0.BIN", p_07d0)
        wo1, wz1 = wft[2000]["files"][1]
        pi.patch_filetable_entry(ft_buf, oft[2000]["entry_locs"][1], wo1, wz1)
        overlays.append(("/PSP_GAME/USRDIR/07D0.BIN", p_07d0))

        w27_bin = pi.read_iso_file(wfp, "/PSP_GAME/USRDIR/0A8C.BIN")
        o27_bin = bytearray(pi.read_iso_file(ofp, "/PSP_GAME/USRDIR/0A8C.BIN"))
        wo, wz = wft[2700]["files"][1]
        oo, oz = oft[2700]["files"][1]
        _, grew = pi.write_in_sector_slot(o27_bin, oo, oz, w27_bin[wo : wo + wz], 0x800, None)
        assert not grew
        p_0a8c = tmp_dir / "0A8C.BIN"
        p_0a8c.write_bytes(o27_bin)
        overlays.append(("/PSP_GAME/USRDIR/0A8C.BIN", p_0a8c))

        # 7. Expanded Chinese font atlas using pre-rendered Noto Sans SC Medium glyphs (0258.BIN & 600:5)
        print(
            f"[7/9] Building expanded Chinese font (WGF 2,682 + {len(fm.added_chars)} pre-rendered glyphs = {len(fm.cps)} total)..."
        )
        new_id0 = fm.build_id0_bytes()
        new_id50 = expand_wgf_font_block(wgf_block_map[50], fm.added_chars, glyph_table, antialiased=False)
        new_id60 = expand_wgf_font_block(wgf_block_map[60], fm.added_chars, glyph_table, antialiased=True)

        ov_0258 = pi.read_iso_file(ofp, "/PSP_GAME/USRDIR/0258.BIN")
        wgf_0258 = pi.read_iso_file(wfp, "/PSP_GAME/USRDIR/0258.BIN")
        o5_off, o5_sz = oft[600]["files"][5]
        ov_block_map = dict(pi.parse_600_5(ov_0258[o5_off : o5_off + o5_sz]))
        merged_id20 = bytearray(ov_block_map[20])
        merged_id20[16 : 16 + 15 * 64] = wgf_block_map[20][16 : 16 + 15 * 64]
        ov_block_map[20] = bytes(merged_id20)

        usa_order = [0, 100, 20, 30, 40, 60, 90, 140, 50, 10, 120, 130]
        keep_usa_ids = {10, 20, 120, 140}
        new_f5_blocks = []
        for tid in usa_order:
            if tid == 0:
                new_f5_blocks.append((0, new_id0))
            elif tid == 50:
                new_f5_blocks.append((50, new_id50))
            elif tid == 60:
                new_f5_blocks.append((60, new_id60))
            elif tid in keep_usa_ids:
                new_f5_blocks.append((tid, ov_block_map[tid]))
            else:
                new_f5_blocks.append((tid, wgf_block_map[tid]))
        new_f5 = pi.pack_600_5(new_f5_blocks)
        preload_updates[(600, 5)] = new_f5

        blk_bytes_600 = 0x800 << oft[600]["blk_sz"]
        fid_payloads = {5: new_f5}
        for fid in range(6, 13):
            if fid == 8:
                fid_payloads[8] = new_id50
            elif fid == 9:
                fid_payloads[9] = new_id60
            else:
                off, sz = wft[600]["files"][fid]
                fid_payloads[fid] = wgf_0258[off : off + sz]
        off13, sz13 = oft[600]["files"][13]
        fid_payloads[13] = ov_0258[off13 : off13 + sz13]

        new_0258 = bytearray()
        for fid in range(5, 14):
            if len(new_0258) % blk_bytes_600 != 0:
                new_0258 += b"\x00" * (blk_bytes_600 - (len(new_0258) % blk_bytes_600))
            off = len(new_0258)
            payload = fid_payloads[fid]
            new_0258 += payload
            pi.patch_filetable_entry(ft_buf, oft[600]["entry_locs"][fid], off, len(payload))
        p_0258 = tmp_dir / "0258.BIN"
        p_0258.write_bytes(new_0258)
        overlays.append(("/PSP_GAME/USRDIR/0258.BIN", p_0258))

        # 8. Sync 0000.BIN & FILETABLE.BIN
        print("[8/9] Syncing preload bundle 0000.BIN & FILETABLE.BIN...")
        new_0000 = pi.patch_0000_bin(ov_0000, preload_updates)
        pi.patch_filetable_entry(ft_buf, oft[0]["entry_locs"][0], 0, len(new_0000))
        p_0000 = tmp_dir / "0000.BIN"
        p_0000.write_bytes(new_0000)
        p_ft = tmp_dir / "FILETABLE.BIN"
        p_ft.write_bytes(ft_buf)
        overlays.append(("/PSP_GAME/USRDIR/0000.BIN", p_0000))
        overlays.append(("/PSP_GAME/USRDIR/FILETABLE.BIN", p_ft))

        # 9. Pack compact output ISO & verify SHA-256 readback
        print(f"[9/9] Packing output ISO -> {out_iso} ...")
        overlays.sort(key=lambda item: item[0])
        pi.pack_iso_overlay(ov_iso, out_iso, overlays)

    print(f"\nSUCCESS: {out_iso} ({out_iso.stat().st_size:,} bytes)")
    print("Reminder for PPSSPP users: ensure [FakeMipmapChange] -> ULUS10565 = true is in compat.ini.")
