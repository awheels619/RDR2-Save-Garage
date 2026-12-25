"""GTA V (Xbox Series X|S) story save crypto, header and PSO statistics.

Save Game Data atom: AES-256-ECB encrypted Rockstar PSO frame (PSIN/PMAP/PSCH/PSIG)
followed by a CHKS record and 0x70 padding. Save Game Header atom (272 bytes):
version 1, data size, Jenkins data hash, chained header hash, then a 256-byte
UTF-16LE title.

Save format facts cross-checked against:
- nikankad/GtaVEditor (Apache-2.0): PC SGTA5 AES/CHKS/PSO framing.
- DanCarrillo11/UniversalSaveEditor (GPL-3.0-or-later): GTA V PSO statistic
  structure 0x83125968 and the sp{0,1,2}_* statistic names.
- Live Xbox Series X|S cloud saves downloaded from this account.
"""
from __future__ import annotations

import struct
from collections import defaultdict

from Crypto.Cipher import AES

# ---------------------------------------------------------------- constants
GTA5_XBOX_KEY = bytes.fromhex(
    "66c0d69ece49ca457622b5858f29acb03cbffb0b76143723a1c263a62ae968ec"
)

XBOX_SAVE_HEADER_SIZE = 0x110       # 272 bytes
XBOX_SAVE_HEADER_VERSION = 1
XBOX_TITLE_OFFSET = 0x10
XBOX_TITLE_SIZE = 0x100

CHKS_SEED = 0x3FAC7125
CHKS_RECORD = 20
CHKS_TAG = b"CHKS"
CHKS_TAIL_CONST = 0x7A707070        # 0x7a + 'ppp', stored at record +16

STAT_STRUCTURE = 0x83125968         # "int statistic pair" PSO structure id
STAT_SCHEMA = (
    8,
    (
        (3742647683, 5, 0, 0, 0),    # 0xDF144583 key hash, SInt, offset 0
        (3021077118, 5, 0, 4, 0),    # 0xB411FA7E value,    SInt, offset 4
    ),
)

CHARACTERS = ("Michael", "Franklin", "Trevor")
SKILLS = (
    ("stamina", "Stamina", "STAMINA"),
    ("shooting", "Shooting", "SHOOTING_ABILITY"),
    ("strength", "Strength", "STRENGTH"),
    ("stealth", "Stealth", "STEALTH_ABILITY"),
    ("flying", "Flying", "FLYING_ABILITY"),
    ("driving", "Driving", "WHEELIE_ABILITY"),
    ("lung_capacity", "Lung capacity", "LUNG_CAPACITY"),
    ("special_ability", "Special ability", "SPECIAL_ABILITY"),
)

CASH_MAX = 0x7FFFFFFF
SKILL_MAX = 100
MAX_ATOM_SIZE = 32 * 1024 * 1024


class SaveFormatError(ValueError):
    pass


