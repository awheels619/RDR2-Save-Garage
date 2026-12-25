"""Command line for RDR2 Save Garage (Xbox).

  python -m rdr2_garage signin
  python -m rdr2_garage list
  python -m rdr2_garage download --out saves [--name SRDR]
  python -m rdr2_garage inspect SRDR30000 --platform XBOX
  python -m rdr2_garage decrypt SRDR30000 -o SRDR30000.dec --platform XBOX
  python -m rdr2_garage encrypt SRDR30000.dec -o SRDR30000.mod --platform XBOX
  python -m rdr2_garage rehash SRDR30000.dec [-o OUT]
  python -m rdr2_garage upload --container NAME --atom NAME --file EDITED
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import rdr2save, savegame
from .xbox_cloud import native_bridge, storage, transport
from .xbox_cloud.common import ToolError, canonical, now, rdr2_target, sha


def scripts_dir() -> Path:
    """Broker PowerShell scripts: loose package dir, or PyInstaller's bundle."""
    roots = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        roots.append(Path(sys._MEIPASS) / "rdr2_garage")
        roots.append(Path(sys._MEIPASS))
    roots.append(Path(__file__).resolve().parent)
    for root in roots:
        candidate = root / "xbox_cloud" / "windows"
        if candidate.is_dir():
            return candidate
    return roots[-1] / "xbox_cloud" / "windows"


SCRIPTS = scripts_dir()


def default_data_dir() -> Path:
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return Path(base) / 'RDR2SaveGarage'


def safe_name(name: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('._')
    return cleaned[:80] or 'unnamed'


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
                                       lock_file=self.data_dir / 'locks.json')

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
        _print_json({'xuid': s.identity.xuid,
                     'gamertag': s.broker.state.get('gamertag'),
                     'scid': s.target['scid'], 'pfn': s.target['pfn'],
                     'title_id': s.target['title_id']})
    finally:
        s.close()
    return 0


def recency_key(container):
    """Sort key for the cloud list: Xbox's clientFileTime (ISO 8601, newest first)."""
    raw = str(container.get('clientFileTime') or '')
    return raw.replace(' ', 'T')


CASH_MAX_CENTS = 99_999_999_999


def identity_from_atom(data: bytes):
    """Identity (last mission, honor, cash) of an encrypted or plaintext Xbox save atom."""
    try:
        payload, _encrypted = load_payload(data, 'XBOX')
        return savegame.save_identity(payload)
    except Exception:
        return None


def collect_cloud(s: Session, substring: str | None = None):
    """List containers + manifests/atoms, newest clientFileTime first.

    SRDR containers also get an `identity` (last mission, honor, cash) so the
    save can be named by its last mission, and a `label` string.
    """
    containers, pages = s.storage.list_containers()
    containers = sorted(containers, key=recency_key, reverse=True)
    entries = []
    for c in containers:
        filename = c.get('fileName')
        if substring and substring.lower() not in str(filename).lower():
            continue
        manifest, resp = s.storage.manifest(filename)
        etag = resp.headers.get('etag') or c.get('etag')
        atoms = storage.atoms_of(manifest)
        entry = {'container': c, 'etag': etag, 'manifest': manifest, 'atoms': atoms,
                 'identity': None, 'label': None}
        data_atom = next((a for a in atoms if a['name'] == 'Save Game Data'), None)
        if data_atom is not None and str(filename).upper().startswith('SRDR'):
            try:
                ident = identity_from_atom(s.storage.download(data_atom['atom']))
                entry['identity'] = ident
                entry['label'] = savegame.save_label(ident)
            except Exception:
                pass
        entries.append(entry)
    return containers, entries


def load_payload(raw: bytes, platform: str = 'XBOX'):
    """Decrypted save payload (header stripped) and whether it was encrypted."""
    plat = rdr2save._platform(platform)
    plain = rdr2save.looks_plaintext(raw, platform)
    payload = raw if plain else rdr2save.decrypt_file(raw, platform)
    return payload[plat.header_size:], not plain


