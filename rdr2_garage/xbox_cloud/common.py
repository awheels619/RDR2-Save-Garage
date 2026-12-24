# Copyright (C) 2026 LotteWS. GNU GPL v3; see LICENSE.
# Adapted for Red Dead Redemption 2 (Xbox One / Xbox Series).
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


class ToolError(RuntimeError):
    pass


class LinkLost(ToolError):
    """The pipe to the native broker (the Xbox app's sign-in on this PC) failed. `sent` is False when the
    request never reached the broker (writing it failed: the broker had already stopped), True when it may have (the
    answer never came back). `kind` names what failed (exception class, errno), never a message or an address."""
    def __init__(self, kind, sent):
        super().__init__('Native broker disconnected; inspect the upload journal before retrying')
        self.kind, self.sent = kind, sent


# Red Dead Redemption 2 on Xbox One / Xbox Series.
# TitleId / SCID / PFN from the Xbox title catalog (jnetu/XboxAllTitle).
RDR2_TITLE_ID = '591405932'                                         # 0x2340236C
RDR2_SCID = '0f490100-d7d7-4615-9c6a-e1d82340236c'
RDR2_NAME = 'Red Dead Redemption 2'
RDR2_PFN = 'RockstarGamesInc.SnickersFullGame_k2ss7vbb13xte'


def require_rdr2(target):
    """Refuse any target that isn't RDR2's own title and service configuration."""
    if (str(target.get('title_id', '')) != RDR2_TITLE_ID
            or str(target.get('scid', '')).lower() != RDR2_SCID):
        raise ToolError('xbox_game_missing')
    if str(target.get('pfn', '')) != RDR2_PFN:
        raise ToolError('xbox_game_missing')
    return target


def rdr2_target(xuid=''):
    """The RDR2 Xbox cloud target metadata."""
    return {'name': RDR2_NAME, 'title_id': RDR2_TITLE_ID, 'scid': RDR2_SCID,
            'pfn': RDR2_PFN, 'xuid': xuid}


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def atomic_replace(source, target):
    # Defender/indexers can briefly open the destination without FILE_SHARE_DELETE.
    # Keep the complete old file in place and retry only the atomic rename.
    for attempt in range(8):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.02 * 2 ** attempt)


def write_json(path, data, *, exclusive=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode()
    if exclusive:
        with path.open("xb") as f:
            f.write(raw)
        return
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("xb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        atomic_replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def safe_file(root, relative):
    root = Path(root).resolve()
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root) or candidate == root:
        raise ToolError("File path escapes artifact directory")
    return candidate


def target_metadata(raw):
    title = raw.get("raw_titlehub_entry") or raw

    def field(*keys):
        for item in (raw, title):
            if not isinstance(item, dict):
                continue
            for key in keys:
                if item.get(key) is not None:
                    return str(item[key])
        return ""

    result = {"name": field("name"), "title_id": field("title_id", "titleId"),
              "scid": field("scid", "service_config_id", "serviceConfigId"),
              "pfn": field("pfn", "packageFamilyName"), "xuid": field("xuid")}
    try:
        result["scid"] = str(uuid.UUID(result["scid"]))
    except ValueError as exc:
        raise ToolError("A real SCID UUID is required in title_metadata.json") from exc
    if not re.fullmatch(r"[A-Za-z0-9.\-]+_[A-Za-z0-9]+", result["pfn"]):
        raise ToolError("Missing or invalid PFN; import real title metadata")
    if not result["title_id"].isdigit():
        raise ToolError("A decimal Xbox Title ID is required")
    if not result['name'].strip():
        raise ToolError('A game name is required')
    if result["xuid"] and not result["xuid"].isdigit():
        raise ToolError("Invalid XUID")
    result["raw_titlehub_entry"] = title
    return result
