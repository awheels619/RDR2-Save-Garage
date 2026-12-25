# RDR2 Save Garage (Xbox)

**Made by DeepSeek and awheels619.**

A Save Garage-style tool for **Red Dead Redemption 2** story saves stored in
Xbox Connected Storage (Xbox One / Xbox Series cloud saves): download your
saves, pick one (named by its last completed mission and chapter), edit cash,
honor and mission medals, then encrypt and send it back.

Built by adapting the Xbox cloud layer of
[NotHGM/save-garage](https://github.com/NotHGM/save-garage) (GPL-3.0) from
GTA VI to RDR2, and porting the save crypto from
[Dxian998/RDR-Save-Crypto](https://github.com/Dxian998/RDR-Save-Crypto) (MIT).

## RDR2 identity

| Field | Value |
| --- | --- |
| Title | Red Dead Redemption 2 |
| TitleId | `591405932` (`0x2340236C`) |
| SCID | `0f490100-d7d7-4615-9c6a-e1d82340236c` |
| PFN | `RockstarGamesInc.SnickersFullGame_k2ss7vbb13xte` |
| Save crypto | AES-256-ECB, Xbox key in `rdr2_garage/rdr2save.py` |
| Checksum | CHKS trailer, Jenkins one-at-a-time, seed `0x3FAC7125` (2 known seeds accepted) |

## Install

Windows 10/11 with the **Xbox app** installed and signed into the account
that owns the RDR2 saves. Python 3.10+.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install pycryptodome pytest
```

## The exe (`dist\RDR2SaveGarage.exe`)

Double-click it with no arguments to open the window. It runs as a four-step
wizard like Save Garage:

1. **Sign in** — connects through the Xbox app and shows the account/XUID/SCID.
2. **Get saves** — *Download saves from Xbox* pulls every RDR2 cloud save
   into `%LOCALAPPDATA%\RDR2SaveGarage\downloads\`, reads each save and names
   it by its **last completed mission and chapter** (e.g. `Enter, Pursued by a
   Memory · Chapter 1: Colter`) with honor, cash and mission count. Select
   the save to edit (newest first).
3. **Edit** — form for **Cash ($)**, **Honor** (with rank/range note), **one-click
   max checkboxes** for Arthur's Health/Stamina/Dead Eye, horse bonding/cores and
   max honor (+320), plus a table of completed missions where you pick a mission
   and change its medal (none / bronze / silver / gold). *Apply edits* writes the
   decrypted payload, fixes every section's `CHKS` checksum and encrypts the Xbox
   atom (`edited.bin`) next to the download; your original download stays intact.
4. **Send it back** — container, atom and encrypted file are pre-filled from
   the save you edited. Confirm, and the tool backs up the old data, rebuilds the
   companion `Save Game Header`, locks the cloud save, uploads both atoms, updates
   the manifest and re-downloads both to verify.

Passing arguments uses the CLI:

```powershell
.\dist\RDR2SaveGarage.exe doctor
.\dist\RDR2SaveGarage.exe info SRDR30015.bin
.\dist\RDR2SaveGarage.exe edit save.dec -o save.mod.dec --cash 5000 --honor 120 --medal WNT1=gold
.\dist\RDR2SaveGarage.exe edit save.dec -o save.max.dec --max-arthur --max-horse --max-honor --cash 999999.99
.\dist\RDR2SaveGarage.exe inventory SRDR30015.bin --filter 0x7C407083
.\dist\RDR2SaveGarage.exe hash HEALTH STAMINA SPECIAL_ABILITY
.\dist\RDR2SaveGarage.exe edit save.dec -o save.item.dec --item 0x7C407083=5
.\dist\RDR2SaveGarage.exe backups
.\dist\RDR2SaveGarage.exe restore
.\dist\RDR2SaveGarage.exe list
```

### Editable fields (current)

- Cash in cents stored as a 64-bit inventory stack + `CAREER_CASH` stat mirror
  (disabled with a note when the save holds no cash stack yet).
- Honor (`playerRPGData` fields + `HONOR_CURRENT` mirror + high/low water).
- One-click max Arthur: Health / Stamina / Dead Eye rank 8, points 999999, cores
  100, Dead Eye live meter full.
- One-click max horse: every owned horse slot to bonding level 4, bond XP 2000,
  health/stamina cores 100, sprint bonding bonus unlocked.
- One-click max honor: wide honor range feature unlocked, honor set to +320.
- Inventory quantity editor: list stacks (`inventory`) and set an existing stack
  with `--item HASH=QTY` (cash stays on `--cash` so `CAREER_CASH` stays in sync).
- Name hashing: `hash ITEM_NAME` prints the joaat hash used by items/stats.
- Backup browser and one-click restore: `backups` lists local upload backups,
  `restore` sends the newest (or a chosen) backup back to Xbox cloud storage and
  rebuilds/verifies the Save Game Header; the GUI Step 4 has a Restore latest
  backup button.
- GUI "Select all three" button checks Max Arthur, Max horse and Max honor.
- Completed mission medals (none / bronze / silver / gold).
- Mission codes/titles use the game's own mission catalog (257 entries).

Rebuild with `build_exe.bat` (installs pycryptodome + pyinstaller into
`.venv` and bundles the two broker PS1 scripts into one file).

## Cloud commands (RDR2 Connected Storage)

All cloud commands spawn the Xbox app native broker via PowerShell; no
passwords or tokens are read by this process.

```powershell
# who is signed in, which RDR2 ids are used
python -m rdr2_garage signin

# list RDR2 cloud containers and their atoms
python -m rdr2_garage list

# download every atom + manifest to a folder (decrypt-analysis per atom)
python -m rdr2_garage download --out saves

# replace one atom of a container; takes a backup first, locks the save,
# re-reads and verifies after write
python -m rdr2_garage upload --container "<fileName>" --atom "<atom>" --file edited.bin
```

Close RDR2 on the console before uploading. The upload path currently
mirrors Save Garage's `,savedGame` container protocol; the tool tells you
when the cloud gives a different container format instead of guessing.

## Offline commands

```powershell
python -m rdr2_garage inspect  SRDR30000 --platform XBOX
python -m rdr2_garage decrypt  SRDR30000 -o SRDR30000.dec --platform XBOX
python -m rdr2_garage encrypt  SRDR30000.dec -o SRDR30000.mod --platform XBOX
python -m rdr2_garage rehash   SRDR30000.dec -o SRDR30000.dec --seed 0x3FAC7125
```

Platforms: `PC` (0x110 header), `PS4` (0x120 header), `XBOX` (0 header,
whole blob encrypted). `inspect` also accepts `AUTO` to try all three.

## Live-verified shapes (RDR2, Xbox One/Series, Dec 2026)

`list` returned three containers (atoms per container: `Save Game Data`, `Save Game Header`):

| container `fileName` | notes |
| --- | --- |
| `Player,savedgame` | 1292 B + 280 B, plaintext profile blob |
| `ProfileSettings,savedgame` | 2568 B + 280 B, plaintext settings blob |
| `SRDR30015,savedgame` | `Save Game Data` 656,848 B: AES-256-ECB, decrypts to `RSAV` v3, 9 chunks, `CHKS` valid |

The 280-byte `Save Game Header` atoms are plaintext metadata: version 5, encrypted data size, Jenkins hash of the encrypted `Save Game Data` atom, a chained hash over time/title/data hash, save time and UTF-16LE label. They are not encrypted, but the game checks them: whenever `Save Game Data` is uploaded, the uploader rebuilds and uploads `Save Game Header` too and verifies both copies.

## Known failure modes

- Uploading an edited `Save Game Data` atom without rebuilding its companion
  `Save Game Header` left the old data hash in place; the game then reported
  "damaged save". Fixed: `upload_atom` now rebuilds and uploads the header
  atom as well (size, data hash, chained hash), backs up the old header and
  verifies both readbacks.

- Clicking Refresh while a list is still running used to interleave two requests on
  one broker pipe and leave the log at "reading RDR2 cloud containers...".
  Fixed: `NativeBroker` serializes pipe exchanges and the GUI runs one background
  task at a time.

## Layout

- `rdr2_garage/rdr2save.py` - AES-ECB decrypt/encrypt, Jenkins hash, CHKS verify/rehash, RSAV and console chunk parsing, inspection.
- `rdr2_garage/xbox_cloud/` - adapted Save Garage Xbox cloud layer:
  `common.py` (RDR2 constants/guard), `discovery.py` (Title Hub),
  `native_bridge.py` (broker pipe + launcher), `transport.py`
  (`Transport`), `storage.py` (Connected Storage client), `errors.py`,
  `windows/launch_xbox_app_broker.ps1`, `windows/native_storage_broker.ps1`
  (RDR2 SCID/title id guard).
- `rdr2_garage/cli.py` - command line.
- `tests/` - offline tests (crypto round trips, CHKS, RDR2 identity, PS1 guard checks).
- `reference/` - source captures used for research (not installed).
- `FINDINGS.md` - original recon notes.

## Tests

```powershell
.\.venv\Scripts\python -m pytest -q
```

## What is not done yet

- Editing story fields (cash, honor, inventory, missions): the field
  layout/catalogue references are in `reference/RDR2SaveEditor/` and
  `reference/rdr2view/`; the editor layer over the parsed container is the
  next build.
- Live test against a real RDR2 Xbox save (no Xbox-connected account here).
  First run of `list` reveals the actual RDR2 container and atom names.

## License & credits

Made by **DeepSeek** and **awheels619** (GitHub: [Awheels619-hub](https://github.com/Awheels619-hub)).

GPL-3.0 (inherited from save-garage). See `LICENSE`, `NOTICE`, `CREDITS.md`.
The RDR2 crypto module is MIT (Dxian998). Field layout research came from
mustafayurdakul/RDR2SaveEditor and SyDevTeam/rdr2view; `reference/` keeps
those snapshots under their own terms and is not committed to this repo.
`reference/RDR2SaveEditor/` has no license file and is not redistributed.
Mission codes and titles in `missions_data.py` are game data compiled from
the public catalog in that project.