def describe_save(payload: bytes) -> dict:
    """Everything the info command shows about one decrypted payload."""
    out = savegame.save_identity(payload)
    try:
        s = savegame.Save(payload)
        missions = []
        for m in s.missions():
            info = savegame.mission_by_hash(m['hash'])
            missions.append({'code': info[0] if info else '%08X' % m['hash'],
                             'title': info[1] if info else 'Unknown mission (%08X)' % m['hash'],
                             'kind': info[2] if info else None,
                             'medal': m['medal'],
                             'medal_name': savegame.MEDAL_NAMES.get(m['medal'], str(m['medal'])),
                             'timestamp': m['timestamp']})
        out['missions_detail'] = missions
        out['bad_checksums'] = s.bad_checksums()
        out['honor_limit'] = s.honor_limit()
    except savegame.SaveDataError as exc:
        out['error'] = str(exc)
    out['label'] = savegame.save_label(out)
    out['cash_dollars'] = None if out.get('cash') is None else str(Decimal(out['cash']) / 100)
    return out


def cmd_hash(args):
    for word in args.words:
        print('%08X  %s' % (savegame.joaat(word), word))
    return 0


def cmd_inventory(args):
    raw = Path(args.file).read_bytes()
    payload, _encrypted = load_payload(raw, args.platform)
    s = savegame.Save(payload)
    stacks = s.inventory()
    for stack in sorted(stacks, key=lambda i: (i['slot'], i['hash'])):
        if args.filter:
            needle = args.filter.lower().strip()
            if not (needle == '%08x' % stack['hash'] or needle == str(stack['id'])):
                continue
        print('slot=%08X item=%08X id=%d qty=%d offset=%d' % (
            stack['slot'], stack['hash'], stack['id'], stack['quantity'], stack['offset']))
    return 0


def _parse_dollars(text) -> int:
    try:
        value = Decimal(str(text).replace('$', '').replace(',', '').strip())
    except InvalidOperation:
        raise ToolError('cash amount is not a number: %r' % text)
    cents = int(value * 100)
    if cents < 0 or cents > CASH_MAX_CENTS:
        raise ToolError('cash must be $0 through $999,999,999.99')
    return cents


MEDAL_INPUT = {'none': 2, 'no medal': 2, 'no_medal': 2, 'completed': 2, 'bronze': 3,
               'silver': 4, 'gold': 5, '2': 2, '3': 3, '4': 4, '5': 5}


def _parse_u32(text: str) -> int:
    raw = str(text).strip().lower()
    try:
        if raw.startswith('0x'):
            value = int(raw, 16)
        elif len(raw) == 8 and all(c in '0123456789abcdef' for c in raw):
            value = int(raw, 16)
        else:
            value = int(raw, 10)
    except ValueError:
        raise ToolError('not a hash: %r (use 0x7C407083 or 2084597891)' % text)
    if not 0 <= value <= 0xFFFFFFFF:
        raise ToolError('hash out of 32-bit range: %r' % text)
    return value


def apply_edits(payload: bytes, *, cash=None, honor=None, medals=None,
                items=None, max_arthur: bool = False, max_horse: bool = False,
                max_honor: bool = False) -> dict:
    """Apply field edits to a decrypted payload, fix CHKS, return summary + new payload."""
    s = savegame.Save(payload)
    done = {'cash': None, 'honor': None, 'medals': [], 'items': [],
            'max_arthur': None, 'max_horse': None, 'max_honor': False}
    if max_arthur:
        done['max_arthur'] = s.max_player_attributes()
    if max_horse:
        done['max_horse'] = s.max_horse()
    if max_honor:
        done['max_honor'] = True
        s.max_honor()
    if cash is not None:
        cents = _parse_dollars(cash)
        s.set_cash(cents)
        done['cash'] = str(Decimal(cents) / 100)
    if honor is not None:
        s.set_honor(int(honor))
        done['honor'] = int(honor)
    for spec in items or []:
        if '=' not in spec:
            raise ToolError('--item expects HASH=QTY, e.g. 0x7C407083=5')
        item_text, qty_text = spec.split('=', 1)
        try:
            quantity = int(qty_text.strip(), 0)
        except ValueError:
            raise ToolError('item quantity is not a number: %r' % qty_text)
        done['items'].append(s.set_item_quantity(_parse_u32(item_text), quantity))
    for spec in medals or []:
        if '=' not in spec:
            raise ToolError('--medal expects CODE=medal, e.g. WNT1=gold')
        code, medal_text = spec.split('=', 1)
        medal_key = medal_text.strip().lower()
        if medal_key not in MEDAL_INPUT:
            raise ToolError('medal must be none, bronze, silver or gold')
        medal = MEDAL_INPUT[medal_key]
        target_hash = savegame.joaat(code.strip())
        found = [m for m in s.missions() if m['hash'] == target_hash]
        if not found:
            raise ToolError('mission %s is not completed in this save' % code)
        for m in found:
            s.set_medal(m, medal)
        done['medals'].append({'code': code, 'medal': medal})
    s.update_checksums()
    done['bad_checksums'] = s.bad_checksums()
    done['payload'] = s.payload()
    return done


