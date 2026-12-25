import copy
import json
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gta5_garage import cli, gta5save
from gta5_garage.xbox_cloud import common


def _stat_pairs():
    pairs = []
    for idx in range(3):
        prefix = f"sp{idx}_"
        pairs.append((gta5save.name_hash(prefix + "TOTAL_CASH"), 1000 + idx))
        for n, (_key, _label, suffix) in enumerate(gta5save.SKILLS):
            pairs.append((gta5save.name_hash(prefix + suffix), 10 + n))
    return pairs


def _synthetic_plain():
    pairs = _stat_pairs()
    stats = b"".join(struct.pack(">Ii", k, v) for k, v in pairs)
    psin = b"PSIN" + struct.pack(">I", 8 + len(stats)) + stats

    pmap_entries = struct.pack(">4I", gta5save.STAT_STRUCTURE, 8, 0, len(stats))
    pmap_size = 16 + len(pmap_entries)
    pmap = struct.pack(">4sIIHH", b"PMAP", pmap_size, 1, 1, 0x7070) + pmap_entries

    schema = (
        (3742647683, 5, 0, 0, 0),
        (3021077118, 5, 0, 4, 0),
    )
    sch_entries = struct.pack(">II", gta5save.STAT_STRUCTURE, 20)
    sch_struct = struct.pack(">III", 2, 8, 0)       # 2 fields, 8-byte structure, unknown 0
    for name_hash, typ, subtype, offset, ref in schema:
        sch_struct += struct.pack(">IBBHI", name_hash, typ, subtype, offset, ref)
    sch_body = struct.pack(">I", 1) + sch_entries + sch_struct
    psch = struct.pack(">4sI", b"PSCH", 8 + len(sch_body)) + sch_body

    psig = b"PSIG" + struct.pack(">I", 8)

    end = len(psin) + len(pmap) + len(psch) + len(psig)
    record = bytearray(b"CHKS" + struct.pack(">IIII", 0x14, end + 0x14, 0, 0x7A707070))
    plain = bytearray(psin + pmap + psch + psig + record)
    while len(plain) % 16:
        plain.append(0x70)
    struct.pack_into(">I", plain, end + 8, end + 0x14)
    gta5save.rehash_chks(plain)
    return bytes(plain)


def _synthetic_header(title="Casing the Jewel Store (9.4%)"):
    header = bytearray(gta5save.XBOX_SAVE_HEADER_SIZE)
    struct.pack_into("<I", header, 0, gta5save.XBOX_SAVE_HEADER_VERSION)
    enc = title.encode("utf-16-le")
    header[gta5save.XBOX_TITLE_OFFSET:gta5save.XBOX_TITLE_OFFSET + len(enc)] = enc
    return bytes(header)


def test_gta5_identity_constants():
    assert common.GTA5_TITLE_ID == "1778348973"
    assert int(common.GTA5_TITLE_ID) == 0x69FF73AD
    assert common.GTA5_SCID == "00000000-0000-0000-0000-000069ff73ad"
    assert common.GTA5_PFN == "RockstarGamesInc.GrandTheftAutoV_k2ss7vbb13xte"
    t = common.gta5_target("1")
    assert common.require_gta5(t) is t
    t["scid"] = "0f490100-d7d7-4615-9c6a-e1d82340236c"
    try:
        common.require_gta5(t)
    except common.ToolError:
        pass
    else:
        raise AssertionError("RDR2 SCID should be refused")


def test_build_save_header_chain():
    data = b"encrypted atom bytes" * 9
    header = gta5save.build_save_header(_synthetic_header(), data)
    assert gta5save.verify_save_header(header, data)
    parsed = gta5save.parse_save_header(header)
    assert parsed["version"] == 1
    assert parsed["data_size"] == len(data)
    assert parsed["data_hash"] == gta5save.je_hash(data, 0)
    assert parsed["title"] == "Casing the Jewel Store (9.4%)"
    assert parsed["chain_ok"]
    new_data = data + b"!"
    rebuilt = gta5save.build_save_header(header, new_data)
    assert gta5save.verify_save_header(rebuilt, new_data)
    assert not gta5save.verify_save_header(rebuilt, data)
    tampered = bytearray(rebuilt)
    tampered[0x30] ^= 1
    assert not gta5save.verify_save_header(bytes(tampered), new_data)


