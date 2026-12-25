import copy
import json
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rdr2_garage import cli, rdr2save


def _synthetic_header():
    header = bytearray(rdr2save.XBOX_SAVE_HEADER_SIZE)
    struct.pack_into("<I", header, 0, rdr2save.XBOX_SAVE_HEADER_VERSION)
    struct.pack_into("<Q", header, 0x10, 1798000000)
    title = "Eastward Bound - Chapter 1: Colter".encode("utf-16-le")
    header[0x18:0x18 + len(title)] = title
    return bytes(header)


def test_build_save_header_for_new_data():
    old_data = b"old encrypted atom" * 8
    old_header = rdr2save.build_save_header(_synthetic_header(), old_data)
    assert rdr2save.verify_save_header(old_header, old_data)

    new_data = b"new encrypted atom" * 8
    new_header = rdr2save.build_save_header(old_header, new_data)
    assert rdr2save.verify_save_header(new_header, new_data)
    assert not rdr2save.verify_save_header(old_header, new_data)

    parsed = rdr2save.parse_save_header(new_header)
    assert parsed["version"] == rdr2save.XBOX_SAVE_HEADER_VERSION
    assert parsed["data_size"] == len(new_data)
    assert parsed["data_hash"] == rdr2save.save_data_hash(new_data)
    assert parsed["time"] == 1798000000
    assert parsed["title"] == "Eastward Bound - Chapter 1: Colter"
    assert parsed["chain_ok"]


def test_tampered_save_header_is_rejected():
    data = b"encrypted atom data"
    header = bytearray(rdr2save.build_save_header(_synthetic_header(), data))
    assert rdr2save.verify_save_header(bytes(header), data)
    header[0x20] ^= 1
    assert not rdr2save.verify_save_header(bytes(header), data)


def test_real_save_header_pairs_rebuild_exactly():
    candidates = [
        Path(__file__).resolve().parents[1] / "saves" / "probe",
        Path.home() / "AppData" / "Local" / "RDR2SaveGarage" / "downloads" / "SRDR30015_savedgame",
        Path.home() / "AppData" / "Local" / "RDR2SaveGarage" / "downloads" / "SRDR30002_savedgame",
        Path.home() / "AppData" / "Local" / "RDR2SaveGarage" / "downloads" / "SRDR30000_savedgame",
    ]
    checked = 0
    for folder in candidates:
        data_files = list(folder.glob("*Save_Game_Data.bin")) + list(folder.glob("Save_Game_Data.bin"))
        header_files = list(folder.glob("*Save_Game_Header.bin")) + list(folder.glob("Save_Game_Header.bin"))
        for data_path in data_files:
            data = data_path.read_bytes()
            for header_path in header_files:
                header = header_path.read_bytes()
                if not rdr2save.verify_save_header(header, data):
                    continue
                assert rdr2save.build_save_header(header, data) == header
                checked += 1
    assert checked > 0, "no local Save Game Data / Header pair was available to verify"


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
        return ([{"fileName": "SRDR30002,savedgame", "displayName": "SRDR30002",
                  "clientFileTime": "2026-12-24T19:56:20"}], [])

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
    old_data = b"old encrypted atom" * 8
    old_header = rdr2save.build_save_header(_synthetic_header(), old_data)
    new_data = b"edited encrypted atom" * 8
    fake = _FakeStorage(old_data, old_header)
    session = SimpleNamespace(storage=fake, data_dir=tmp_path)

    logs = []
    res = cli.upload_atom(session, "SRDR30002,savedgame", "Save Game Data", new_data, log=logs.append)

    assert res["headerAtom"] == "Save Game Header"
    data_atom = fake.manifest_data["atoms"]["Save Game Data"].split(",")[0]
    header_atom = fake.manifest_data["atoms"]["Save Game Header"].split(",")[0]
    assert data_atom != "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA"
    assert header_atom != "BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB"
    assert fake.download(data_atom) == new_data
    new_header = fake.download(header_atom)
    assert rdr2save.verify_save_header(new_header, new_data)
    assert (Path(res["backup"]) / "old_atom.bin").read_bytes() == old_data
    assert (Path(res["backup"]) / "old_header.bin").read_bytes() == old_header
    assert any("Save Game Header" in line for line in logs)


