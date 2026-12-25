"""Command line for GTA V Save Garage (Xbox Series X|S).

  python -m gta5_garage signin
  python -m gta5_garage list
  python -m gta5_garage download --out saves
  python -m gta5_garage info SGTA50015.bin
  python -m gta5_garage edit SGTA50015.bin -o SGTA50015.mod --max-all --encrypt
  python -m gta5_garage upload --container SGTA50015,savedgame --atom "Save Game Data" --file SGTA50015.mod
  python -m gta5_garage restore --latest
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

from . import __version__, gta5save
from .xbox_cloud import native_bridge, storage, transport
from .xbox_cloud.common import ToolError, canonical, gta5_target, sha


def scripts_dir() -> Path:
    """Broker PowerShell scripts: loose package dir, or PyInstaller's bundle."""
    roots = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        roots.append(Path(sys._MEIPASS) / "gta5_garage")
        roots.append(Path(sys._MEIPASS))
    roots.append(Path(__file__).resolve().parent)
    for root in roots:
        candidate = root / "xbox_cloud" / "windows"
        if candidate.is_dir():
            return candidate
    return roots[-1] / "xbox_cloud" / "windows"


SCRIPTS = scripts_dir()


def default_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / "GTA5SaveGarage"


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return cleaned[:80] or "unnamed"