def test_synthetic_save_inspect_edit_encrypt_roundtrip():
    plain = _synthetic_plain()
    info = gta5save.inspect_bytes(plain)
    assert info["status"] == "plaintext" and info["checksum_ok"]
    assert info["characters"]["Michael"]["cash"] == 1000
    assert info["characters"]["Trevor"]["cash"] == 1002

    enc = gta5save.encrypt_body(plain)
    info2 = gta5save.inspect_bytes(enc)
    assert info2["status"] == "encrypted" and info2["checksum_ok"]

    save, was_encrypted = gta5save.Gta5Save.from_atom(enc)
    assert was_encrypted
    assert save.set_cash("Michael", gta5save.CASH_MAX) == 1000
    assert save.set_skill("Franklin", "stamina", 100) == 10
    new_enc = save.finalize_encrypted()
    assert len(new_enc) == len(enc)
    save2, _ = gta5save.Gta5Save.from_atom(new_enc)
    assert save2.checksum_ok
    assert save2.characters["Michael"]["cash"] == gta5save.CASH_MAX
    assert save2.characters["Franklin"]["skills"]["stamina"]["value"] == 100
    assert save2.characters["Trevor"]["cash"] == 1002
    header = gta5save.build_save_header(_synthetic_header(), new_enc)
    assert gta5save.verify_save_header(header, new_enc)


def test_edit_bounds_and_max_all():
    save, _ = gta5save.Gta5Save.from_atom(_synthetic_plain())
    for bad in (-1, gta5save.CASH_MAX + 1):
        try:
            save.set_cash("Michael", bad)
        except gta5save.SaveFormatError:
            pass
        else:
            raise AssertionError("out-of-range cash accepted")
    for bad in (-1, 101):
        try:
            save.set_skill("Michael", "stamina", bad)
        except gta5save.SaveFormatError:
            pass
        else:
            raise AssertionError("out-of-range skill accepted")
    changes = []
    for name in gta5save.CHARACTERS:
        changes.extend(save.max_character(name))
    assert len(changes) == 3 * 9
    assert all(save.characters[n]["cash"] == gta5save.CASH_MAX for n in gta5save.CHARACTERS)
    assert all(sk["value"] == 100 for n in gta5save.CHARACTERS
               for sk in save.characters[n]["skills"].values())


def test_rehashed_payload_verifies_and_tamper_fails():
    raw = bytearray(_synthetic_plain())
    ok, stored, calc = gta5save.verify_chks(bytes(raw))
    assert ok and stored == calc
    at, _s, _c, _e = gta5save.chks_view(bytes(raw))
    raw[at + 12] ^= 0xFF
    ok, _stored, _calc = gta5save.verify_chks(bytes(raw))
    assert not ok
    gta5save.rehash_chks(raw)
    ok, _stored, _calc = gta5save.verify_chks(bytes(raw))
    assert ok


def test_check_cloud_data_atom_rejects_plaintext_and_bad_chks():
    plain = _synthetic_plain()
    try:
        gta5save.check_cloud_data_atom(plain)
    except gta5save.SaveFormatError:
        pass
    else:
        raise AssertionError("plaintext cloud atom accepted")
    enc = bytearray(gta5save.encrypt_body(plain))
    enc[0] ^= 1
    try:
        gta5save.check_cloud_data_atom(bytes(enc))
    except gta5save.SaveFormatError:
        pass
    else:
        raise AssertionError("corrupted encrypted atom accepted")


class _Resp:
    def __init__(self, manifest):
        self.content = json.dumps(manifest).encode()
        self.headers = {"etag": '"test-etag"'}


