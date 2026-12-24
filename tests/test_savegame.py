import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rdr2_garage import savegame
from rdr2_garage.missions_data import MISSIONS


def test_joaat_matches_game_codes():
    # Codes verified against the live probe's completed mission records.
    assert savegame.joaat("WNT1") == 0x1CEFB5C
    assert savegame.joaat("WNT2") == 0x977E26BC
    assert savegame.joaat("CAREER_CASH") == 0x620C8405
    assert savegame.joaat("HONOR_CURRENT") == 0x89587B4E
    assert savegame.joaat("CURRENCY_CASH") == 0x7C407083
    assert savegame.joaat("SLOTID_CURRENCY") == 0xCE548CF5
    assert savegame.joaat("WNT1") == savegame.joaat("wnt1")     # game names lowercase


def test_mission_catalog_codes():
    assert MISSIONS["WNT1"][:2] == ("Outlaws from the West", "Story")
    assert MISSIONS["WNT2"][2] == 1
    assert len(MISSIONS) > 250
    for code in ("WNT1", "WNT2", "WNT4", "DST3", "CABR01", "IRBLPM"):
        h = savegame.joaat(code)
        info = savegame.mission_by_hash(h)
        assert info is not None and info[0] == code


def test_save_label_uses_last_mission():
    ident = {"mission_title": "Enter, Pursued by a Memory", "chapter": 1}
    assert savegame.save_label(ident) == "Enter, Pursued by a Memory  \u00b7  Chapter 1: Colter"
    assert "Strangers" in savegame.save_label({"mission_title": "X", "chapter": None})
    assert savegame.save_label({}) == "Empty or unknown story save"


def test_chapter_names():
    assert savegame.chapter_name(1) == "Chapter 1: Colter"
    assert savegame.chapter_name(6) == "Chapter 6: Beaver Hollow"
    assert savegame.chapter_name(8) == "Epilogue 2: Beecher's Hope"
    assert savegame.chapter_name(None) == "Strangers & side missions"


def test_medal_input_mapping():
    from decimal import Decimal
    from rdr2_garage import cli
    assert savegame.MEDAL_NAMES[2] == "completed, no medal"
    assert savegame.MEDAL_VALUES["gold"] == 5
    assert cli.MEDAL_INPUT["none"] == 2
    assert cli.MEDAL_INPUT["gold"] == 5
    assert str(Decimal(12345) / 100) == "123.45"


def test_update_checksums_matches_reference():
    probe = Path(__file__).resolve().parents[1] / "saves" / "probe" / "SRDR30015__Save_Game_Data.bin"
    if not probe.is_file():
        return
    from rdr2_garage import cli, rdr2save
    payload, encrypted = cli.load_payload(probe.read_bytes(), "XBOX")
    assert encrypted
    # reference verifier must accept original
    valid, _, _ = rdr2save.verify_chks(payload)
    assert valid
    # editing + our rehash must produce reference-valid CHKS
    res = cli.apply_edits(payload, cash=None, honor=120, medals=["WNT1=gold"])
    new_payload = res["payload"]
    valid2, _, _ = rdr2save.verify_chks(new_payload)
    assert valid2
    assert savegame.Save(new_payload).bad_checksums() == []
    # rehash-only must be byte-identical (no spurious changes)
    s = savegame.Save(payload)
    s.update_checksums()
    assert s.payload() == payload


def test_probe_save_if_present():
    probe = Path(__file__).resolve().parents[1] / "saves" / "probe" / "SRDR30015__Save_Game_Data.bin"
    if not probe.is_file():
        return
    from rdr2_garage import cli
    payload, encrypted = cli.load_payload(probe.read_bytes(), "XBOX")
    assert encrypted
    info = cli.describe_save(payload)
    assert info["mission_code"] == "WNT2"
    assert "Enter, Pursued by a Memory" in info["label"]
    assert info["bad_checksums"] == []
    assert info["honor"] == 0
    s = savegame.Save(payload)
    s.set_honor(120)
    s.update_checksums()
    s2 = savegame.Save(s.payload())
    assert s2.honor() == 120
    assert s2.bad_checksums() == []
