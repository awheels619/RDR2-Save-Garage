import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rdr2_garage.xbox_cloud import common


def test_rdr2_identity_constants():
    assert common.RDR2_TITLE_ID == "591405932"
    assert int(common.RDR2_TITLE_ID) == 0x2340236C
    assert common.RDR2_SCID == "0f490100-d7d7-4615-9c6a-e1d82340236c"
    assert common.RDR2_PFN == "RockstarGamesInc.SnickersFullGame_k2ss7vbb13xte"


def test_rdr2_target_passes_require_rdr2():
    t = common.rdr2_target("2533274800000000")
    assert common.require_rdr2(t) is t
    assert common.require_rdr2(common.target_metadata(common.rdr2_target()))["title_id"] == "591405932"


def test_require_rdr2_refuses_other_title():
    t = common.rdr2_target("1")
    t["scid"] = "00000000-0000-0000-0000-00007952987a"
    try:
        common.require_rdr2(t)
    except common.ToolError:
        pass
    else:
        raise AssertionError("GTA VI SCID should be refused")


def test_cloud_list_sorted_newest_first():
    from rdr2_garage import cli
    items = [{"fileName": "Player,savedgame", "clientFileTime": "2026-12-24T01:54:54.259Z"},
             {"fileName": "ProfileSettings,savedgame", "clientFileTime": "2026-12-24T02:02:09.157Z"},
             {"fileName": "SRDR30015,savedgame", "clientFileTime": "2026-12-24T01:54:54.130Z"}]
    ordered = sorted(items, key=cli.recency_key, reverse=True)
    assert [c["fileName"] for c in ordered] == [
        "ProfileSettings,savedgame", "Player,savedgame", "SRDR30015,savedgame"]
    assert cli.recency_key({"fileName": "x"}) == ""


def test_broker_script_is_rdr2_only():
    ps1 = (Path(__file__).resolve().parents[1] / "rdr2_garage" / "xbox_cloud" / "windows" /
           "native_storage_broker.ps1").read_text(encoding="utf-8")
    low = ps1.lower()
    assert "gta6" not in low and "gta vi" not in low and "7952987a" not in low
    assert "$rdr2scid = '0f490100-d7d7-4615-9c6a-e1d82340236c'" in low
    assert "$rdr2titleid = '591405932'" in low
    assert "if ($scid -ne $rdr2scid)" in low
