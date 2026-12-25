"""RDR2 story-save field reader/writer over a decrypted Xbox payload (RSAV v3).

Field layout (struct/field hashes and offsets) was derived from research
captured in reference/RDR2SaveEditor (the C# editor) and verified against the
live Xbox probe save in saves/probe. All offsets are into the decrypted
payload, whose offsets are what the format's own pointers use.

What is editable right now:
  - money (cash cents, 64-bit stack quantity + CAREER_CASH stat mirror)
  - honor (playerRPGData fields + HONOR_CURRENT stat mirror)
  - mission medals (bronze / silver / gold / no medal)
  - the four title bytes in the PC header are NOT part of Xbox payloads;
    Xbox saves are named from cloud metadata instead (see last_mission)
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from .rdr2save import CHKS_SEED, je_hash

JOAAAT_SEED = 0


class SaveDataError(ValueError):
    pass


def joaat(text: str, seed: int = 0) -> int:
    h = seed & 0xFFFFFFFF
    for ch in text.lower().encode('ascii', 'ignore'):
        h = (h + ch) & 0xFFFFFFFF
        h = (h + ((h << 10) & 0xFFFFFFFF)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + ((h << 3) & 0xFFFFFFFF)) & 0xFFFFFFFF
    h ^= h >> 11
    h = (h + ((h << 15) & 0xFFFFFFFF)) & 0xFFFFFFFF
    return h


def _be32(buf: bytes, off: int) -> int:
    return struct.unpack_from('>I', buf, off)[0]


def _be32s(buf: bytes, off: int) -> int:
    return struct.unpack_from('>i', buf, off)[0]


def _be64s(buf: bytes, off: int) -> int:
    return struct.unpack_from('>q', buf, off)[0]


def _be64(buf: bytes, off: int) -> int:
    return struct.unpack_from('>Q', buf, off)[0]


def _le32(buf: bytes, off: int) -> int:
    return struct.unpack_from('<I', buf, off)[0]


def _put_be32(buf: bytearray, off: int, value: int) -> None:
    struct.pack_into('>I', buf, off, value & 0xFFFFFFFF)


def _put_be32s(buf: bytearray, off: int, value: int) -> None:
    struct.pack_into('>i', buf, off, int(value))


def _put_be64s(buf: bytearray, off: int, value: int) -> None:
    struct.pack_into('>q', buf, off, int(value))


def _u16(buf: bytes, off: int) -> int:
    return struct.unpack_from('>H', buf, off)[0]


class Pso:
    """PSIN (data) + PMAP (struct instances) + PSCH (schema) chunk reader."""

    TYPE_INT = 0x05
    TYPE_FLOAT = 0x07
    TYPE_STRUCT = 0x0C
    TYPE_ARRAY = 0x0D

    def __init__(self, body: bytes, pso_offset: int, pso_end: int):
        self.body = body
        self.blocks: List[Tuple[int, int, int]] = []       # (struct_hash, offset, length)
        self.structs: Dict[int, Tuple[int, List[Tuple[int, int, int, int]]]] = {}
        self.data_offset = pso_offset
        offset = pso_offset
        while offset + 8 <= pso_end:
            magic = bytes(body[offset:offset + 4])
            size = _be32(body, offset + 4)
            if size < 8 or offset + size > pso_end:
                raise SaveDataError('broken PSO chunk %r at 0x%X' % (magic, offset))
            if magic == b'PSIN':
                self.data_offset = offset
            elif magic == b'PMAP':
                self._read_map(body, offset, size)
            elif magic == b'PSCH':
                self._read_schema(body, offset, size)
            offset += size

    def _read_map(self, body: bytes, start: int, size: int) -> None:
        if size < 24:
            return
        count = _u16(body, start + 16)
        for i in range(count):
            entry = start + 24 + i * 16
            if entry + 16 > start + size:
                break
            struct_hash = _be32(body, entry)
            rel = _be32s(body, entry + 4)
            length = _be32s(body, entry + 12)
            self.blocks.append((struct_hash, self.data_offset + rel, length))

    def _read_schema(self, body: bytes, start: int, size: int) -> None:
        if size < 12:
            return
        count = _be32s(body, start + 8)
        for i in range(count):
            entry = start + 12 + i * 8
            if entry + 8 > start + size:
                break
            struct_hash = _be32(body, entry)
            def_off = _be32s(body, entry + 4)
            def_start = start + def_off
            if not (start <= def_start < start + size - 8):
                continue
            header = _be32(body, def_start)
            if header >> 24 != 0:
                continue
            length = _be32(body, def_start + 4)
            field_count = header & 0xFFFF
            fields = []
            for j in range(field_count):
                f = def_start + 12 + j * 12
                if f + 12 > start + size:
                    break
                name = _be32(body, f)
                typ = body[f + 4]
                off = _u16(body, f + 6) | ((body[f + 5] >> 6) << 16)
                ref = _be32(body, f + 8)
                fields.append((name, typ, off, ref))
            self.structs[struct_hash] = (length, fields)

    def instances(self, struct_hash: int) -> List[int]:
        schema = self.structs.get(struct_hash)
        if schema is None or schema[0] <= 0:
            return []
        step = schema[0]
        out: List[int] = []
        for h, off, length in self.blocks:
            if h != struct_hash:
                continue
            out.extend(off + i * step for i in range(length // step))
        return out

    def field(self, struct_hash: int, field_hash: int):
        schema = self.structs.get(struct_hash)
        if schema is None:
            raise SaveDataError('struct %08X not in PSCH' % struct_hash)
        for name, typ, off, ref in schema[1]:
            if name == field_hash:
                return typ, off, ref
        return None

    def field_offset(self, struct_hash: int, field_hash: int) -> int:
        f = self.field(struct_hash, field_hash)
        if f is None:
            raise SaveDataError('field %08X not in struct %08X' % (field_hash, struct_hash))
        return f[1]

    def locate(self, leaf_type: int, *path: int) -> Optional[int]:
        """Body offset of a value reached through embedded structs.

        Mirrors the reference Walk: the top-level struct is the one schema that
        owns the first field with the right type and has exactly one instance.
        """
        if not path:
            return None

        def type_at(i: int) -> int:
            return leaf_type if i == len(path) - 1 else self.TYPE_STRUCT

        roots = [(h, schema) for h, schema in self.structs.items()
                 if any(f[0] == path[0] and f[1] == type_at(0) for f in schema[1])]
        if len(roots) != 1:
            return None
        root_hash, root_schema = roots[0]
        root_len = root_schema[0]
        instances = self.instances(root_hash)
        if len(instances) != 1:
            return None
        relative = 0
        struct_hash = root_hash
        struct_len = root_len
        for i, name in enumerate(path):
            f = self.field(struct_hash, name)
            if f is None or f[0] != type_at(i):
                return None
            relative += f[1]
            struct_hash = f[2]
            if i < len(path) - 1:
                nxt = self.structs.get(struct_hash)
                if nxt is None:
                    return None
                struct_len = nxt[0]
        if relative < 0 or relative >= root_len:
            return None
        return instances[0] + relative


@dataclass
class Section:
    name: str
    name_hash: int
    offset: int
    size: int
    chks_offset: int
    pso_offset: int

    @property
    def pso_end(self) -> int:
        return self.pso_offset + self.size


class Save:
    """A decrypted RDR2 payload (RSAV v3). Binary edits happen in-place."""

    def __init__(self, payload: bytes):
        if not payload.startswith(b'RSAV') or len(payload) < 0x14:
            raise SaveDataError('not an RSAV payload')
        self.body = bytearray(payload)
        self._pso: Dict[int, Pso] = {}
        self.sections = self._read_sections()

    # ---- container ------------------------------------------------------
    def _find_chks(self, pso_offset: int, pso_size: int) -> int:
        end = pso_offset + pso_size
        pso = bytes(self.body[pso_offset:end])
        c = pso.rfind(b'CHKS')
        if c < 0 or c + 20 > len(pso):
            return -1
        if _be32(pso, c + 4) != 20 or _be32(pso, c + 8) != c + 20:
            return -1
        return pso_offset + c

    def _read_sections(self) -> List[Section]:
        b = self.body
        code_offset = _le32(b, 8)
        code_size = _le32(b, 12)
        count = _le32(b, 0x10)
        sections = [Section('CODE', 0, code_offset, code_size,
                            self._find_chks(code_offset + 0x10, code_size),
                            code_offset + 0x10)]
        for i in range(count):
            entry = 0x14 + i * 16
            if entry + 16 > len(b):
                raise SaveDataError('section table truncated')
            name_hash = _le32(b, entry)
            offset = _le32(b, entry + 8)
            size = _le32(b, entry + 12)
            if offset + 16 > len(b):
                raise SaveDataError('section offset outside payload')
            name = bytes(b[offset:offset + 4]).decode('ascii', 'replace')
            sections.append(Section(name, name_hash, offset, size,
                                    self._find_chks(offset + 0x10, size), offset + 0x10))
        return sections

    def pso(self, index: int = 0) -> Pso:
        if index not in self._pso:
            s = self.sections[index]
            # A section is PSO chunks up to and including the CHKS trailer; the
            # rest of `size` is 'p' padding.
            end = s.chks_offset + 20 if s.chks_offset >= 0 else s.pso_end
            self._pso[index] = Pso(bytes(self.body), s.pso_offset, end)
        return self._pso[index]

    def section(self, name: str) -> Optional[Section]:
        return next((s for s in self.sections if s.name == name), None)

    # ---- checksums ------------------------------------------------------
    def bad_checksums(self) -> List[str]:
        bad = []
        for s in self.sections:
            if s.chks_offset < 0:
                bad.append(s.name)
                continue
            length = s.chks_offset + 20 - s.pso_offset
            stored_len = _be32(self.body, s.chks_offset + 8)
            stored_hash = _be32(self.body, s.chks_offset + 12)
            region = bytearray(self.body[s.pso_offset:s.pso_offset + length])
            region[length - 20 + 8:length - 20 + 16] = b'\x00' * 8  # zero length+hash, match reference
            calc = je_hash(bytes(region), CHKS_SEED)
            if stored_len != length or calc != stored_hash:
                bad.append(s.name)
        return bad

    def update_checksums(self) -> None:
        for s in self.sections:
            if s.chks_offset < 0:
                raise SaveDataError('section %s has no CHKS chunk' % s.name)
            length = s.chks_offset + 20 - s.pso_offset
            region = bytearray(self.body[s.pso_offset:s.pso_offset + length])
            region[length - 20 + 8:length - 20 + 16] = b'\x00' * 8
            h = je_hash(bytes(region), CHKS_SEED)
            _put_be32(self.body, s.chks_offset + 8, length)
            _put_be32(self.body, s.chks_offset + 12, h)
        self._pso.clear()

    def payload(self) -> bytes:
        return bytes(self.body)

    # ---- stats (CODE, struct 0x83125968) --------------------------------
    MAP_STRUCT = 0x83125968
    KEY_FIELD = 0xD8D74974
    VALUE_FIELD = 0xB411FA7E

    def stat_offset(self, stat: int, sub: int = 0) -> Optional[int]:
        pso = self.pso(0)
        key_off = pso.field_offset(self.MAP_STRUCT, self.KEY_FIELD)
        val_off = pso.field_offset(self.MAP_STRUCT, self.VALUE_FIELD)
        hits = []
        for o in pso.instances(self.MAP_STRUCT):
            if _be32(self.body, o + key_off) == stat and _be32(self.body, o + key_off + 4) == sub:
                hits.append(o)
        if len(hits) == 1:
            return hits[0] + val_off
        if len(hits) > 1:
            raise SaveDataError('stat %08X/%08X found %d times' % (stat, sub, len(hits)))
        return None

    def get_stat(self, name: str, sub: int = 0) -> Optional[int]:
        off = self.stat_offset(joaat(name), sub)
        return None if off is None else _be32s(self.body, off)

    def set_stat(self, name: str, value: int, sub: int = 0) -> None:
        off = self.stat_offset(joaat(name), sub)
        if off is None:
            raise SaveDataError('stat %s is not in this save' % name)
        _put_be32s(self.body, off, value)

    # ---- inventory (CODE, struct 0x8CE2CF3F) ----------------------------
    INV_STRUCT = 0x8CE2CF3F
    INV_ID = 0xD8CBE729
    INV_PARENT = 0x53385A19
    INV_ITEM = 0xF50C1B43
    INV_SLOT = 0x72F3252E
    INV_QUANTITY = 0x02B6478E
    CASH_ITEM = joaat('CURRENCY_CASH')
    CURRENCY_SLOT = joaat('SLOTID_CURRENCY')
    SATCHEL = joaat('SLOTID_SATCHEL')

    def inventory(self) -> List[dict]:
        pso = self.pso(0)
        id_off = pso.field_offset(self.INV_STRUCT, self.INV_ID)
        parent_off = pso.field_offset(self.INV_STRUCT, self.INV_PARENT)
        item_off = pso.field_offset(self.INV_STRUCT, self.INV_ITEM)
        slot_off = pso.field_offset(self.INV_STRUCT, self.INV_SLOT)
        qty_off = pso.field_offset(self.INV_STRUCT, self.INV_QUANTITY)
        out = []
        for o in pso.instances(self.INV_STRUCT):
            out.append({'offset': o + qty_off,
                        'id': _be64(self.body, o + id_off),
                        'parent': _be64(self.body, o + parent_off),
                        'hash': _be32(self.body, o + item_off),
                        'slot': _be32(self.body, o + slot_off),
                        'quantity': _be64s(self.body, o + qty_off)})
        return out

    def cash(self) -> int:
        """Wallet balance in cents (see reference/RDR2SaveEditor Money.cs)."""
        hits = [i for i in self.inventory()
                if i['hash'] == self.CASH_ITEM and i['slot'] == self.CURRENCY_SLOT]
        if len(hits) != 1:
            raise SaveDataError('cash stack found %d times' % len(hits))
        return hits[0]['quantity']

    def set_cash(self, cents: int) -> None:
        if cents < 0 or cents > 99_999_999_999:
            raise SaveDataError('cash must be 0..999,999,999.99 dollars')
        hits = [i for i in self.inventory()
                if i['hash'] == self.CASH_ITEM and i['slot'] == self.CURRENCY_SLOT]
        if len(hits) != 1:
            raise SaveDataError('cash stack found %d times' % len(hits))
        _put_be64s(self.body, hits[0]['offset'], cents)
        off = self.stat_offset(joaat('CAREER_CASH'))
        if off is not None:
            _put_be32s(self.body, off, min(cents, 0x7FFFFFFF))

    def set_item_quantity(self, item_hash: int, quantity: int, slot: Optional[int] = None) -> dict:
        """Change one inventory stack's quantity. item_hash is joaat(ITEM_NAME)."""
        if item_hash == self.CASH_ITEM:
            raise SaveDataError('cash is edited with set_cash so CAREER_CASH stays in sync')
        if not 0 <= quantity <= 999_999:
            raise SaveDataError('item quantity must be 0..999999')
        hits = [i for i in self.inventory()
                if i['hash'] == item_hash and (slot is None or i['slot'] == slot)]
        if not hits:
            raise SaveDataError('item %08X%s is not in this save' % (
                item_hash, '' if slot is None else ' in slot %08X' % slot))
        if len(hits) > 1:
            raise SaveDataError('item %08X appears in %d stacks; pass --item-slot SLOT' % (
                item_hash, len(hits)))
        _put_be64s(self.body, hits[0]['offset'], quantity)
        return {'hash': item_hash, 'slot': hits[0]['slot'], 'quantity': quantity}

    # ---- honor (playerRPGData in Sxxx sections) -------------------------
    RPG_STRUCT = 0xB5D75947
    HONOR_FIELD = 0xA53CDE40
    HIGHEST_FIELD = 0x901D4657
    LOWEST_FIELD = 0xABB82924
    FEATURE_UNLOCKED = 0x1806E28A
    FEATURE_WORD0 = 0x5BFE3278
    WIDE_RANGE_FEATURE = 6

    def _honor_layout(self):
        for idx, sec in enumerate(self.sections):
            if sec.name == 'CODE':
                continue
            try:
                pso = self.pso(idx)
                h = pso.locate(Pso.TYPE_INT, self.RPG_STRUCT, self.HONOR_FIELD)
                if h is None:
                    continue
                hi = pso.locate(Pso.TYPE_INT, self.RPG_STRUCT, self.HIGHEST_FIELD)
                lo = pso.locate(Pso.TYPE_INT, self.RPG_STRUCT, self.LOWEST_FIELD)
                if hi is None or lo is None:
                    return None
                feat = pso.locate(Pso.TYPE_INT, self.FEATURE_UNLOCKED, self.FEATURE_WORD0)
                return h, hi, lo, feat
            except (SaveDataError, struct.error):
                continue
        return None

    def honor(self) -> Optional[int]:
        layout = self._honor_layout()
        return None if layout is None else _be32s(self.body, layout[0])

    def honor_limit(self) -> int:
        layout = self._honor_layout()
        if layout and layout[3] is not None:
            if _be32s(self.body, layout[3]) & (1 << self.WIDE_RANGE_FEATURE):
                return 320
        return 240

    def set_honor(self, value: int) -> None:
        layout = self._honor_layout()
        if layout is None:
            raise SaveDataError('honor was not found in this save')
        limit = self.honor_limit()
        if not -limit <= value <= limit:
            raise SaveDataError('honor must be -%d..%d in this save' % (limit, limit))
        h_off, hi_off, lo_off, _feat = layout
        _put_be32s(self.body, h_off, value)
        current = self.stat_offset(joaat('HONOR_CURRENT'))
        if current is not None:
            _put_be32s(self.body, current, value)
        level = min(8, abs(value) // 40)
        if value > 0 and level > _be32s(self.body, hi_off):
            _put_be32s(self.body, hi_off, level)
        if value < 0 and level > _be32s(self.body, lo_off):
            _put_be32s(self.body, lo_off, level)

    def max_honor(self) -> int:
        """Unlock the wide honor range and set honor to its +320 maximum."""
        layout = self._honor_layout()
        if layout is None:
            raise SaveDataError('honor was not found in this save')
        feat = layout[3]
        if feat is not None:
            _put_be32(self.body, feat, _be32(self.body, feat) | (1 << self.WIDE_RANGE_FEATURE))
        self.set_honor(320)
        return 320

    # ---- missions (CODE, struct 0x03A83D72) -----------------------------
    MISSION_STRUCT = 0x03A83D72
    MISSION_NAME = 0xE6E17F14
    MISSION_MEDAL = 0xE4BB5967
    MISSION_TIME = 0x4CA303AA

    def missions(self) -> List[dict]:
        pso = self.pso(0)
        name_off = pso.field_offset(self.MISSION_STRUCT, self.MISSION_NAME)
        medal_off = pso.field_offset(self.MISSION_STRUCT, self.MISSION_MEDAL)
        time_off = pso.field_offset(self.MISSION_STRUCT, self.MISSION_TIME)
        out = []
        for i, o in enumerate(pso.instances(self.MISSION_STRUCT)):
            h = _be32(self.body, o + name_off)
            out.append({'index': i, 'medal_offset': o + medal_off,
                        'hash': h, 'medal': _be32(self.body, o + medal_off),
                        'timestamp': _be32(self.body, o + time_off),
                        '_order': i})
        return out

    def set_medal(self, mission: dict, medal: int) -> None:
        if medal not in (2, 3, 4, 5):
            raise SaveDataError('medal must be 2 (none), 3 bronze, 4 silver, 5 gold')
        _put_be32(self.body, mission['medal_offset'], medal)

    # ---- player attributes (Rank / POINTS stats + playerRPGData) --------
    RPG_XP_STRUCT = 0x18D8E817
    RPG_XP_FIELDS = (('health', 0x5F2823EC), ('stamina', 0xB0D8474B),
                     ('dead_eye', 0x5167083A))
    RPG_CORE_STRUCT = 0xC3364EDC
    RPG_CORE_SLOTS = (('health', 0xA7808543), ('stamina', 0xD247DAD1),
                      ('dead_eye', 0x534D5CDE))
    RPG_CORE_VALUE = 0xF9D91A81

    def _rpg_pso_index(self) -> int:
        for idx, sec in enumerate(self.sections):
            if sec.name == 'CODE':
                continue
            try:
                pso = self.pso(idx)
                if pso.locate(Pso.TYPE_INT, self.RPG_STRUCT, self.HONOR_FIELD) is not None:
                    return idx
            except SaveDataError:
                continue
        raise SaveDataError('playerRPGData was not found in this save')

    def max_player_attributes(self, rank: int = 8, points: int = 999999,
                             core: int = 100) -> dict:
        """Set Health/Stamina/Dead Eye rank+points and fill their cores."""
        stat_subs = {'health': joaat('HEALTH'), 'stamina': joaat('STAMINA'),
                     'dead_eye': joaat('SPECIAL_ABILITY')}
        rank_key = joaat('RANK')
        points_key = joaat('POINTS')
        out = {}
        for name, sub in stat_subs.items():
            ro = self.stat_offset(rank_key, sub)
            po = self.stat_offset(points_key, sub)
            if ro is None or po is None:
                raise SaveDataError('attribute stat %s missing' % name)
            _put_be32s(self.body, ro, rank)
            _put_be32s(self.body, po, points)
            out[name] = {'rank': rank, 'points': points, 'core': core}
        idx = self._rpg_pso_index()
        pso = self.pso(idx)
        for name, field in self.RPG_XP_FIELDS:
            off = pso.locate(Pso.TYPE_FLOAT, self.RPG_STRUCT, self.RPG_XP_STRUCT, field)
            if off is None:
                raise SaveDataError('attribute XP field %s missing' % name)
            struct.pack_into('>f', self.body, off, float(points))
        for name, field in self.RPG_CORE_SLOTS:
            off = pso.locate(Pso.TYPE_FLOAT, self.RPG_STRUCT, self.RPG_CORE_STRUCT,
                             field, self.RPG_CORE_VALUE)
            if off is None:
                raise SaveDataError('attribute core %s missing' % name)
            struct.pack_into('>f', self.body, off, float(core))
        # live dead-eye meter and current player cores
        off = pso.locate(Pso.TYPE_FLOAT, self.RPG_STRUCT, 0xAC9B10ED)
        if off is not None:
            struct.pack_into('>f', self.body, off, float(core))
        return out

    # ---- horses (savedGlobals root struct: slot array + bonding + cores) --
    HORSE_ROOT = 0x41D6F894
    HORSE_ROOT_FIELD = 0x454E4C92
    HORSE_SLOTS = 0x41D6F8A3
    HORSE_SLOT_STRUCT = 0x41D6F8A4
    HORSE_SLOT_FIELDS = (0x823E6C75, 0x15F493E3, 0x26A1353C, 0x385F58B8,
                         0xCD1C8234, 0xDCD721A9, 0xF1FA4BEF)
    HORSE_MODEL_FIELD = 0xFB7F9098
    HORSE_BONDING_STRUCT = 0x41D6F8AD
    HORSE_BOND_LEVEL_FIELD = 0x8F4F7906
    HORSE_BOND_XP_FIELD = 0x0ACE23DE
    HORSE_CORES_STRUCT = 0x41D6F8AF
    HORSE_CORE_SLOTS = (0x17F353B7, 0x1680D0DE)
    HORSE_CORE_STRUCT = 0x41D6F8B0
    HORSE_CORE_VALUE_FIELD = 0xC7B74C5A
    HORSE_CORE_BUFFER_FIELDS = (0x8E3F4DF6, 0x927B183E)

    def horses(self) -> List[dict]:
        """Saved horse slots (up to 7), with model, bonding and core values."""
        for idx, sec in enumerate(self.sections):
            if sec.name == 'CODE':
                continue
            pso = self.pso(idx)
            roots = pso.instances(self.HORSE_ROOT)
            if not roots:
                continue
            root = roots[0]
            a2 = root + pso.field_offset(self.HORSE_ROOT, self.HORSE_ROOT_FIELD)
            stable = _be32s(self.body, a2 + pso.field_offset(
                0x41D6F8A2, 0xC3033509))
            a3 = a2 + pso.field_offset(0x41D6F8A2, 0xC6BF8E88)
            out = []
            for i, f in enumerate(self.HORSE_SLOT_FIELDS):
                base = a3 + pso.field_offset(self.HORSE_SLOTS, f)
                model = _be32(self.body, base + pso.field_offset(
                    self.HORSE_SLOT_STRUCT, self.HORSE_MODEL_FIELD))
                bond_base = base + pso.field_offset(
                    self.HORSE_SLOT_STRUCT, 0xC6E18C52)
                level = _be32s(self.body, bond_base + pso.field_offset(
                    self.HORSE_BONDING_STRUCT, self.HORSE_BOND_LEVEL_FIELD))
                xp = struct.unpack_from('>f', self.body, bond_base + pso.field_offset(
                    self.HORSE_BONDING_STRUCT, self.HORSE_BOND_XP_FIELD))[0]
                cores_base = base + pso.field_offset(
                    self.HORSE_SLOT_STRUCT, 0x081336B0)
                cores = []
                for cf in self.HORSE_CORE_SLOTS:
                    cbase = cores_base + pso.field_offset(self.HORSE_CORES_STRUCT, cf)
                    val = _be32s(self.body, cbase + pso.field_offset(
                        self.HORSE_CORE_STRUCT, self.HORSE_CORE_VALUE_FIELD))
                    buf = struct.unpack_from('>f', self.body, cbase + pso.field_offset(
                        self.HORSE_CORE_STRUCT, self.HORSE_CORE_BUFFER_FIELDS[0]))[0]
                    cores.append({'value': val, 'buffer': round(buf, 3)})
                out.append({'slot': i, 'occupied': model != 0, 'model': model,
                            'active': i == stable, 'bond_level': level,
                            'bond_xp': round(xp, 2), 'cores': cores})
            return out
        raise SaveDataError('horse data was not found in this save')

    def max_horse(self, bond_level: int = 4, bond_xp: float = 2000.0,
                  core: int = 100) -> dict:
        """Fill every occupied horse slot: bonding max, cores full."""
        for idx, sec in enumerate(self.sections):
            if sec.name == 'CODE':
                continue
            pso = self.pso(idx)
            roots = pso.instances(self.HORSE_ROOT)
            if not roots:
                continue
            root = roots[0]
            a2 = root + pso.field_offset(self.HORSE_ROOT, self.HORSE_ROOT_FIELD)
            stable = _be32s(self.body, a2 + pso.field_offset(
                0x41D6F8A2, 0xC3033509))
            a3 = a2 + pso.field_offset(0x41D6F8A2, 0xC6BF8E88)
            done = []
            for i, f in enumerate(self.HORSE_SLOT_FIELDS):
                base = a3 + pso.field_offset(self.HORSE_SLOTS, f)
                model = _be32(self.body, base + pso.field_offset(
                    self.HORSE_SLOT_STRUCT, self.HORSE_MODEL_FIELD))
                if model == 0:
                    continue
                bond_base = base + pso.field_offset(
                    self.HORSE_SLOT_STRUCT, 0xC6E18C52)
                _put_be32s(self.body, bond_base + pso.field_offset(
                    self.HORSE_BONDING_STRUCT, self.HORSE_BOND_LEVEL_FIELD), bond_level)
                struct.pack_into('>f', self.body, bond_base + pso.field_offset(
                    self.HORSE_BONDING_STRUCT, self.HORSE_BOND_XP_FIELD), float(bond_xp))
                cores_base = base + pso.field_offset(
                    self.HORSE_SLOT_STRUCT, 0x081336B0)
                for cf in self.HORSE_CORE_SLOTS:
                    cbase = cores_base + pso.field_offset(self.HORSE_CORES_STRUCT, cf)
                    _put_be32s(self.body, cbase + pso.field_offset(
                        self.HORSE_CORE_STRUCT, self.HORSE_CORE_VALUE_FIELD), core)
                    for bf in self.HORSE_CORE_BUFFER_FIELDS:
                        struct.pack_into('>f', self.body, cbase + pso.field_offset(
                            self.HORSE_CORE_STRUCT, bf), 0.0)
                done.append({'slot': i, 'model': '%08X' % model,
                             'active': i == stable, 'bond_level': bond_level,
                             'bond_xp': bond_xp, 'cores': core})
            # highest bond level reached + sprint bonding bonus unlocked
            if root + (1095 + 3141) * 8 <= len(self.body):
                _put_be32s(self.body, root + (1095 + 3135) * 8, bond_level)
                _put_be32s(self.body, root + (1095 + 3140) * 8, 1)
            return {'horses': done}
        raise SaveDataError('horse data was not found in this save')

    def last_mission(self) -> Optional[dict]:
        """The mission the save was last at: latest timestamp (or last entry)."""
        ms = self.missions()
        if not ms:
            return None
        best = max(ms, key=lambda m: (m['timestamp'], m['_order']))
        return best


def hex_lower(text: str) -> str:
    return joaat(text).to_bytes(4, 'big').hex()


# ---- mission names ---------------------------------------------------------
_CHAPTERS = {1: 'Chapter 1: Colter', 2: 'Chapter 2: Horseshoe Overlook',
             3: 'Chapter 3: Clemens Point', 4: 'Chapter 4: Saint Denis',
             5: 'Chapter 5: Guarma', 6: 'Chapter 6: Beaver Hollow',
             7: 'Epilogue 1: Pronghorn Ranch', 8: 'Epilogue 2: Beecher\'s Hope'}
_MEDAAL = {2: 'completed, no medal', 3: 'bronze', 4: 'silver', 5: 'gold'}
_MISSION_BY_HASH: Optional[Dict[int, Tuple[str, str, Optional[int]]]] = None


def mission_by_hash(h: int):
    """(code, title, chapter or None) for a stored mission hash, or None."""
    global _MISSION_BY_HASH
    if _MISSION_BY_HASH is None:
        from .missions_data import MISSIONS
        _MISSION_BY_HASH = {joaat(code): (code, title, ch) for code, (title, _k, ch) in MISSIONS.items()}
    return _MISSION_BY_HASH.get(h)


def chapter_name(ch: Optional[int]) -> str:
    return _CHAPTERS.get(ch, 'Strangers & side missions') if ch else 'Strangers & side missions'


def save_identity(payload: bytes) -> dict:
    """Describe a decrypted payload for the save picker.

    Returns {'mission_code','mission_title','chapter','medal','timestamp',
             'honor','cash'} where fields may be None if not found.
    """
    s = Save(payload)
    out = {'mission_code': None, 'mission_title': None, 'chapter': None, 'medal': None,
           'medal_name': None, 'timestamp': None, 'honor': None, 'cash': None, 'missions': 0}
    missions = s.missions()
    out['missions'] = len(missions)
    last = s.last_mission()
    if last:
        info = mission_by_hash(last['hash'])
        out['mission_code'] = info[0] if info else '%08X' % last['hash']
        out['mission_title'] = info[1] if info else 'Unknown mission (%08X)' % last['hash']
        out['chapter'] = info[2] if info else None
        out['medal'] = last['medal']
        out['medal_name'] = MEDAL_NAMES.get(last['medal'], str(last['medal']))
        out['timestamp'] = last['timestamp']
    try:
        out['honor'] = s.honor()
    except SaveDataError:
        out['honor'] = None
    try:
        out['cash'] = s.cash()
    except SaveDataError:
        out['cash'] = None
    return out


MEDAL_NAMES = {0: 'not completed', 1: 'not completed', 2: 'completed, no medal',
               3: 'bronze', 4: 'silver', 5: 'gold'}
MEDAL_VALUES = {'completed, no medal': 2, 'bronze': 3, 'silver': 4, 'gold': 5}


def save_label(identity: dict) -> str:
    """Human title for a save: last mission + chapter, e.g.
    'Enter, Pursued by a Memory  ·  Chapter 1: Colter'."""
    if identity.get('mission_title'):
        return '%s  \u00b7  %s' % (identity['mission_title'], chapter_name(identity.get('chapter')))
    return 'Empty or unknown story save'
