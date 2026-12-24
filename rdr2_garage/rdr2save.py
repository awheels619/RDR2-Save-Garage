# RDR2 save crypto, ported from Dxian998/RDR-Save-Crypto (MIT License).
#
# MIT License
# Copyright (c) Dxian998
# Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
# documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
# rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
# permit persons to whom the Software is furnished to do so, subject to the following conditions:
# The above copyright notice and this permission notice shall be included in all copies or substantial portions of
# the Software.
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.
"""Red Dead Redemption 2 save container crypto and chunk parsing.

Platforms:
  PC     - 272-byte (0x110) plaintext RSAV header, AES-256-ECB body
  PS4    - 288-byte (0x120) plaintext header, AES-256-ECB body
  XBOX   - 0-byte header: the whole file is AES-256-ECB ciphertext
           (Xbox One / Xbox Series Connected Storage blob)

After decryption the payload is RAGE's RSAV chunk table on PC, or the
console chunk blocks (4-char tag + big-endian length + data) on PS4/Xbox.
Every chunk ends with a CHKS trailer (20 bytes) carrying a Jenkins hash.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from Crypto.Cipher import AES

KEYS = {
    "PC": bytes.fromhex("46ED8D3F9435E4EC122CB2E2AF97C57E4C5A8C3092C7844E11C686FF41DF410F"),
    "PS4": bytes.fromhex("1685FFA38D010F0DFE661CF9B5572C500D802648DB37B9ED0F48C57342C022F5"),
    "XBOX": bytes.fromhex("66C0D69ECE49CA457622B5858F29ACB03CBFFB0B76143723A1C263A62AE968EC"),
}

HEADER_SIZES = {
    "PC": 0x110,
    "PS4": 0x120,
    "XBOX": 0,
}

# ---- Xbox "Save Game Header" companion atom --------------------------------
# The cloud container keeps a 280-byte plaintext header next to Save Game Data:
#   u32 version (5), u32 data size, u32 Jehash(encrypted data, seed 0),
#   u32 chained hash, u64 save time, then 0x100 bytes UTF-16LE title.
# The chained hash is over time, title and data hash, in that order.
XBOX_SAVE_HEADER_SIZE = 0x118
XBOX_SAVE_HEADER_VERSION = 5


def save_data_hash(data: bytes) -> int:
    """Hash stored in the Xbox Save Game Header: Jenkins hash over the encrypted atom, seed 0."""
    return je_hash(data, 0)


def _xbox_header_chain(header: bytes) -> int:
    value = je_hash(header[0x10:0x18], 0)
    value = je_hash(header[0x18:0x118], value)
    return je_hash(header[0x08:0x0C], value)


def parse_save_header(header: bytes) -> Dict:
    if len(header) != XBOX_SAVE_HEADER_SIZE:
        raise SaveFormatError(f"Save Game Header must be {XBOX_SAVE_HEADER_SIZE} bytes")
    version, size, data_hash, chain = struct.unpack_from("<4I", header, 0)
    save_time = struct.unpack_from("<Q", header, 0x10)[0]
    title = header[0x18:0x118].decode("utf-16-le", "replace").split("\0", 1)[0]
    return {"version": version, "data_size": size, "data_hash": data_hash,
            "chain": chain, "time": save_time, "title": title,
            "chain_ok": chain == _xbox_header_chain(header)}


def verify_save_header(header: bytes, data: bytes) -> bool:
    """True when the header matches this encrypted Save Game Data atom and its own chain."""
    try:
        parsed = parse_save_header(header)
    except SaveFormatError:
        return False
    return (parsed["version"] == XBOX_SAVE_HEADER_VERSION
            and parsed["data_size"] == len(data)
            and parsed["data_hash"] == save_data_hash(data)
            and parsed["chain_ok"])


def build_save_header(template: bytes, data: bytes) -> bytes:
    """Rebuild Save Game Header for new encrypted data, keeping the save time and title."""
    if len(template) != XBOX_SAVE_HEADER_SIZE:
        raise SaveFormatError(f"Save Game Header must be {XBOX_SAVE_HEADER_SIZE} bytes")
    header = bytearray(template)
    struct.pack_into("<I", header, 0x04, len(data) & 0xFFFFFFFF)
    struct.pack_into("<I", header, 0x08, save_data_hash(data))
    struct.pack_into("<I", header, 0x0C, _xbox_header_chain(bytes(header)))
    return bytes(header)


# Mainstream RDR2 tooling (bucanero's rdr2-decrypter, the C# RDR2SaveEditor) uses
# 0x3FAC7125. Dxian998's RDR-Save-Crypto states 0x3FA9E745. Both are accepted on
# verify; CHKS_SEED is the one written when rehashing.
CHKS_SEED = 0x3FAC7125
ALT_CHKS_SEED = 0x3FA9E745
CHKS_TRAILER = 20
CHKS_TAG = b"CHKS"


class SaveFormatError(ValueError):
    pass


@dataclass(frozen=True)
class Platform:
    name: str
    key: bytes
    header_size: int


def _platform(name: str) -> Platform:
    key = name.upper()
    if key not in KEYS:
        raise SaveFormatError(f"Unsupported platform: {name}. Choose from: {', '.join(KEYS)}")
    return Platform(key, KEYS[key], HEADER_SIZES[key])


def je_hash(data: bytes, seed: int = CHKS_SEED) -> int:
    """Jenkins one-at-a-time hash over signed bytes (32-bit)."""
    num = seed & 0xFFFFFFFF
    for b in data:
        sbyte = b if b < 128 else b - 256
        num = (num + sbyte) & 0xFFFFFFFF
        num = (num + ((num << 10) & 0xFFFFFFFF)) & 0xFFFFFFFF
        num = (num ^ (num >> 6)) & 0xFFFFFFFF
    num = (num + ((num << 3) & 0xFFFFFFFF)) & 0xFFFFFFFF
    num = (num ^ (num >> 11)) & 0xFFFFFFFF
    num = (num + ((num << 15) & 0xFFFFFFFF)) & 0xFFFFFFFF
    return num & 0xFFFFFFFF


def looks_plaintext(data: bytes, platform: str = "XBOX") -> bool:
    """True when the bytes after the platform header already look like a save."""
    header_len = HEADER_SIZES.get(platform.upper())
    if header_len is None:
        return False
    payload = data[header_len:]
    return payload.startswith(b"RSAV") or payload.startswith(b"DATA") or CHKS_TAG in payload[:0x10000]


def decrypt_file(file_bytes: bytes, platform: str = "XBOX") -> bytes:
    plat = _platform(platform)
    if len(file_bytes) < plat.header_size:
        raise SaveFormatError(f"File size ({len(file_bytes)}) smaller than header ({plat.header_size})")
    header = file_bytes[:plat.header_size]
    encrypted = file_bytes[plat.header_size:]
    if len(encrypted) % 16 != 0:
        raise SaveFormatError(f"Encrypted payload length ({len(encrypted)}) must be a multiple of 16")
    cipher = AES.new(plat.key, AES.MODE_ECB)
    return header + cipher.decrypt(encrypted)


def encrypt_file(decrypted_file_bytes: bytes, platform: str = "XBOX") -> bytes:
    plat = _platform(platform)
    if len(decrypted_file_bytes) < plat.header_size:
        raise SaveFormatError(f"File size ({len(decrypted_file_bytes)}) smaller than header ({plat.header_size})")
    header = decrypted_file_bytes[:plat.header_size]
    payload = decrypted_file_bytes[plat.header_size:]
    pad_len = (16 - (len(payload) % 16)) % 16
    cipher = AES.new(plat.key, AES.MODE_ECB)
    return header + cipher.encrypt(payload + b"\x00" * pad_len)


def _chks_view(payload: bytes, seed: int, chks_offset: Optional[int] = None) -> Tuple[int, int, int, int, int]:
    """(chks_offset, start_off, stored_len, orig_hash, calc_hash) for the trailing CHKS trailer."""
    if chks_offset is None:
        chks_offset = payload.rfind(CHKS_TAG)
    if chks_offset < 0:
        raise SaveFormatError("CHKS block not found in payload")
    stored_len = struct.unpack(">I", payload[chks_offset + 8:chks_offset + 12])[0]
    orig_hash = struct.unpack(">I", payload[chks_offset + 12:chks_offset + 16])[0]
    end_off = chks_offset + CHKS_TRAILER
    start_off = end_off - stored_len
    if start_off < 0 or end_off > len(payload):
        start_off = 0
        stored_len = end_off
    chunk = bytearray(payload[start_off:end_off])
    local = chks_offset - start_off
    for i in range(8):
        chunk[local + 8 + i] = 0
    calc_hash = je_hash(bytes(chunk), seed)
    return chks_offset, start_off, stored_len, orig_hash, calc_hash


def verify_chks(payload: bytes, seed: int = CHKS_SEED) -> Tuple[bool, int, int]:
    """(valid, stored_hash, calculated_hash). Does not modify payload."""
    _, _, _, orig_hash, calc_hash = _chks_view(payload, seed)
    return orig_hash == calc_hash, orig_hash, calc_hash


def verify_chks_any_seed(payload: bytes) -> Tuple[Optional[int], bool, int, int]:
    """Try the known seeds. Returns (seed_that_matched_or_None, valid, stored, calculated)."""
    first = None
    for seed in (CHKS_SEED, ALT_CHKS_SEED):
        valid, orig, calc = verify_chks(payload, seed)
        if first is None or valid:
            first = (seed, valid, orig, calc)
        if valid:
            return first
    return first


def rehash_chks(payload: bytearray, seed: int = CHKS_SEED) -> Tuple[int, int]:
    """Recalculate the trailing CHKS hash in place. Returns (stored_len, new_hash)."""
    if not isinstance(payload, bytearray):
        raise TypeError("payload must be a bytearray")
    chks_offset, _, stored_len, orig_hash, calc_hash = _chks_view(bytes(payload), seed)
    struct.pack_into(">I", payload, chks_offset + 8, stored_len)
    struct.pack_into(">I", payload, chks_offset + 12, calc_hash)
    return stored_len, calc_hash


def parse_rsav_chunks(payload: bytes) -> Optional[Dict]:
    """Parse the PC RSAV chunk directory. Returns None when not an RSAV payload."""
    if not payload.startswith(b"RSAV") or len(payload) < 20:
        return None
    magic, ver, hdr_sz, total_sz, chunk_cnt = struct.unpack("<4sIIII", payload[:20])
    chunks = []
    for i in range(chunk_cnt):
        entry_offset = 20 + (i * 16)
        if entry_offset + 16 > len(payload):
            break
        tag_int, unk, off, sz = struct.unpack("<IIII", payload[entry_offset:entry_offset + 16])
        chunks.append({"index": i, "tag": f"0x{tag_int:08X}", "offset": off, "size": sz, "unk": unk})
    return {"magic": magic.decode("ascii"), "version": ver, "header_size": hdr_sz,
            "total_chunk_size": total_sz, "chunk_count": chunk_cnt, "chunks": chunks}


def parse_console_blocks(payload: bytes) -> List[Dict]:
    """Parse console chunk blocks: 4-char tag + big-endian u32 length + data."""
    blocks = []
    offset = 0
    total = len(payload)
    while offset + 8 <= total:
        head = payload[offset:offset + 4]
        if not all(32 <= b <= 126 for b in head):
            break
        chunk_len = struct.unpack(">I", payload[offset + 4:offset + 8])[0]
        if chunk_len < 8 or offset + chunk_len > total:
            break
        blocks.append({"id": head.decode("ascii"), "offset": offset, "size": chunk_len,
                       "data_offset": offset + 8, "data_size": chunk_len - 8})
        offset += chunk_len
    return blocks


def find_all_chks(payload: bytes) -> List[Dict]:
    """Every CHKS trailer in a decrypted payload with its verification status."""
    out = []
    pos = 0
    while True:
        off = payload.find(CHKS_TAG, pos)
        if off < 0 or off + CHKS_TRAILER > len(payload):
            break
        try:
            valid, orig_hash, calc_hash = verify_chks(payload, CHKS_SEED)
            seed = CHKS_SEED
            if not valid:
                alt_valid, alt_orig, alt_calc = verify_chks(payload, ALT_CHKS_SEED)
                if alt_valid:
                    valid, orig_hash, calc_hash, seed = alt_valid, alt_orig, alt_calc, ALT_CHKS_SEED
            _, _, stored_len, _, _ = _chks_view(payload, seed, off)
            out.append({"offset": off, "stored_len": stored_len, "stored": orig_hash,
                        "calc": calc_hash, "valid": valid, "seed": seed})
        except SaveFormatError:
            pass
        pos = off + 4
    return out


def inspect_bytes(file_bytes: bytes, platform: str = "XBOX") -> Dict:
    """Describe a save blob: encrypted or plain, chunks, CHKS status."""
    plat = _platform(platform)
    plain = looks_plaintext(file_bytes, platform)
    if plain:
        payload = file_bytes[plat.header_size:]
        status = "plain"
    else:
        try:
            decrypted = decrypt_file(file_bytes, platform)
        except SaveFormatError as exc:
            # Shorter than a header, not 16-byte aligned: a plaintext metadata /
            # profile / header blob (Xbox Connected Storage companion files).
            return {"platform": platform, "size": len(file_bytes), "status": "other", "error": str(exc)}
        payload = decrypted[plat.header_size:]
        status = "encrypted"
    info: Dict = {"platform": platform, "size": len(file_bytes), "status": status,
                  "payload_size": len(payload), "chunks": [], "chks": []}
    rsav = parse_rsav_chunks(payload)
    if rsav:
        info["container"] = "rsav"
        info["chunks"] = rsav["chunks"]
    else:
        blocks = parse_console_blocks(payload)
        if blocks:
            info["container"] = "console"
            info["chunks"] = blocks
        else:
            info["container"] = "raw"
    info["chks"] = find_all_chks(payload)
    if info["chks"]:
        seed, valid, *_ = verify_chks_any_seed(payload)
        info["chks_seed_matched"] = seed if valid else None
    return info