# ---------------------------------------------------------------- joaat
def je_hash(data: bytes, seed: int = 0, *, signed: bool = True) -> int:
    """Rockstar/Jackie Jenkins one-at-a-time hash.

    Rockstar save checksums use signed bytes (b >= 0x80 counts as b - 256);
    statistic name hashes are ASCII so signed and unsigned are identical.
    """
    h = seed & 0xFFFFFFFF
    for b in data:
        if signed and b >= 0x80:
            b -= 0x100
        h = (h + b) & 0xFFFFFFFF
        h = (h + (h << 10)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF
    h ^= h >> 11
    return (h + (h << 15)) & 0xFFFFFFFF


def name_hash(name: str) -> int:
    return je_hash(name.lower().encode("ascii"), 0)


# ---------------------------------------------------------------- AES
def decrypt_body(data: bytes) -> bytes:
    if not data or len(data) % 16:
        raise SaveFormatError("encrypted save length is not a multiple of 16")
    return AES.new(GTA5_XBOX_KEY, AES.MODE_ECB).decrypt(data)


def encrypt_body(plain: bytes) -> bytes:
    if not plain or len(plain) % 16:
        raise SaveFormatError("plaintext save length is not a multiple of 16")
    return AES.new(GTA5_XBOX_KEY, AES.MODE_ECB).encrypt(plain)


def looks_plaintext(raw: bytes) -> bool:
    return raw[:4] == b"PSIN"


# ---------------------------------------------------------------- Xbox header
def parse_save_header(header: bytes) -> dict:
    if len(header) != XBOX_SAVE_HEADER_SIZE:
        raise SaveFormatError(
            f"Save Game Header must be {XBOX_SAVE_HEADER_SIZE} bytes, got {len(header)}"
        )
    version, size, data_hash, chain = struct.unpack_from("<4I", header, 0)
    title_raw = header[XBOX_TITLE_OFFSET:XBOX_TITLE_OFFSET + XBOX_TITLE_SIZE]
    title = title_raw.decode("utf-16-le", "replace").split("\0", 1)[0]
    return {
        "version": version,
        "data_size": size,
        "data_hash": data_hash,
        "chain": chain,
        "title": title,
        "title_hex": title_raw.hex(),
        "chain_ok": chain == _xbox_header_chain(header),
    }


def _xbox_header_chain(header: bytes) -> int:
    """v1 chain: version LE, size LE, title field, data hash LE (sequential joaat)."""
    value = je_hash(header[0:4], 0)
    value = je_hash(header[4:8], value)
    value = je_hash(header[XBOX_TITLE_OFFSET:XBOX_TITLE_OFFSET + XBOX_TITLE_SIZE], value)
    return je_hash(header[8:12], value)


def save_data_hash(data: bytes) -> int:
    return je_hash(data, 0)


def verify_save_header(header: bytes, data: bytes) -> bool:
    try:
        parsed = parse_save_header(header)
    except SaveFormatError:
        return False
    return (
        parsed["version"] == XBOX_SAVE_HEADER_VERSION
        and parsed["data_size"] == len(data)
        and parsed["data_hash"] == save_data_hash(data)
        and parsed["chain_ok"]
    )


def build_save_header(template: bytes, data: bytes) -> bytes:
    """Rebuild size/data hash/chain while keeping version and title."""
    if len(template) != XBOX_SAVE_HEADER_SIZE:
        raise SaveFormatError(
            f"header template must be {XBOX_SAVE_HEADER_SIZE} bytes, got {len(template)}"
        )
    header = bytearray(template)
    struct.pack_into("<I", header, 0, XBOX_SAVE_HEADER_VERSION)
    struct.pack_into("<I", header, 4, len(data))
    struct.pack_into("<I", header, 8, save_data_hash(data))
    struct.pack_into("<I", header, 12, 0)
    struct.pack_into("<I", header, 12, _xbox_header_chain(bytes(header)))
    return bytes(header)


# ---------------------------------------------------------------- PSO frame
def _u32(raw: bytes, at: int) -> int:
    return struct.unpack_from(">I", raw, at)[0]


class PsoFrame:
    """Validated PSIN/PMAP/PSCH/PSIG frame ending at the CHKS record."""

    def __init__(self, raw: bytes, end: int):
        if end < 16 or end > len(raw):
            raise SaveFormatError("invalid PSO frame end")
        self.parts = {}
        at = 0
        for tag in (b"PSIN", b"PMAP", b"PSCH", b"PSIG"):
            if at + 8 > end or raw[at:at + 4] != tag:
                raise SaveFormatError("unsupported Rockstar PSO section order")
            size = _u32(raw, at + 4)
            if size < 8 or size > end - at:
                raise SaveFormatError(f"{tag.decode()} section exceeds the checksum region")
            self.parts[tag] = (at, size)
            at += size
        if at != end:
            raise SaveFormatError("bytes between PSO frame and CHKS record")
        self.frame_end = end
        self.blocks = []
        self.structures = {}
        self._parse_pmap(raw)
        self._parse_psch(raw)

    def _parse_pmap(self, raw: bytes) -> None:
        start, size = self.parts[b"PMAP"]
        if size < 16:
            raise SaveFormatError("PMAP section too small")
        count = struct.unpack_from(">H", raw, start + 12)[0]
        header = 16
        if count == 0:
            if size < 24:
                raise SaveFormatError("extended PMAP header too small")
            count = struct.unpack_from(">H", raw, start + 16)[0]
            header = 24
        if not 1 <= count <= 8192 or header + count * 16 != size:
            raise SaveFormatError("unsupported PMAP count or size")
        psin_size = self.parts[b"PSIN"][1]
        if not 1 <= _u32(raw, start + 8) <= count:
            raise SaveFormatError("unsupported PMAP root index")
        for i in range(count):
            ident, off, _unused, length = struct.unpack_from(">4I", raw, start + header + i * 16)
            if off < 8 or off > psin_size or length > psin_size - off:
                raise SaveFormatError("PMAP block outside PSIN section")
            self.blocks.append((ident, off, length))

    def _parse_psch(self, raw: bytes) -> None:
        start, size = self.parts[b"PSCH"]
        if size < 12:
            raise SaveFormatError("PSCH section too small")
        count = _u32(raw, start + 8)
        if count > 4096 or 12 + count * 8 > size:
            raise SaveFormatError("PSCH entry table exceeds section")
        for i in range(count):
            ident, off = struct.unpack_from(">II", raw, start + 12 + i * 8)
            if off < 12 + count * 8 or off > size - 12:
                raise SaveFormatError("PSCH structure outside section")
            at = start + off
            descriptor, struct_size = struct.unpack_from(">II", raw, at)
            if descriptor >> 24:
                continue
            fields = descriptor & 0xFFFF
            if fields > 2048 or 12 + fields * 12 > size - off:
                raise SaveFormatError("PSCH structure fields exceed section")
            if ident in self.structures:
                raise SaveFormatError("duplicate PSCH structure definition")
            schema = tuple(struct.unpack_from(">IBBHI", raw, at + 12 + j * 12) for j in range(fields))
            self.structures[ident] = (struct_size, schema)

    def stat_blocks(self):
        """PSIN ranges of int statistic pairs, only when the exact schema matches."""
        if self.structures.get(STAT_STRUCTURE) != STAT_SCHEMA:
            return []
        return [(off, length) for ident, off, length in self.blocks
                if ident == STAT_STRUCTURE and length % 8 == 0]


# ---------------------------------------------------------------- CHKS
def _find_chks(plain: bytes) -> int:
    at = plain.rfind(b"CHKS\0\0\0\x14")
    if at < 0 or at + CHKS_RECORD > len(plain):
        raise SaveFormatError("CHKS record not found near end of save")
    payload_end, _stored = struct.unpack_from(">II", plain, at + 8)
    if payload_end != at + CHKS_RECORD:
        raise SaveFormatError("CHKS end offset does not match record position")
    # Record +16 is a format/trailer byte (0x7a on Series, 0x64 on One), followed by
    # 0x70 block padding; keep it intact and include it in the checksum like the game.
    if plain[at + 17:at + 20] != b"ppp":
        raise SaveFormatError("CHKS trailer marker mismatch")
    return at


def chks_view(plain: bytes, seed: int = CHKS_SEED):
    at = _find_chks(plain)
    stored = _u32(plain, at + 12)
    sample = bytearray(plain[:at + CHKS_RECORD])
    sample[at + 8:at + 16] = bytes(8)
    return at, stored, je_hash(bytes(sample), seed), at + CHKS_RECORD


def verify_chks(plain: bytes, seed: int = CHKS_SEED):
    try:
        at, stored, calc, end = chks_view(plain, seed)
    except SaveFormatError:
        return False, None, None
    return stored == calc, stored, calc


def rehash_chks(plain: bytearray, seed: int = CHKS_SEED):
    at, stored, _calc, end = chks_view(bytes(plain), seed)
    sample = bytearray(plain[:at + CHKS_RECORD])
    sample[at + 8:at + 16] = bytes(8)
    new_hash = je_hash(bytes(sample), seed)
    struct.pack_into(">I", plain, at + 12, new_hash)
    return end, stored, new_hash


# ---------------------------------------------------------------- save model
class Gta5Save:
    """Decrypted GTA V story save payload with statistics editing."""

    def __init__(self, plain: bytes, *, verify: bool = True):
        if not plain.startswith(b"PSIN"):
            raise SaveFormatError("payload is not a decrypted GTA V PSIN save")
        if len(plain) > MAX_ATOM_SIZE:
            raise SaveFormatError("save payload is too large")
        self.plain = bytearray(plain)
        self.original = bytes(plain)
        self.chks_offset, self.chks_stored, self.chks_calc, self.chks_end = chks_view(plain)
        self.checksum_ok = self.chks_stored == self.chks_calc
        if verify and not self.checksum_ok:
            raise SaveFormatError(
                f"CHKS mismatch: stored 0x{self.chks_stored:08X}, calculated 0x{self.chks_calc:08X}"
            )
        self.frame = PsoFrame(plain, self.chks_offset)
        self.padding = plain[self.chks_end:]
        self.stats: dict[int, list[int]] = defaultdict(list)
        for off, length in self.frame.stat_blocks():
            for at in range(off, off + length, 8):
                key = _u32(plain, at)
                self.stats[key].append(at + 4)
        self.characters = self._read_characters()
        if not any(c["present"] for c in self.characters.values()):
            raise SaveFormatError("no GTA V character statistics found in save")

    @classmethod
    def from_atom(cls, raw: bytes):
        """Parse an encrypted or plaintext Save Game Data atom.

        Returns (Gta5Save, encrypted_input).
        """
        if looks_plaintext(raw):
            return cls(raw), False
        if not raw or len(raw) % 16:
            raise SaveFormatError("data atom is not plaintext or AES-256-ECB aligned")
        plain = decrypt_body(raw)
        if not looks_plaintext(plain):
            raise SaveFormatError("data atom does not decrypt to a GTA V PSIN save")
        return cls(plain), True

    def _position(self, key: int):
        matches = self.stats.get(key, [])
        return matches[0] if len(matches) == 1 else None

    def _read_characters(self) -> dict:
        out = {}
        for idx, name in enumerate(CHARACTERS):
            prefix = f"sp{idx}_"
            cash_key = name_hash(prefix + "TOTAL_CASH")
            cash_pos = self._position(cash_key)
            cash_val = struct.unpack_from(">i", self.plain, cash_pos)[0] if cash_pos is not None else None
            skills = {}
            for key, label, suffix in SKILLS:
                pos = self._position(name_hash(prefix + suffix))
                val = struct.unpack_from(">i", self.plain, pos)[0] if pos is not None else None
                skills[key] = {
                    "label": label,
                    "value": val,
                    "offset": pos,
                    "editable": pos is not None and 0 <= val <= SKILL_MAX,
                }
            present = cash_pos is not None or any(v["offset"] is not None for v in skills.values())
            out[name] = {
                "index": idx,
                "present": present,
                "cash": cash_val,
                "cash_offset": cash_pos,
                "cash_editable": cash_pos is not None and 0 <= cash_val <= CASH_MAX,
                "skills": skills,
            }
        return out

    def require_editable(self):
        if not self.checksum_ok:
            raise SaveFormatError("source save checksum is invalid; refusing to edit")
        if not any(block for block in self.frame.stat_blocks()):
            raise SaveFormatError("statistic structure schema not found; refusing to edit")

    def set_cash(self, character: str, value: int) -> int:
        self.require_editable()
        if character not in self.characters:
            raise SaveFormatError(f"unknown character: {character}")
        if not isinstance(value, int) or isinstance(value, bool):
            raise SaveFormatError("cash must be an integer")
        if value < 0 or value > CASH_MAX:
            raise SaveFormatError(f"cash must be 0 through {CASH_MAX}")
        info = self.characters[character]
        if info["cash_offset"] is None:
            raise SaveFormatError(f"{character} has no editable cash statistic")
        if not info["cash_editable"]:
            raise SaveFormatError(f"{character} cash statistic is out of range or duplicated")
        old = info["cash"]
        struct.pack_into(">i", self.plain, info["cash_offset"], value)
        info["cash"] = value
        return old

    def set_skill(self, character: str, skill: str, value: int) -> int:
        self.require_editable()
        if character not in self.characters:
            raise SaveFormatError(f"unknown character: {character}")
        if not isinstance(value, int) or isinstance(value, bool):
            raise SaveFormatError("skill must be an integer")
        if value < 0 or value > SKILL_MAX:
            raise SaveFormatError(f"skill must be 0 through {SKILL_MAX}")
        key = f"{character}.{skill}"
        info = self.characters[character]["skills"].get(skill)
        if info is None:
            raise SaveFormatError(f"unknown skill: {skill}")
        if info["offset"] is None:
            raise SaveFormatError(f"{character} {info['label']} statistic is not in this save")
        if not info["editable"]:
            raise SaveFormatError(f"{character} {info['label']} statistic is out of range or duplicated")
        old = info["value"]
        struct.pack_into(">i", self.plain, info["offset"], value)
        info["value"] = value
        return old

    def max_character(self, character: str):
        changes = []
        info = self.characters.get(character)
        if not info or not info["present"]:
            raise SaveFormatError(f"{character} is not in this save")
        if info["cash_offset"] is not None and info["cash_editable"] and info["cash"] != CASH_MAX:
            old = self.set_cash(character, CASH_MAX)
            changes.append({"character": character, "field": "cash", "old": old, "new": CASH_MAX})
        for key, label, _suffix in SKILLS:
            sk = info["skills"][key]
            if sk["offset"] is not None and sk["editable"] and sk["value"] != SKILL_MAX:
                old = self.set_skill(character, key, SKILL_MAX)
                changes.append({"character": character, "field": key, "label": label,
                                "old": old, "new": SKILL_MAX})
        return changes

    def rehash(self) -> None:
        rehash_chks(self.plain, CHKS_SEED)
        self.chks_stored = self.chks_calc = _u32(self.plain, self.chks_offset + 12)

    def finalize_plain(self) -> bytes:
        """Recompute CHKS and return the plaintext payload."""
        self.rehash()
        return bytes(self.plain)

    def finalize_encrypted(self) -> bytes:
        plain = self.finalize_plain()
        if len(plain) % 16:
            raise SaveFormatError("save payload is not block aligned after edit")
        return encrypt_body(plain)

    def summary(self) -> dict:
        chars = {}
        for name in CHARACTERS:
            c = self.characters[name]
            chars[name] = {
                "present": c["present"],
                "cash": c["cash"],
                "cash_editable": c["cash_editable"],
                "skills": {
                    key: {"label": sk["label"], "value": sk["value"], "editable": sk["editable"]}
                    for key, sk in c["skills"].items()
                },
            }
        return {
            "format": "GTA5-XBOX-STORY",
            "checksum_ok": self.checksum_ok,
            "chks_offset": self.chks_offset,
            "chks_stored": self.chks_stored,
            "chks_calculated": self.chks_calc,
            "stats_unique_keys": len(self.stats),
            "characters": chars,
        }


def inspect_header(header: bytes) -> dict:
    try:
        info = parse_save_header(header)
        return {"status": "save-header", **{k: v for k, v in info.items() if k != "title_hex"}}
    except SaveFormatError as exc:
        return {"status": "unreadable", "error": str(exc), "size": len(header)}


def inspect_bytes(raw: bytes) -> dict:
    """Inspect a local atom (encrypted or plaintext Save Game Data, or header)."""
    if len(raw) == XBOX_SAVE_HEADER_SIZE:
        try:
            info = parse_save_header(raw)
            if info["version"] == XBOX_SAVE_HEADER_VERSION:
                return {"status": "save-header", **{k: v for k, v in info.items() if k != "title_hex"}}
        except SaveFormatError:
            pass
    encrypted = False
    try:
        if looks_plaintext(raw):
            plain = raw
        else:
            if not raw or len(raw) % 16:
                raise SaveFormatError("not plaintext and not AES block aligned")
            plain = decrypt_body(raw)
            if not looks_plaintext(plain):
                raise SaveFormatError("does not decrypt to PSIN")
            encrypted = True
        save = Gta5Save(plain)
        out = save.summary()
        out.update({"status": "encrypted" if encrypted else "plaintext",
                    "size": len(raw), "plain_size": len(plain)})
        return out
    except Exception as exc:
        return {"status": "unreadable", "error": str(exc), "size": len(raw)}


def check_cloud_data_atom(raw: bytes) -> Gta5Save:
    """Strict validation for a Save Game Data atom that is about to be uploaded."""
    if len(raw) > MAX_ATOM_SIZE:
        raise SaveFormatError("save atom is too large")
    save, encrypted = Gta5Save.from_atom(raw)
    if not encrypted:
        raise SaveFormatError("cloud Save Game Data must be encrypted, not plaintext")
    if not save.checksum_ok:
        raise SaveFormatError("cloud Save Game Data has an invalid CHKS checksum")
    return save


def format_money(value) -> str:
    if value is None:
        return "not in this save"
    return f"${value:,}"
