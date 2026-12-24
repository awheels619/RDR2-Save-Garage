import os
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rdr2_garage import rdr2save


def _chks_payload(body: bytes) -> bytes:
    """body + 20-byte CHKS trailer (magic, chunk size, stored length, hash, pad)."""
    chks = len(body)
    payload = bytearray(body + b"CHKS" + b"\x00" * 16)
    struct.pack_into(">I", payload, chks + 4, 20)          # CHKS chunk size
    struct.pack_into(">I", payload, chks + 8, len(payload))  # covered length
    rdr2save.rehash_chks(payload)
    return bytes(payload)


def test_je_hash_zero_seed_zero_data():
    assert rdr2save.je_hash(b"", 0) == 0
    assert rdr2save.je_hash(b"\x00", 0) == 0           # zero byte adds nothing
    assert rdr2save.je_hash(b"\xff", 0) != 0           # signed -1 changes the state
    assert 0 <= rdr2save.je_hash(b"abc") <= 0xFFFFFFFF


def test_chks_roundtrip_and_verify():
    payload = _chks_payload(b"DATA" + os.urandom(64))
    valid, stored, calc = rdr2save.verify_chks(payload, rdr2save.CHKS_SEED)
    assert valid and stored == calc
    # flipping a payload byte breaks the stored checksum until rehash
    broken = bytearray(payload)
    broken[5] ^= 0xFF
    assert not rdr2save.verify_chks(bytes(broken), rdr2save.CHKS_SEED)[0]


def test_xbox_encrypt_decrypt_roundtrip():
    body = b"DATA" + os.urandom(56)                      # 60 + 20-byte trailer = 80 bytes, 16-aligned
    plain = _chks_payload(body)
    assert len(plain) % 16 == 0
    cipher = rdr2save.encrypt_file(plain, "XBOX")
    assert len(cipher) == len(plain)
    assert cipher != plain
    assert rdr2save.decrypt_file(cipher, "XBOX") == plain


def test_pc_encrypt_decrypt_roundtrip_keeps_header():
    header = b"PC-HDR" + os.urandom(0x110 - 6)
    plain = header + _chks_payload(b"RSAV" + os.urandom(56))  # 60 + 20 = 80, 16-aligned
    assert len(plain[0x110:]) % 16 == 0
    cipher = rdr2save.encrypt_file(plain, "PC")
    assert cipher[:0x110] == header
    assert rdr2save.decrypt_file(cipher, "PC") == plain


def test_save_not_multiple_of_16_is_padded_on_encrypt():
    plain = b"DATA" + b"x" * 5
    cipher = rdr2save.encrypt_file(plain, "XBOX")
    assert len(cipher) % 16 == 0
    assert rdr2save.decrypt_file(cipher, "XBOX").startswith(plain)


def test_inspect_reports_encrypted_xbox_and_console_chunks():
    block = b"DATA" + struct.pack(">I", 8 + 32) + (b"a" * 32)
    plain = block + _chks_payload(b"1234")                # 40 + 4 + 20 = 64 bytes, aligned
    assert len(plain) % 16 == 0
    info = rdr2save.inspect_bytes(plain, "XBOX")
    assert info["status"] == "plain", info
    assert info["chunks"] and info["chunks"][0]["id"] == "DATA"

    cipher = rdr2save.encrypt_file(plain, "XBOX")
    info = rdr2save.inspect_bytes(cipher, "XBOX")
    assert info["status"] == "encrypted", info
    assert info["chunks"] and info["chunks"][0]["id"] == "DATA"
    assert any(c["valid"] for c in info["chks"])