def test_cli_accepts_max_flags():
    args = cli.build_parser().parse_args([
        "edit", "in.bin", "-o", "out.bin", "--max-arthur", "--max-horse", "--max-honor"])
    assert args.max_arthur and args.max_horse and args.max_honor


def test_apply_edits_max_arthur_horse_honor():
    probe = Path(__file__).resolve().parents[1] / "saves" / "probe" / "SRDR30015__Save_Game_Data.bin"
    if not probe.is_file():
        return
    payload, _ = cli.load_payload(probe.read_bytes(), "XBOX")
    res = cli.apply_edits(payload, max_arthur=True, max_horse=True, max_honor=True)
    assert res["max_honor"] is True
    assert set(res["max_arthur"]) >= {"health", "stamina", "dead_eye"}
    assert res["max_horse"]["horses"]
    new_payload = res["payload"]
    from rdr2_garage import savegame
    from rdr2_garage.savegame import joaat
    s = savegame.Save(new_payload)
    assert s.bad_checksums() == []
    assert s.honor() == 320
    for sub in ("HEALTH", "STAMINA", "SPECIAL_ABILITY"):
        assert s.get_stat("RANK", joaat(sub)) == 8
        assert s.get_stat("POINTS", joaat(sub)) == 999999
    assert s.horses()[0]["bond_level"] == 4
    assert [c["value"] for c in s.horses()[0]["cores"]] == [100, 100]


def test_inventory_quantity_edit_and_cash_guard():
    probe = Path(__file__).resolve().parents[1] / "saves" / "probe" / "SRDR30015__Save_Game_Data.bin"
    if not probe.is_file():
        return
    from rdr2_garage import savegame
    payload, _ = cli.load_payload(probe.read_bytes(), "XBOX")
    s = savegame.Save(payload)
    stacks = [i for i in s.inventory() if i["hash"] not in (s.CASH_ITEM,)]
    # pick a stack whose hash+slot is unique
    counts = {}
    for i in stacks:
        counts[(i["hash"], i["slot"])] = counts.get((i["hash"], i["slot"]), 0) + 1
    pick = next(i for i in stacks if counts[(i["hash"], i["slot"])] == 1)
    res = s.set_item_quantity(pick["hash"], 42, pick["slot"])
    assert res["quantity"] == 42
    s.update_checksums()
    s2 = savegame.Save(s.payload())
    match = [i for i in s2.inventory() if i["hash"] == pick["hash"] and i["slot"] == pick["slot"]]
    assert len(match) == 1 and match[0]["quantity"] == 42
    try:
        s2.set_item_quantity(s2.CASH_ITEM, 1)
    except savegame.SaveDataError:
        pass
    else:
        raise AssertionError("cash item must go through set_cash")


def test_restore_backup_uses_saved_header(tmp_path, monkeypatch):
    old_data = b"encrypted original" * 8
    header = rdr2save.build_save_header(_synthetic_header(), old_data)
    folder = tmp_path / "backups" / "20261224-000000-deadbeef"
    folder.mkdir(parents=True)
    (folder / "old_atom.bin").write_bytes(old_data)
    (folder / "old_header.bin").write_bytes(header)
    (folder / "upload.txt").write_text("SRDR30002,savedgame\nSave Game Data\n", encoding="utf-8")

    recorded = {}

    def fake_upload(s, container, atom, data, *, log=print, header_template=None):
        recorded.update(container=container, atom=atom, data=data, header=header_template)
        return {"fileName": container, "atom": atom, "bytes": len(data), "backup": "x"}

    monkeypatch.setattr(cli, "upload_atom", fake_upload)
    res = cli.restore_backup(None, folder, log=lambda *_: None)
    assert recorded["container"] == "SRDR30002,savedgame"
    assert recorded["atom"] == "Save Game Data"
    assert recorded["data"] == old_data
    assert recorded["header"] == header
    assert res["restoredFrom"] == str(folder)

    listed = cli.list_backups(tmp_path)
    assert any(b["name"] == folder.name and b["hasHeader"] for b in listed)