class Session:
    """Native Xbox app broker + transport + Connected Storage client."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.broker = native_bridge.start(None, data_dir=self.data_dir, scripts_dir=SCRIPTS)
        self.identity = native_bridge.NativeIdentity(self.broker)
        self.transport = transport.Transport(self.broker)
        self.target = self.broker.target
        self.storage = storage.Storage(self.transport, self.identity, self.target,
                                       lock_file=self.data_dir / "locks.json")

    def close(self):
        try:
            self.transport.close()
        finally:
            self.broker.close()


def _print_json(data):
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_signin(args):
    s = Session(args.data_dir)
    try:
        _print_json({"xuid": s.identity.xuid,
                     "gamertag": s.broker.state.get("gamertag"),
                     "scid": s.target["scid"], "pfn": s.target["pfn"],
                     "title_id": s.target["title_id"]})
    finally:
        s.close()
    return 0


def recency_key(container):
    raw = str(container.get("clientFileTime") or "")
    return raw.replace(" ", "T")


def is_story_container(name) -> bool:
    return str(name or "").upper().startswith("SGTA5")


def identity_from_header(header_bytes: bytes):
    try:
        info = gta5save.parse_save_header(header_bytes)
        return {"title": info["title"], "data_size": info["data_size"],
                "data_hash": info["data_hash"], "chain_ok": info["chain_ok"]}
    except Exception:
        return None


def collect_cloud(s: Session, substring: str | None = None):
    """List containers + manifests/atoms, newest clientFileTime first."""
    containers, _pages = s.storage.list_containers()
    containers = sorted(containers, key=recency_key, reverse=True)
    entries = []
    for c in containers:
        filename = c.get("fileName")
        if substring and substring.lower() not in str(filename).lower():
            continue
        manifest, resp = s.storage.manifest(filename)
        etag = resp.headers.get("etag") or c.get("etag")
        atoms = storage.atoms_of(manifest)
        entry = {"container": c, "etag": etag, "manifest": manifest, "atoms": atoms,
                 "identity": None, "label": None}
        header_atom = next((a for a in atoms if a["name"] == "Save Game Header"), None)
        if is_story_container(filename) and header_atom is not None:
            try:
                ident = identity_from_header(s.storage.download(header_atom["atom"]))
                entry["identity"] = ident
                entry["label"] = ident.get("title") if ident else None
            except Exception:
                pass
        entries.append(entry)
    return containers, entries


def describe_save(save: gta5save.Gta5Save) -> dict:
    out = save.summary()
    for name, c in out["characters"].items():
        if c["cash"] is not None:
            c["cash_formatted"] = gta5save.format_money(c["cash"])
    return out


def _load_input(path):
    return Path(path).read_bytes()


def cmd_doctor(_args):
    import platform
    files = ["launch_xbox_app_broker.ps1", "native_storage_broker.ps1"]
    _print_json({"version": __version__, "python": platform.python_version(),
                 "frozen": bool(getattr(sys, "frozen", False)),
                 "scripts_dir": str(SCRIPTS),
                 "scripts": {f: (SCRIPTS / f).is_file() for f in files},
                 "data_dir": str(default_data_dir())})
    return 0 if all((SCRIPTS / f).is_file() for f in files) else 1


def cmd_list(args):
    s = Session(args.data_dir)
    try:
        _, entries = collect_cloud(s, args.name)
        if args.json:
            _print_json([{"fileName": e["container"].get("fileName"),
                          "label": e.get("label"),
                          "displayName": e["container"].get("displayName"),
                          "clientFileTime": e["container"].get("clientFileTime"),
                          "etag": e.get("etag"),
                          "identity": e.get("identity"),
                          "atoms": [{"name": a["name"], "atom": a["atom"]} for a in e["atoms"]]}
                         for e in entries])
            return 0
        if not entries:
            print("no containers" + (" matching " + args.name if args.name else ""))
            return 0
        for i, e in enumerate(entries):
            c = e["container"]
            print("[%d] %s  -  %s" % (i, c.get("fileName"), e.get("label") or c.get("displayName") or "not a story save"))
            print("      modified %s" % (c.get("clientFileTime") or "?"))
            for a in e["atoms"]:
                print("      atom %-20s %s" % (a["name"], a.get("atom")))
    finally:
        s.close()
    return 0


def cmd_download(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    s = Session(args.data_dir)
    try:
        _, entries = collect_cloud(s, args.name)
        if args.story_only:
            entries = [e for e in entries if is_story_container(e["container"].get("fileName"))]
        summary = {"title": s.target.get("name"), "xuid": s.identity.xuid, "containers": []}
        for e in entries:
            c = e["container"]
            filename = c.get("fileName")
            d = out / safe_name(str(filename))
            d.mkdir(parents=True, exist_ok=True)
            (d / "manifest.json").write_bytes(e["manifest_bytes"] if "manifest_bytes" in e else
                                              json.dumps(e["manifest"], indent=2).encode("utf-8"))
            rec = {"fileName": filename, "label": e.get("label"),
                   "displayName": c.get("displayName"), "atoms": []}
            for atom in e["atoms"]:
                data = s.storage.download(atom["atom"])
                atom_name = safe_name(atom["name"]) + ".bin"
                (d / atom_name).write_bytes(data)
                info = gta5save.inspect_bytes(data) if atom["name"] in ("Save Game Data", "Save Game Header") else None
                rec["atoms"].append({"name": atom["name"], "file": atom_name,
                                     "bytes": len(data), "sha256": sha(data), "inspect": info})
                print("  %-20s %8d bytes  sha256=%s" % (atom["name"], len(data), sha(data)[:16]))
            summary["containers"].append(rec)
        (out / "download.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print("wrote", out / "download.json")
    finally:
        s.close()
    return 0


def cmd_inspect(args):
    _print_json(gta5save.inspect_bytes(_load_input(args.file)))
    return 0


def cmd_info(args):
    raw = _load_input(args.file)
    if len(raw) == gta5save.XBOX_SAVE_HEADER_SIZE:
        _print_json(gta5save.inspect_header(raw))
        return 0
    save, encrypted = gta5save.Gta5Save.from_atom(raw)
    out = describe_save(save)
    out["encrypted_input"] = encrypted
    _print_json(out)
    return 0


def cmd_decrypt(args):
    raw = _load_input(args.file)
    if gta5save.looks_plaintext(raw):
        raise ToolError("input is already decrypted PSIN plaintext")
    plain = gta5save.decrypt_body(raw)
    if not gta5save.looks_plaintext(plain):
        raise ToolError("input does not decrypt to a GTA V PSIN save")
    Path(args.output).write_bytes(plain)
    print("decrypted %s -> %s (%d bytes)" % (args.file, args.output, len(plain)))
    return 0


def cmd_encrypt(args):
    raw = _load_input(args.file)
    if not gta5save.looks_plaintext(raw):
        raise ToolError("input is not plaintext PSIN")
    out = gta5save.encrypt_body(raw)
    Path(args.output).write_bytes(out)
    print("encrypted %s -> %s (%d bytes)" % (args.file, args.output, len(out)))
    return 0


def cmd_rehash(args):
    raw = bytearray(_load_input(args.file))
    if not gta5save.looks_plaintext(raw):
        raise ToolError("rehash expects a decrypted PSIN payload")
    valid, orig, calc = gta5save.verify_chks(bytes(raw))
    if valid:
        print("CHKS already valid (hash 0x%08X)" % (orig,))
    else:
        _, _, new_hash = gta5save.rehash_chks(raw)
        print("rehashed: 0x%08X -> 0x%08X" % (orig or 0, new_hash))
    target = args.output or args.file
    Path(target).write_bytes(bytes(raw))
    print("wrote", target)
    return 0


def cmd_hash(args):
    for word in args.words:
        print("%08X  %s" % (gta5save.name_hash(word), word))
    return 0


def apply_cli_edits(save: gta5save.Gta5Save, args):
    changes = []
    characters = []
    if args.character:
        for c in args.character:
            if c == "all":
                characters = [n for n in gta5save.CHARACTERS if save.characters[n]["present"]]
            elif c not in save.characters:
                raise ToolError("unknown character: %s" % c)
            elif c not in characters:
                characters.append(c)
    if args.max_all:
        for name in gta5save.CHARACTERS:
            if save.characters[name]["present"]:
                changes.extend(save.max_character(name))
    for name in args.max_character or []:
        if name == "all":
            for c in gta5save.CHARACTERS:
                if save.characters[c]["present"]:
                    changes.extend(save.max_character(c))
        else:
            changes.extend(save.max_character(name))
    if args.cash is not None:
        if not characters:
            raise ToolError("--cash needs --character (or --character all)")
        value = int(args.cash)
        for name in characters:
            if not save.characters[name]["present"]:
                continue
            old = save.set_cash(name, value)
            changes.append({"character": name, "field": "cash", "old": old, "new": value})
    for spec in args.skill or []:
        if "=" not in spec:
            raise ToolError("--skill expects SKILL=VALUE, e.g. stamina=100")
        skill, raw_value = spec.split("=", 1)
        skill = skill.strip().lower()
        if skill not in {k for k, _l, _s in gta5save.SKILLS}:
            raise ToolError("unknown skill: %s" % skill)
        if not characters:
            raise ToolError("--skill needs --character (or --character all)")
        value = int(raw_value)
        for name in characters:
            if not save.characters[name]["present"]:
                continue
            old = save.set_skill(name, skill, value)
            changes.append({"character": name, "field": skill, "old": old, "new": value})
    return changes


def cmd_edit(args):
    raw = _load_input(args.file)
    save, encrypted = gta5save.Gta5Save.from_atom(raw)
    changes = apply_cli_edits(save, args)
    if args.encrypt:
        out_bytes = save.finalize_encrypted()
    else:
        out_bytes = save.finalize_plain()
    Path(args.output).write_bytes(out_bytes)
    _print_json({"input": args.file, "output": args.output, "encrypted_input": encrypted,
                 "encrypted_output": bool(args.encrypt), "bytes": len(out_bytes),
                 "changes": changes, "chks_hash": "0x%08X" % save.chks_stored})
    return 0


def upload_atom(s, container_query, atom_name, new_data, *, log=print, header_template: bytes | None = None):
    """Replace one atom in a GTA V Connected Storage container, rebuilding the header.

    For "Save Game Data" the new atom must be valid encrypted GTA V save data with
    a correct CHKS record. The companion Save Game Header (272 bytes) is rebuilt
    from its title with the new size, data hash and v1 chain, then uploaded too.
    Old atom(s) and manifest are backed up first; cloud readback is verified.
    """
    if not new_data or len(new_data) > storage_limit():
        raise ToolError("upload file is empty or too large")
    containers, _ = s.storage.list_containers()
    matches = [c for c in containers if c.get("fileName") == container_query]
    if not matches:
        matches = [c for c in containers if container_query.lower() in str(c.get("fileName", "")).lower()]
    if len(matches) != 1:
        raise ToolError("container %r matched %d containers; pass an exact fileName" % (container_query, len(matches)))
    container = matches[0]
    filename = container["fileName"]
    if not is_story_container(filename):
        raise ToolError("only SGTA5 story save containers can be edited: %s" % filename)
    if not str(filename).lower().endswith(",savedgame"):
        raise ToolError("container is not a savedgame container: %s" % filename)
    manifest, resp = s.storage.manifest(filename)
    etag = resp.headers.get("etag") or container.get("etag")
    atoms = storage.atoms_of(manifest)
    atom = next((a for a in atoms if a["name"] == atom_name), None)
    if atom is None:
        raise ToolError("atom %r not found in %s" % (atom_name, filename))

    companion = None
    companion_data = None
    old_header = None
    if atom_name == "Save Game Data":
        checked = gta5save.check_cloud_data_atom(new_data)
        if not any(c["present"] for c in checked.characters.values()):
            raise ToolError("upload data has no GTA V character statistics")
        companion = next((a for a in atoms if a["name"] == "Save Game Header"), None)
        if companion is not None:
            old_header = s.storage.download(companion["atom"])
            if header_template is not None:
                if len(header_template) != gta5save.XBOX_SAVE_HEADER_SIZE:
                    raise ToolError("restore header is %d bytes, expected %d" % (
                        len(header_template), gta5save.XBOX_SAVE_HEADER_SIZE))
                template = header_template
            else:
                if len(old_header) != gta5save.XBOX_SAVE_HEADER_SIZE:
                    raise ToolError("Save Game Header is %d bytes, expected %d" % (
                        len(old_header), gta5save.XBOX_SAVE_HEADER_SIZE))
                template = old_header
            companion_data = gta5save.build_save_header(template, new_data)
            if not gta5save.verify_save_header(companion_data, new_data):
                raise ToolError("rebuilt Save Game Header failed verification")
    elif atom_name == "Save Game Header":
        if len(new_data) != gta5save.XBOX_SAVE_HEADER_SIZE:
            raise ToolError("Save Game Header must be %d bytes" % gta5save.XBOX_SAVE_HEADER_SIZE)
        data_atom = next((a for a in atoms if a["name"] == "Save Game Data"), None)
        if data_atom is None:
            raise ToolError("Save Game Data atom missing")
        current = s.storage.download(data_atom["atom"])
        if not gta5save.verify_save_header(new_data, current):
            raise ToolError("new header does not match the current Save Game Data atom")
    else:
        raise ToolError("only Save Game Data and Save Game Header are uploadable")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = s.data_dir / "backups" / (stamp + "-" + uuid.uuid4().hex[:8])
    backup_dir.mkdir(parents=True, exist_ok=True)
    (backup_dir / "manifest.json").write_bytes(resp.content)
    old_atom = s.storage.download(atom["atom"])
    (backup_dir / "old_atom.bin").write_bytes(old_atom)
    if companion is not None and companion_data is not None and old_header is not None:
        (backup_dir / "old_header.bin").write_bytes(old_header)
    (backup_dir / "upload.txt").write_text("%s\n%s\n" % (filename, atom_name), encoding="utf-8")
    log("backup: %s" % backup_dir)

    uploads = [(atom, new_data, str(uuid.uuid4()).upper())]
    if companion is not None and companion_data is not None:
        uploads.append((companion, companion_data, str(uuid.uuid4()).upper()))

    locked = updated = update_attempted = False
    try:
        leftover = s.storage.release_leftover()
        if leftover:
            log("released leftover lock: %s" % leftover)
        s.storage.acquire_lock()
        locked = True
        current, cresp = s.storage.manifest(filename)
        cur_etag = cresp.headers.get("etag") or etag
        if canonical(current) != canonical(manifest) or (etag and cur_etag != etag):
            raise ToolError("cloud save changed since it was read; nothing written")
        replacements = {}
        for target_atom, content, new_id in uploads:
            s.storage.upload_atom(new_id, content,
                                  lambda stage, atom=None, **kw: log("  stage %s %s" % (stage, atom or "")))
            replacements[target_atom["name"]] = {"atom": new_id + ",binary", "size": len(content)}
        intended = storage.rebuild_manifest(current, replacements)
        again, aresp = s.storage.manifest(filename)
        if canonical(again) != canonical(current) or (aresp.headers.get("etag") and aresp.headers["etag"] != cur_etag):
            raise ToolError("cloud changed while uploading; index not updated")
        update_attempted = True
        s.storage.update(container, intended, cur_etag)
        updated = True
        returned, _ = s.storage.manifest(filename)
        if storage.reference_fingerprint(returned) != storage.reference_fingerprint(intended):
            raise ToolError("cloud manifest verification failed after update")
        for target_atom, content, _new_id in uploads:
            readback = s.storage.download(returned_atom(returned, target_atom["name"]))
            if len(readback) != len(content) or hashlib.sha256(readback).digest() != hashlib.sha256(content).digest():
                raise ToolError("cloud readback differs from uploaded %s" % target_atom["name"])
        log("upload verified: %s / %s%s" % (
            filename, atom["name"], " (+ Save Game Header)" if companion is not None else ""))
    finally:
        if locked or getattr(s.storage, "lock_ext", None):
            try:
                s.storage.release_lock(uploaded=updated or update_attempted)
            except Exception as exc:
                log("warning: lock release failed: %s" % exc)
    out = {"fileName": filename, "atom": atom_name, "backup": str(backup_dir), "bytes": len(new_data)}
    if companion is not None:
        out["headerAtom"] = "Save Game Header"
        out["headerBytes"] = len(companion_data)
    return out


def returned_atom(manifest, name):
    for a in storage.atoms_of(manifest):
        if a["name"] == name:
            return a["atom"]
    raise ToolError("atom %r missing after update" % name)


def storage_limit():
    return 32 * 1024 * 1024


def list_backups(data_dir: Path) -> list[dict]:
    root = Path(data_dir) / "backups"
    out = []
    if not root.is_dir():
        return out
    for folder in sorted((d for d in root.iterdir() if d.is_dir()), reverse=True):
        atom_file = folder / "old_atom.bin"
        if not atom_file.is_file():
            continue
        upload_txt = folder / "upload.txt"
        lines = upload_txt.read_text(encoding="utf-8", errors="replace").splitlines() if upload_txt.is_file() else []
        out.append({"name": folder.name, "dir": str(folder),
                    "fileName": lines[0] if lines else None,
                    "atom": lines[1] if len(lines) > 1 else "Save Game Data",
                    "bytes": atom_file.stat().st_size,
                    "hasHeader": (folder / "old_header.bin").is_file()})
    return out


def restore_backup(s, backup_dir, container: str | None = None, *, log=print):
    folder = Path(backup_dir)
    atom_file = folder / "old_atom.bin"
    if not atom_file.is_file():
        raise ToolError("backup has no old_atom.bin: %s" % folder)
    data = atom_file.read_bytes()
    upload_txt = folder / "upload.txt"
    lines = upload_txt.read_text(encoding="utf-8", errors="replace").splitlines() if upload_txt.is_file() else []
    target = container or (lines[0] if lines else None)
    if not target:
        raise ToolError("backup has no container name; pass --container")
    atom = lines[1] if len(lines) > 1 else "Save Game Data"
    header = None
    header_file = folder / "old_header.bin"
    if atom == "Save Game Data" and header_file.is_file():
        header = header_file.read_bytes()
        if not gta5save.verify_save_header(header, data):
            raise ToolError("backup header does not match backup data")
    log("restoring %s / %s from %s" % (target, atom, folder.name))
    res = upload_atom(s, target, atom, data, log=log, header_template=header)
    res["restoredFrom"] = str(folder)
    return res


def cmd_backups(args):
    backups = list_backups(args.data_dir)
    if args.json:
        _print_json(backups)
        return 0
    if not backups:
        print("no backups in", args.data_dir / "backups")
        return 0
    for b in backups:
        print("%s  %s / %s  %d bytes  header=%s" % (
            b["name"], b["fileName"], b["atom"], b["bytes"], "yes" if b["hasHeader"] else "no"))
    return 0


def cmd_restore(args):
    backups = list_backups(args.data_dir)
    if args.backup:
        staged = Path(args.backup)
        if staged.is_dir() and (staged / "old_atom.bin").is_file():
            chosen = str(staged)
        else:
            match = [b for b in backups if b["name"] == args.backup]
            if not match:
                raise ToolError("backup not found: %s" % args.backup)
            chosen = match[0]["dir"]
    else:
        if not backups:
            raise ToolError("no backups to restore")
        chosen = backups[0]["dir"]
    s = Session(args.data_dir)
    try:
        res = restore_backup(s, chosen, args.container, log=print)
        _print_json({k: v for k, v in res.items() if k != "data"})
    finally:
        s.close()
    return 0


def cmd_upload(args):
    new_data = Path(args.file).read_bytes()
    s = Session(args.data_dir)
    try:
        upload_atom(s, args.container, args.atom, new_data, log=print)
    finally:
        s.close()
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="gta5-save-garage",
                                description="GTA V Xbox Series X|S cloud save reader/editor")
    p.add_argument("--data-dir", type=Path, default=default_data_dir())
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("signin", help="sign in through the Xbox app and print the account").set_defaults(fn=cmd_signin)
    sub.add_parser("doctor", help="check bundled broker scripts and paths").set_defaults(fn=cmd_doctor)

    sp = sub.add_parser("list", help="list GTA V cloud containers and their atoms")
    sp.add_argument("--name", help="filter container fileName substring")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_list)

    sp = sub.add_parser("download", help="download GTA V cloud containers to a folder")
    sp.add_argument("--out", required=True)
    sp.add_argument("--name", default="SGTA5", help="container fileName substring (default SGTA5 story saves)")
    sp.add_argument("--all", action="store_true", help="include PGTA photos, Profile and MISREP")
    sp.set_defaults(fn=cmd_download)

    sp = sub.add_parser("inspect", help="inspect a local encrypted/plaintext save atom or header")
    sp.add_argument("file")
    sp.set_defaults(fn=cmd_inspect)

    sp = sub.add_parser("info", help="read character names, cash and skills")
    sp.add_argument("file")
    sp.set_defaults(fn=cmd_info)

    sp = sub.add_parser("decrypt", help="decrypt a Save Game Data atom to plaintext")
    sp.add_argument("file")
    sp.add_argument("-o", "--output", required=True)
    sp.set_defaults(fn=cmd_decrypt)

    sp = sub.add_parser("encrypt", help="encrypt a plaintext PSIN payload to a Save Game Data atom")
    sp.add_argument("file")
    sp.add_argument("-o", "--output", required=True)
    sp.set_defaults(fn=cmd_encrypt)

    sp = sub.add_parser("rehash", help="recompute the CHKS record of a plaintext payload")
    sp.add_argument("file")
    sp.add_argument("-o", "--output")
    sp.set_defaults(fn=cmd_rehash)

    sp = sub.add_parser("hash", help="compute GTA V stat name hashes")
    sp.add_argument("words", nargs="+")
    sp.set_defaults(fn=cmd_hash)

    sp = sub.add_parser("edit", help="edit cash/skills and fix CHKS")
    sp.add_argument("file")
    sp.add_argument("-o", "--output", required=True)
    sp.add_argument("--character", action="append",
                    help="Michael, Franklin, Trevor or all (repeatable; required for --cash/--skill)")
    sp.add_argument("--cash", type=int, help="set cash in dollars, 0..2147483647")
    sp.add_argument("--skill", action="append", metavar="SKILL=VALUE",
                    help="set skill 0..100, e.g. stamina=100")
    sp.add_argument("--max-character", action="append", metavar="NAME",
                    help="max cash and skills for NAME (or all)")
    sp.add_argument("--max-all", action="store_true", help="max cash and skills for all present characters")
    sp.add_argument("--encrypt", action="store_true", help="write an encrypted cloud-ready Save Game Data atom")
    sp.set_defaults(fn=cmd_edit)

    sp = sub.add_parser("upload", help="upload an atom to a cloud container with backup/readback")
    sp.add_argument("--container", required=True, help="exact container fileName, e.g. SGTA50015,savedgame")
    sp.add_argument("--atom", required=True, choices=["Save Game Data", "Save Game Header"])
    sp.add_argument("--file", required=True)
    sp.set_defaults(fn=cmd_upload)

    sp = sub.add_parser("backups", help="list upload backups")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_backups)

    sp = sub.add_parser("restore", help="restore a backup to the cloud (latest unless --backup)")
    sp.add_argument("--backup", help="backup folder name/path")
    sp.add_argument("--container", help="override cloud container fileName")
    sp.set_defaults(fn=cmd_restore)

    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "fn", None) is cmd_download:
            args.story_only = not args.all
        return args.fn(args)
    except (ToolError, gta5save.SaveFormatError) as exc:
        print("error:", exc, file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print("error:", exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