class _FakeStorage:
    def __init__(self, data, header):
        self.blobs = {
            "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA": data,
            "BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB": header,
        }
        self.manifest_data = {"atoms": {
            "Save Game Data": "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA,binary",
            "Save Game Header": "BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB,binary",
        }}
        self.lock_ext = None

    def list_containers(self):
        return ([{"fileName": "SGTA50015,savedgame", "displayName": "Autosave",
                  "clientFileTime": "2026-11-19T03:57:54"}], [])

    def manifest(self, filename):
        return copy.deepcopy(self.manifest_data), _Resp(self.manifest_data)

    def download(self, atom):
        return self.blobs[atom.split(",")[0]]

    def upload_atom(self, atom, data, progress):
        self.blobs[atom] = data
        progress("CommitAtom", atom)

    def update(self, container, intended, etag):
        self.manifest_data = copy.deepcopy(intended)

    def release_leftover(self):
        return None

    def acquire_lock(self):
        self.lock_ext = "test"

    def release_lock(self, uploaded=False):
        self.lock_ext = None


def test_upload_rebuilds_companion_header(tmp_path):
    old_data = gta5save.encrypt_body(_synthetic_plain())
    old_header = gta5save.build_save_header(_synthetic_header("Old save"), old_data)
    save, _ = gta5save.Gta5Save.from_atom(old_data)
    save.set_cash("Michael", 777)
    new_data = save.finalize_encrypted()
    fake = _FakeStorage(old_data, old_header)
    session = SimpleNamespace(storage=fake, data_dir=tmp_path)

    logs = []
    res = cli.upload_atom(session, "SGTA50015,savedgame", "Save Game Data", new_data, log=logs.append)

    assert res["headerAtom"] == "Save Game Header"
    data_atom = fake.manifest_data["atoms"]["Save Game Data"].split(",")[0]
    header_atom = fake.manifest_data["atoms"]["Save Game Header"].split(",")[0]
    assert data_atom != "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA"
    assert header_atom != "BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB"
    assert fake.download(data_atom) == new_data
    new_header = fake.download(header_atom)
    assert gta5save.verify_save_header(new_header, new_data)
    assert gta5save.parse_save_header(new_header)["title"] == "Old save"
    assert (Path(res["backup"]) / "old_atom.bin").read_bytes() == old_data
    assert (Path(res["backup"]) / "old_header.bin").read_bytes() == old_header
    assert any("Save Game Header" in line for line in logs)


def test_restore_backup_uses_saved_header(tmp_path, monkeypatch):
    old_data = gta5save.encrypt_body(_synthetic_plain())
    header = gta5save.build_save_header(_synthetic_header(), old_data)
    folder = tmp_path / "backups" / "20261224-000000-deadbeef"
    folder.mkdir(parents=True)
    (folder / "old_atom.bin").write_bytes(old_data)
    (folder / "old_header.bin").write_bytes(header)
    (folder / "upload.txt").write_text("SGTA50015,savedgame\nSave Game Data\n", encoding="utf-8")

    recorded = {}

    def fake_upload(s, container, atom, data, *, log=print, header_template=None):
        recorded.update(container=container, atom=atom, data=data, header=header_template)
        return {"fileName": container, "atom": atom, "bytes": len(data), "backup": "x"}

    monkeypatch.setattr(cli, "upload_atom", fake_upload)
    res = cli.restore_backup(None, folder, log=lambda *_: None)
    assert recorded["container"] == "SGTA50015,savedgame"
    assert recorded["atom"] == "Save Game Data"
    assert recorded["data"] == old_data
    assert recorded["header"] == header
    assert res["restoredFrom"] == str(folder)

    listed = cli.list_backups(tmp_path)
    assert any(b["name"] == folder.name and b["hasHeader"] for b in listed)


def test_cli_edit_max_all_encrypt(tmp_path):
    src = tmp_path / "data.bin"
    out = tmp_path / "mod.bin"
    src.write_bytes(gta5save.encrypt_body(_synthetic_plain()))
    rc = cli.main(["--data-dir", str(tmp_path / "app"), "edit", str(src), "-o", str(out),
                   "--max-all", "--encrypt"])
    assert rc == 0
    save, encrypted = gta5save.Gta5Save.from_atom(out.read_bytes())
    assert encrypted and save.checksum_ok
    assert save.characters["Trevor"]["cash"] == gta5save.CASH_MAX
    assert save.characters["Michael"]["skills"]["driving"]["value"] == 100