def cmd_list(args):
    s = Session(args.data_dir)
    try:
        _, entries = collect_cloud(s, args.name)
        if args.json:
            _print_json([{'fileName': e['container'].get('fileName'),
                          'label': e.get('label'),
                          'displayName': e['container'].get('displayName'),
                          'clientFileTime': e['container'].get('clientFileTime'),
                          'etag': e['etag'],
                          'identity': e.get('identity'),
                          'atoms': [{'name': a['name'], 'atom': a['atom'], 'size': a.get('size')} for a in e['atoms']]}
                         for e in entries])
            return 0
        if not entries:
            print('no containers' + (' matching ' + args.name if args.name else ''))
            return 0
        for i, e in enumerate(entries):
            c = e['container']
            print('[%d] %s  -  %s' % (i, c.get('fileName'), e.get('label') or 'not a story save'))
            print('      modified %s, size %s' % (c.get('clientFileTime') or '?', c.get('size', '?')))
            for a in e['atoms']:
                print('      atom %-24s %10s bytes  %s' % (a['name'], a.get('size', '?'), a['atom']))
    finally:
        s.close()
    return 0


def cmd_download(args):
    s = Session(args.data_dir)
    try:
        out = Path(args.out).resolve()
        out.mkdir(parents=True, exist_ok=True)
        _, entries = collect_cloud(s, args.name)
        if not entries:
            print('no containers matched')
            return 1
        summary = {'created_utc': now(), 'target': s.target, 'containers': []}
        for e in entries:
            c = e['container']
            filename = c.get('fileName')
            cdir = out / safe_name(filename)
            cdir.mkdir(parents=True, exist_ok=True)
            (cdir / 'manifest.json').write_text(json.dumps(e['manifest'], indent=2), encoding='utf-8')
            rec = {'fileName': filename, 'displayName': c.get('displayName'), 'etag': e['etag'], 'atoms': []}
            print('container %s' % filename)
            for atom in e['atoms']:
                data = s.storage.download(atom['atom'])
                if 'size' in atom and atom['size'] != len(data):
                    raise ToolError('Atom download size differs from manifest: %s/%s' % (filename, atom['name']))
                path = cdir / (safe_name(atom['name']) + '.bin')
                path.write_bytes(data)
                info = rdr2save.inspect_bytes(data, 'XBOX')
                arec = {'name': atom['name'], 'atom': atom['atom'], 'size': len(data),
                        'sha256': sha(data), 'path': str(path.relative_to(out)),
                        'inspect': info}
                rec['atoms'].append(arec)
                print('  %-20s %8d bytes  sha256=%s  %s' % (
                    atom['name'], len(data), sha(data)[:16],
                    _describe_inspect(info)))
            summary['containers'].append(rec)
        (out / 'download.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        print('wrote', out / 'download.json')
    finally:
        s.close()
    return 0


def _describe_inspect(info):
    if info.get('status') == 'unreadable':
        return 'unknown bytes (%s)' % info.get('error', '')
    text = 'AES-256-ECB encrypted' if info['status'] == 'encrypted' else 'plaintext'
    text += ', container=%s' % info.get('container')
    if info.get('chunks'):
        text += ', chunks=%d' % len(info['chunks'])
    if info.get('chks'):
        ok = sum(1 for c in info['chks'] if c['valid'])
        text += ', CHKS %d/%d valid' % (ok, len(info['chks']))
    return text


def _load_input(path):
    return Path(path).read_bytes()


def cmd_inspect(args):
    raw = _load_input(args.file)
    platforms = [args.platform] if args.platform != 'AUTO' else ['PC', 'PS4', 'XBOX']
    reports = [rdr2save.inspect_bytes(raw, p) for p in platforms]
    _print_json(reports[0] if len(reports) == 1 else reports)
    return 0


def cmd_decrypt(args):
    raw = _load_input(args.file)
    if rdr2save.looks_plaintext(raw, args.platform):
        raise ToolError('Input already looks decrypted for platform %s' % args.platform)
    out = rdr2save.decrypt_file(raw, args.platform)
    Path(args.output).write_bytes(out)
    print('decrypted %s -> %s (%d bytes)' % (args.file, args.output, len(out)))
    return 0


def cmd_encrypt(args):
    raw = _load_input(args.file)
    out = rdr2save.encrypt_file(raw, args.platform)
    Path(args.output).write_bytes(out)
    print('encrypted %s -> %s (%d bytes)' % (args.file, args.output, len(out)))
    return 0


def cmd_rehash(args):
    raw = bytearray(_load_input(args.file))
    seed = int(args.seed, 16) if args.seed else rdr2save.CHKS_SEED
    valid, orig, calc = rdr2save.verify_chks(bytes(raw), seed)
    if valid:
        print('CHKS already valid (seed 0x%08X, hash 0x%08X)' % (seed, orig))
    else:
        _, _, stored_len, _, new_hash = rdr2save._chks_view(bytes(raw), seed)
        stored_len, new_hash = rdr2save.rehash_chks(raw, seed)
        print('rehashed seed 0x%08X: 0x%08X -> 0x%08X (len %d)' % (seed, orig, new_hash, stored_len))
    target = args.output or args.file
    Path(target).write_bytes(bytes(raw))
    print('wrote', target)
    return 0


def upload_atom(s, container_query, atom_name, new_data, *, log=print, header_template: bytes | None = None):
    """Replace one atom's content in an RDR2 Connected Storage container.

    When replacing "Save Game Data", the companion "Save Game Header" atom is
    rebuilt from the new encrypted data (size, Jenkins hash and chained hash)
    and uploaded with it. The game rejects the save as damaged if that header
    still describes the old data.

    Backs up the old atom(s) + manifest first, locks the save, re-reads and
    verifies the cloud copies after writing. Shared by the CLI and the GUI.
    """
    if not new_data or len(new_data) > storage_limit():
        raise ToolError('upload file is empty or too large')
    containers, _ = s.storage.list_containers()
    matches = [c for c in containers if c.get('fileName') == container_query]
    if not matches:
        matches = [c for c in containers if container_query.lower() in str(c.get('fileName', '')).lower()]
    if len(matches) != 1:
        raise ToolError('container %r matched %d containers; pass an exact fileName' % (container_query, len(matches)))
    container = matches[0]
    filename = container['fileName']
    manifest, resp = s.storage.manifest(filename)
    etag = resp.headers.get('etag') or container.get('etag')
    atoms = storage.atoms_of(manifest)
    atom = next((a for a in atoms if a['name'] == atom_name), None)
    if atom is None:
        raise ToolError('atom %r not found in %s' % (atom_name, filename))
    if not str(filename).lower().endswith(',savedgame'):
        raise ToolError('container fileName %r is not a savedGame container; upload protocol unknown' % filename)

    companion = None
    companion_data = None
    old_header = None
    if atom_name == 'Save Game Data':
        companion = next((a for a in atoms if a['name'] == 'Save Game Header'), None)
        if companion is not None:
            old_header = s.storage.download(companion['atom'])
            if header_template is not None:
                if len(header_template) != rdr2save.XBOX_SAVE_HEADER_SIZE:
                    raise ToolError('restore header is %d bytes, expected %d' % (
                        len(header_template), rdr2save.XBOX_SAVE_HEADER_SIZE))
                template = header_template
            else:
                if len(old_header) != rdr2save.XBOX_SAVE_HEADER_SIZE:
                    raise ToolError('Save Game Header is %d bytes, expected %d' % (
                        len(old_header), rdr2save.XBOX_SAVE_HEADER_SIZE))
                template = old_header
            companion_data = rdr2save.build_save_header(template, new_data)
            if not rdr2save.verify_save_header(companion_data, new_data):
                raise ToolError('rebuilt Save Game Header failed verification')

    stamp = time.strftime('%Y%m%d-%H%M%S')
    backup_dir = s.data_dir / 'backups' / (stamp + '-' + uuid.uuid4().hex[:8])
    backup_dir.mkdir(parents=True, exist_ok=True)
    (backup_dir / 'manifest.json').write_bytes(resp.content)
    old_atom = s.storage.download(atom['atom'])
    (backup_dir / 'old_atom.bin').write_bytes(old_atom)
    if companion is not None and companion_data is not None and old_header is not None:
        (backup_dir / 'old_header.bin').write_bytes(old_header)
    (backup_dir / 'upload.txt').write_text('%s\n%s\n' % (filename, atom_name), encoding='utf-8')
    log('backup: %s' % backup_dir)

    uploads = [(atom, new_data, str(uuid.uuid4()).upper())]
    if companion is not None and companion_data is not None:
        uploads.append((companion, companion_data, str(uuid.uuid4()).upper()))

    locked = updated = update_attempted = False
    try:
        leftover = s.storage.release_leftover()
        if leftover:
            log('released leftover lock: %s' % leftover)
        s.storage.acquire_lock()
        locked = True
        current, cresp = s.storage.manifest(filename)
        cur_etag = cresp.headers.get('etag') or etag
        if canonical(current) != canonical(manifest) or (etag and cur_etag != etag):
            raise ToolError('cloud save changed since it was read; nothing written')
        replacements = {}
        for target_atom, content, new_id in uploads:
            s.storage.upload_atom(new_id, content, lambda stage, atom=None, **kw: log('  stage %s %s' % (stage, atom or '')))
            replacements[target_atom['name']] = {'atom': new_id + ',binary', 'size': len(content)}
        intended = storage.rebuild_manifest(current, replacements)
        again, aresp = s.storage.manifest(filename)
        if canonical(again) != canonical(current) or (aresp.headers.get('etag') and aresp.headers['etag'] != cur_etag):
            raise ToolError('cloud changed while uploading; index not updated')
        update_attempted = True
        s.storage.update(container, intended, cur_etag)
        updated = True
        returned, _ = s.storage.manifest(filename)
        if storage.reference_fingerprint(returned) != storage.reference_fingerprint(intended):
            raise ToolError('cloud manifest verification failed after update')
        for target_atom, content, _new_id in uploads:
            readback = s.storage.download(returned_atom(returned, target_atom['name']))
            if len(readback) != len(content) or hashlib.sha256(readback).digest() != hashlib.sha256(content).digest():
                raise ToolError('cloud readback differs from uploaded %s' % target_atom['name'])
        log('upload verified: %s / %s%s' % (
            filename, atom['name'], ' (+ Save Game Header)' if companion is not None else ''))
    finally:
        if locked or getattr(s.storage, 'lock_ext', None):
            try:
                s.storage.release_lock(uploaded=updated or update_attempted)
            except Exception as exc:
                log('warning: lock release failed: %s' % exc)
    out = {'fileName': filename, 'atom': atom_name, 'backup': str(backup_dir), 'bytes': len(new_data)}
    if companion is not None:
        out['headerAtom'] = 'Save Game Header'
        out['headerBytes'] = len(companion_data)
    return out

def list_backups(data_dir: Path) -> list[dict]:
    """Upload backups, newest first. Each has fileName, atom, dir, bytes, hasHeader."""
    root = Path(data_dir) / 'backups'
    out = []
    if not root.is_dir():
        return out
    for folder in sorted((d for d in root.iterdir() if d.is_dir()), reverse=True):
        atom_file = folder / 'old_atom.bin'
        if not atom_file.is_file():
            continue
        upload_txt = folder / 'upload.txt'
        lines = upload_txt.read_text(encoding='utf-8', errors='replace').splitlines() if upload_txt.is_file() else []
        out.append({'name': folder.name, 'dir': str(folder),
                    'fileName': lines[0] if lines else None,
                    'atom': lines[1] if len(lines) > 1 else 'Save Game Data',
                    'bytes': atom_file.stat().st_size,
                    'hasHeader': (folder / 'old_header.bin').is_file()})
    return out


def restore_backup(s, backup_dir, container: str | None = None, *, log=print):
    """Upload a backed-up atom (and its header) back to the cloud via upload_atom."""
    folder = Path(backup_dir)
    atom_file = folder / 'old_atom.bin'
    if not atom_file.is_file():
        raise ToolError('backup has no old_atom.bin: %s' % folder)
    data = atom_file.read_bytes()
    upload_txt = folder / 'upload.txt'
    lines = upload_txt.read_text(encoding='utf-8', errors='replace').splitlines() if upload_txt.is_file() else []
    target = container or (lines[0] if lines else None)
    if not target:
        raise ToolError('backup has no container name; pass --container')
    atom = lines[1] if len(lines) > 1 else 'Save Game Data'
    header = None
    header_file = folder / 'old_header.bin'
    if atom == 'Save Game Data' and header_file.is_file():
        header = header_file.read_bytes()
        if not rdr2save.verify_save_header(header, data):
            raise ToolError('backup header does not match backup data')
    log('restoring %s / %s from %s' % (target, atom, folder.name))
    res = upload_atom(s, target, atom, data, log=log, header_template=header)
    res['restoredFrom'] = str(folder)
    return res


def cmd_backups(args):
    backups = list_backups(args.data_dir)
    if args.json:
        _print_json(backups)
        return 0
    if not backups:
        print('no backups in', args.data_dir / 'backups')
        return 0
    for b in backups:
        print('%s  %s / %s  %d bytes  header=%s' % (
            b['name'], b['fileName'], b['atom'], b['bytes'], 'yes' if b['hasHeader'] else 'no'))
    return 0


def cmd_restore(args):
    backups = list_backups(args.data_dir)
    chosen = None
    if args.backup:
        staged = Path(args.backup)
        if staged.is_dir() and (staged / 'old_atom.bin').is_file():
            chosen = str(staged)
        else:
            match = [b for b in backups if b['name'] == args.backup]
            if not match:
                raise ToolError('backup not found: %s' % args.backup)
            chosen = match[0]['dir']
    else:
        if not backups:
            raise ToolError('no backups to restore')
        chosen = backups[0]['dir']
    s = Session(args.data_dir)
    try:
        res = restore_backup(s, chosen, args.container, log=print)
        _print_json({k: v for k, v in res.items() if k != 'data'})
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


def returned_atom(manifest, name):
    for a in storage.atoms_of(manifest):
        if a['name'] == name:
            return a['atom']
    raise ToolError('atom %r missing after update' % name)


def storage_limit():
    return 32 * 1024 * 1024


def cmd_info(args):
    raw = Path(args.file).read_bytes()
    payload, encrypted = load_payload(raw, args.platform)
    out = describe_save(payload)
    out['encrypted_input'] = encrypted
    _print_json(out)
    return 0


def cmd_edit(args):
    raw = Path(args.file).read_bytes()
    payload, encrypted = load_payload(raw, args.platform)
    res = apply_edits(payload, cash=args.cash, honor=args.honor, medals=args.medal,
                      items=args.item, max_arthur=args.max_arthur,
                      max_horse=args.max_horse, max_honor=args.max_honor)
    new_payload = res.pop('payload')
    if args.encrypt:
        out_bytes = rdr2save.encrypt_file(new_payload, args.platform)
    else:
        out_bytes = new_payload
    Path(args.output).write_bytes(out_bytes)
    res['output'] = args.output
    res['encrypted_output'] = bool(args.encrypt)
    res['bytes'] = len(out_bytes)
    _print_json(res)
    return 0


def cmd_doctor(_args):
    import platform
    from . import __version__
    files = ['launch_xbox_app_broker.ps1', 'native_storage_broker.ps1']
    _print_json({'version': __version__, 'python': platform.python_version(),
                 'frozen': bool(getattr(sys, 'frozen', False)),
                 'scripts_dir': str(SCRIPTS),
                 'scripts': {f: (SCRIPTS / f).is_file() for f in files},
                 'data_dir': str(default_data_dir())})
    return 0 if all((SCRIPTS / f).is_file() for f in files) else 1


def cmd_edit_help(_args):
    print('editing story fields (money, honor, inventory) is the next layer; '
          'use decrypt/inspect to read the payload first')
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog='rdr2-save-garage', description='RDR2 Xbox cloud save reader/editor')
    p.add_argument('--data-dir', type=Path, default=default_data_dir())
    sub = p.add_subparsers(dest='cmd', required=True)

    sub.add_parser('signin', help='sign in through the Xbox app and print the account').set_defaults(fn=cmd_signin)
    sub.add_parser('doctor', help='check bundled broker scripts and paths').set_defaults(fn=cmd_doctor)

    sp = sub.add_parser('list', help='list RDR2 cloud containers and their atoms')
    sp.add_argument('--name', help='filter container fileName substring')
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(fn=cmd_list)

    sp = sub.add_parser('download', help='download RDR2 cloud saves to a folder')
    sp.add_argument('--out', required=True)
    sp.add_argument('--name', help='filter container fileName substring')
    sp.set_defaults(fn=cmd_download)

    sp = sub.add_parser('inspect', help='inspect a local save blob')
    sp.add_argument('file')
    sp.add_argument('-p', '--platform', default='XBOX', choices=['PC', 'PS4', 'XBOX', 'AUTO'])
    sp.set_defaults(fn=cmd_inspect)

    sp = sub.add_parser('info', help='read story fields: last mission, honor, cash, missions')
    sp.add_argument('file')
    sp.add_argument('-p', '--platform', default='XBOX', choices=['PC', 'PS4', 'XBOX'])
    sp.set_defaults(fn=cmd_info)

    sp = sub.add_parser('hash', help='compute joaat hashes for item/stat names')
    sp.add_argument('words', nargs='+')
    sp.set_defaults(fn=cmd_hash)

    sp = sub.add_parser('inventory', help='list inventory stacks with item hashes and quantities')
    sp.add_argument('file')
    sp.add_argument('-p', '--platform', default='XBOX', choices=['XBOX', 'PC', 'PS4'])
    sp.add_argument('--filter', help='only one item hash or string id')
    sp.set_defaults(fn=cmd_inventory)

    sp = sub.add_parser('edit', help='edit cash, honor, inventory, stats, horses and mission medals, fixing CHKS')
    sp.add_argument('file')
    sp.add_argument('-o', '--output', required=True)
    sp.add_argument('-p', '--platform', default='XBOX', choices=['PC', 'PS4', 'XBOX'])
    sp.add_argument('--cash', help='dollars, e.g. 5000 or 1234.50')
    sp.add_argument('--honor', type=int, help='honor value, e.g. -320..320')
    sp.add_argument('--medal', action='append', metavar='CODE=MEDAL',
                    help='mission code and none/bronze/silver/gold, e.g. WNT1=gold')
    sp.add_argument('--item', action='append', metavar='HASH=QTY',
                    help='set an existing inventory stack quantity, e.g. 0x7C407083=5')
    sp.add_argument('--max-arthur', action='store_true',
                    help='max Health/Stamina/Dead Eye ranks, points and cores')
    sp.add_argument('--max-horse', action='store_true',
                    help='max bonding, bond XP and cores for every owned horse')
    sp.add_argument('--max-honor', action='store_true',
                    help='unlock wide honor range and set honor to +320')
    sp.add_argument('--encrypt', action='store_true', help='write an Xbox-encrypted atom')
    sp.set_defaults(fn=cmd_edit)

    sp = sub.add_parser('decrypt', help='decrypt a save blob')
    sp.add_argument('file')
    sp.add_argument('-o', '--output', required=True)
    sp.add_argument('-p', '--platform', default='XBOX', choices=['PC', 'PS4', 'XBOX'])
    sp.set_defaults(fn=cmd_decrypt)

    sp = sub.add_parser('encrypt', help='encrypt a decrypted save')
    sp.add_argument('file')
    sp.add_argument('-o', '--output', required=True)
    sp.add_argument('-p', '--platform', default='XBOX', choices=['PC', 'PS4', 'XBOX'])
    sp.set_defaults(fn=cmd_encrypt)

    sp = sub.add_parser('rehash', help='recalculate the trailing CHKS hash of a decrypted save')
    sp.add_argument('file')
    sp.add_argument('-o', '--output')
    sp.add_argument('--seed', help='hex seed override, e.g. 0x3FAC7125')
    sp.set_defaults(fn=cmd_rehash)

    sp = sub.add_parser('backups', help='list local upload backups, newest first')
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(fn=cmd_backups)

    sp = sub.add_parser('restore', help='restore a local upload backup to Xbox cloud storage')
    sp.add_argument('backup', nargs='?', help='backup folder name or path (default: newest)')
    sp.add_argument('--container', help='override the container fileName from upload.txt')
    sp.set_defaults(fn=cmd_restore)

    sp = sub.add_parser('upload', help='replace one atom of a cloud container (dangerous, backs up first)')
    sp.add_argument('--container', required=True, help='exact container fileName (or unique substring)')
    sp.add_argument('--atom', required=True, help='atom name inside the container')
    sp.add_argument('--file', required=True, help='new file contents for that atom')
    sp.set_defaults(fn=cmd_upload)

    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (ToolError, rdr2save.SaveFormatError) as exc:
        print('error:', exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(main())
