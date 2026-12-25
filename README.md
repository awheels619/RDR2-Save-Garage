# GTA V Save Garage (Xbox Series X|S)

**Made by DeepSeek and awheels619.**

A Save Garage-style tool for **Grand Theft Auto V story saves** stored in
Xbox Connected Storage on Xbox Series X|S. Download your cloud saves, pick a
slot, edit cash and the eight skills for Michael, Franklin and Trevor, then
encrypt, rebuild the Xbox header and send it back.

The RDR2 tool remains on `main`; this `gta5` branch adds `gta5_garage/` and
`GTA5SaveGarage.exe` while leaving the RDR2 package untouched.

## GTA V identity (verified live)

| Field | Value |
| --- | --- |
| Title | Grand Theft Auto V (Xbox Series X\|S) |
| TitleId | `1778348973` (`0x69FF73AD`) |
| SCID | `00000000-0000-0000-0000-000069ff73ad` |
| PFN | `RockstarGamesInc.GrandTheftAutoV_k2ss7vbb13xte` |
| Save crypto | AES-256-ECB, Xbox key in `gta5_garage/gta5save.py` |
| Checksum | CHKS record, Jenkins one-at-a-time, signed bytes, seed `0x3FAC7125` |
| Save slots | `SGTA50000`..`SGTA50003`, `SGTA50015` autosave (`SGTA5xxxx,savedgame`) |

Each story container has two atoms:

- **Save Game Data** — encrypted `PSIN`/`PMAP`/`PSCH`/`PSIG` PSO frame followed
  by a `CHKS` record and `0x70` padding.
- **Save Game Header** — 272-byte v1 Xbox header: version, data size, Jenkins
  hash of the encrypted data, a chained hash over version/size/title/data-hash,
  and a 256-byte UTF-16LE save title (last mission + completion + timestamp).

Cash and skill values live in the PSO integer-statistic structure `0x83125968`:
8-byte `(stat name hash, signed int32 value)` pairs. Stat names are
`sp0_*` (Michael), `sp1_*` (Franklin), `sp2_*` (Trevor). Supported skills:
Stamina, Shooting, Strength, Stealth, Flying, Driving, Lung capacity and
Special ability.

## Using the app

1. Run `dist\GTA5SaveGarage.exe` on the PC with the **Xbox app** installed and
   signed in.
2. **Sign in through Xbox app**.
3. **Get saves** — the story slots are listed with their mission title and
   cloud modified time.
4. **Download selected save**.
5. Edit cash (`0`..`2147483647` dollars) and skills (`0`..`100`), or press
   **Max all three characters**.
6. **Apply edits & encrypt** — CHKS is recomputed, the Save Game Data atom is
   encrypted, and the companion Save Game Header is rebuilt and verified.
7. Close GTA V on the Xbox, then **Upload to Xbox**.

Before uploading, the old atom, old header, cloud manifest and upload target
are backed up under
`%LOCALAPPDATA%\GTA5SaveGarage\backups\<timestamp>-<id>\`. After upload both
atoms are read back from Xbox cloud storage and verified byte-for-byte.
**Restore latest backup** on the Get saves page uploads the newest backup
back with its original header.

## Command line

```powershell
python -m gta5_garage signin
python -m gta5_garage list --name SGTA5
python -m gta5_garage download --out saves
python -m gta5_garage info saves\SGTA50015_savedgame\Save_Game_Data.bin
python -m gta5_garage edit saves\SGTA50015_savedgame\Save_Game_Data.bin `
    -o saves\SGTA50015_mod.bin --max-all --encrypt
python -m gta5_garage upload --container "SGTA50015,savedgame" `
    --atom "Save Game Data" --file saves\SGTA50015_mod.bin
python -m gta5_garage backups
python -m gta5_garage restore --latest
```

Offline format tools:

```powershell
python -m gta5_garage inspect FILE            # JSON summary (header, data atom or plaintext)
python -m gta5_garage decrypt FILE -o OUT     # encrypted atom -> plaintext PSIN
python -m gta5_garage encrypt FILE -o OUT     # plaintext PSIN -> encrypted atom
python -m gta5_garage rehash  FILE -o OUT     # recompute CHKS in plaintext
python -m gta5_garage hash sp0_TOTAL_CASH     # stat name hash
```

Targeted edits:

```powershell
# Michael cash to $999,999,999
python -m gta5_garage edit DATA.bin -o MOD.bin --character Michael --cash 999999999 --encrypt

# max Franklin only
python -m gta5_garage edit DATA.bin -o MOD.bin --max-character Franklin --encrypt

# set specific skills for all characters
python -m gta5_garage edit DATA.bin -o MOD.bin --character all --skill stamina=100 --skill shooting=100 --encrypt
```

## Install / build

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install pycryptodome pytest pyinstaller
.venv\Scripts\python -m pytest -q
.\build_exe.bat
```

`build_exe.bat` builds `dist\GTA5SaveGarage.exe` (console subsystem; the
launcher hides the console when opening the GUI with no arguments).

## Safety checks

- Only `SGTA5xxxx,savedgame` containers can be uploaded to; PGTA photo slots,
  Profile and MISREP containers are refused.
- Upload validation requires encrypted `Save Game Data` that decrypts to a
  valid PSO save with a matching CHKS record.
- The PSO statistic structure is only edited when the exact `0x83125968`
  schema `(key hash 0xDF144583 SInt@0, value 0xB411FA7E SInt@4)` is present.
- Edits require a valid source CHKS, unique statistic entries and values within
  bounds. Out-of-range or duplicated entries stay read-only.
- Upload takes the cloud lock, refuses if the manifest changed since download,
  backs up both atoms, updates the companion header, and verifies cloud readback.

## Credits and license

- **Made by DeepSeek and awheels619.**
- Xbox cloud layer adapted from
  [NotHGM/save-garage](https://github.com/NotHGM/save-garage) (GPL-3.0).
- GTA V PC SGTA5 container/AES/CHKS/PSO facts cross-checked against
  [nikankad/GtaVEditor](https://github.com/nikankad/GtaVEditor) (Apache-2.0).
- GTA V statistic structure layout and `sp{0,1,2}_*` names cross-checked
  against [DanCarrillo11/UniversalSaveEditor](https://github.com/DanCarrillo11/UniversalSaveEditor)
  (GPL-3.0-or-later).
- Xbox Series save format and header verified against live saves from the
  account's own GTA V cloud storage.

GPL-3.0. See `LICENSE`, `NOTICE`, and `CREDITS.md`. The untouched RDR2 code
keeps its own credits in those files.
