# RDR2 Xbox Save Garage - recon findings

Goal: a Save Garage style editor for Red Dead Redemption 2 story saves,
working with Xbox (One / Series) cloud saves.

## RDR2 Xbox identity (verified from XboxAllTitle dataset)

| Field | Value |
| --- | --- |
| Title name | Red Dead Redemption 2 |
| TitleId | `591405932` = `0x2340236C` |
| SCID | `0f490100-d7d7-4615-9c6a-e1d82340236c` |
| PFN | `RockstarGamesInc.SnickersFullGame_k2ss7vbb13xte` |
| Devices | XboxOne, XboxSeries |

The SCID is the RDR2 Xbox save-storage service config (console + Play
Anywhere PC). It does not end in the title id, unlike GTA VI's SCID.

## RDR2 save crypto (Dxian998/RDR-Save-Crypto, MIT)

- Xbox One save files are fully AES-256-ECB encrypted, header size 0.
- Key: `66C0D69ECE49CA457622B5858F29ACB03CBFFB0B76143723A1C263A62AE968EC`
- Decrypted payload: `RSAV` chunk table, `CHKS` checksum chunks.
- Checksum: Jenkins one-at-a-time over signed bytes, seed `0x3FA9E745`.
- Parser: `je_hash`, `verify_and_recalc_chks`, `parse_rsav_chunks`,
  `parse_console_blocks` in `rdr-save-crypto/rdr2_crypto.py`.
- Note: X3T's editor lists PC + PS4 (decrypted) only; Xbox One is not in
  the retail editor, so the crypto script is the primary reference.

## Files pulled

### reference/save-garage/ (NotHGM/save-garage, GPL-3.0 + NOTICE)

Xbox cloud path:

- `xbox_cloud/windows/native_storage_broker.ps1` - PowerShell broker.
  Loads `Microsoft.GamePlatform.Services` inside the Xbox app package,
  gets native tokens with `GetTokenAndSignatureAsync`, exposes a named
  pipe. Hardcoded GTA VI restrictions:
  - `$gta6ScidSuffix = '7952987a'`
  - `titleid(2035456122)` lookup
- `xbox_cloud/native_bridge.py` - starts the broker, named pipe protocol,
  ARM64/AMD64 handling, stale session cleanup.
- `xbox_cloud/discovery.py` - `titlehub.xboxlive.com` title history and
  direct `titles/titleid(<id>)` lookup. `GTA6_TITLE_ID` etc. hardcoded.
- `xbox_cloud/transport.py` - HTTPS transport, header building, retries,
  `titlestorage.xboxlive.com` host.
- `xbox_cloud/storage.py` - Connected Storage client:
  `GET .../connectedstorage/users/xuid({xuid})/scids/{scid}` lists
  containers and atom manifests; `GET .../{atom}` downloads atoms;
  locks + `PUT` upload path.
- `xbox_cloud/uploads.py`, `backup.py`, `workspaces.py`, `controller.py` -
  download / edit / upload flow, backups, retention.
- `xboxsave.py` - GTA VI ASAV container parser (not RDR2 format; useful
  only as an example of container code).
- `docs/API.md` - full Save Garage API and Xbox cloud transfer notes.
- `common.py` - GTA VI constants (`GTA6_TITLE_ID`, `GTA6_SCID`,
  `GTA6_PFN`, `GTA6_SCID_SUFFIX`) and `require_gta6` guard.

### reference/rdr-save-crypto/ (Dxian998/RDR-Save-Crypto, MIT)

- `rdr2_crypto.py` - AES-ECB decrypt/encrypt for PC / PS4 / Xbox, CHKS
  recalc, RSAV and console chunk parsing, hash helper.
- `rdr1_crypto.py` - RDR1 reference.

### reference/RDR2SaveEditor/ (mustafayurdakul/RDR2SaveEditor, no license)

C# .NET 8 editor, PC only, no license file - reference only, do not copy
code into a distributed project without permission.

- `src/Rdr2Save.Core/SaveFile.cs` - header 0x110, CHKS seed
  `0x3FAC7125` (!), section table, checksum recalc, title/timestamp.
- `SaveKey.cs` / `KeyFinder.cs` - PC key extraction from `RDR2.exe`.
- `Money.cs`, `Honor.cs`, `Inventory.cs`, `Missions.cs`, `Pso.cs`,
  `ItemCatalog.Data.cs`, `MissionCatalog.Data.cs` - field offsets and
  catalogs for editing story data.
- `src/Rdr2Save.App/` - WPF UI; `Rdr2Save.Cli/Program.cs` - CLI.

Note: the C# editor uses seed `0x3FAC7125`, while RDR-Save-Crypto claims
`0x3FA9E745` for RDR2. Verify against a real decrypted save before
trusting either; bucanero's `rdr2-decrypter` also uses `0x3FAC7125`.

### reference/rdr2view/ (SyDevTeam/rdr2view, GPL-3.0)

Qt/C++ savegame + photo viewer/editor; `SavegameData.cpp`,
`ProfileLoader.cpp`, `ProfileInterface.cpp`, `SavegameWidget.cpp`,
`pcg/` parsers. Reference for field layout and UI flow.

### reference/xbox-cloud-save-downloader/ (ardax12, MIT)

Standalone read-only Connected Storage downloader using OAuth device code
+ proof-of-possession XSTS (no Xbox app necessary for reads), CLI
`xbox-save-harvest`. Good fallback and reference for the raw API:
`storage/connected.py`, `auth/signing.py`, `auth/xbox.py`,
`export/wgs.py`, `export/reconstruct.py`.

## What to change for RDR2

1. Broker script (`native_storage_broker.ps1`):
   - Replace SCID guard with `0f490100-d7d7-4615-9c6a-e1d82340236c`
     (or suffix `0236c` - better: exact full GUID match).
   - Replace `titleid(2035456122)` with `titleid(591405932)`.
   - Everything else (token acquisition, pipe, method allowlist) is
     title-agnostic.
2. `common.py`: `GTA6_*` -> RDR2 constants; drop `require_gta6` or make
   it title-parameterized.
3. `discovery.py`: match on titleId `591405932` / exact SCID instead of
   GTA VI suffix.
4. `xboxsave.py` is GTA VI specific. Replace the container codec with
   RDR2 crypto from `rdr2_crypto.py` (AES-ECB on full blob, `RSAV`
   chunks, `CHKS` recalc, Xbox header size 0).
5. Connected Storage naming for RDR2 containers is unknown until listed
   with a real account. The save editor itself should parse decrypted
   payloads via console chunk parser (`parse_console_blocks`) and
   section map.
6. Upload path needs the game closed on the console and a fresh lock via
   `Connected Storage` (`POST` lock / `PUT` atom / `DELETE` lock) - same
   as `storage.py`.

## Open questions

- Actual RDR2 Xbox Connected Storage container names / atom names.
- Whether RDR2 Xbox saves match the `RSAV` chunk layout after decrypt or
  need console-specific section parsing.
- Correct CHKS seed (`0x3FAC7125` vs `0x3FA9E745`).
