# Windows installer

One installer per firm, built from the same code with a branding file.

## What the installer does

- Installs per user, with no admin rights, into `%LOCALAPPDATA%\Programs\<short_name>`.
- Installs the app frozen with PyInstaller (one folder) and the PostgreSQL 16 Windows binaries (`bin`, `lib`, `share` only) under `pgsql`.
- Adds a Start menu shortcut and an optional desktop shortcut.
- The shortcut starts the desktop launcher (`aegis.desktop.launcher`), which keeps its data in `%LOCALAPPDATA%\<short_name>\` (`pgdata`, `logs`, `config.json`), starts PostgreSQL and the app on `127.0.0.1` only, and opens the browser.

## Build it locally (Windows)

Prerequisites: Python 3.13 on PATH, [Inno Setup 6](https://jrsoftware.org/isdl.php), internet access.

```powershell
installer\build.ps1 -Branding installer\branding\aegis-demo.json
```

Steps: install `requirements.txt` plus `pyinstaller==6.11.1`; `fetch_postgres.ps1` downloads the pinned PostgreSQL zip from get.enterprisedb.com and checks its SHA-256; `_build_info.json` (short name and edition) is written; PyInstaller runs `installer\aegis.spec`; ISCC compiles `installer\aegis.iss` with the branding passed as `/D` defines. Output: `dist\<short_name>-Setup-<version>.exe`.

The PostgreSQL version and SHA-256 are the two variables at the top of `installer\fetch_postgres.ps1`. If the hash is empty or wrong the script fails and prints the hash of the file it downloaded; verify it against EnterpriseDB's published value before pinning.

### Updating PostgreSQL

Change `$PgVersion` in `installer\fetch_postgres.ps1` and set `$PgSha256` to an empty string. Run the build once: it stops and prints the SHA-256 of the file it downloaded. Copy that hash into `$PgSha256`, after checking it against the checksum EnterpriseDB publishes when one is available.

`installer\aegis.ico` is not committed as a binary. If the file named by the branding `icon` field is missing, `build.ps1` generates a simple multi-size placeholder icon there. To use a real icon, put a multi-size `.ico` at that path.

## Make a firm's branding file

Copy `installer\branding\aegis-demo.json` to `installer\branding\<firm>.json`, change every field, and give it a new `app_id` (`[guid]::NewGuid()`). The fields are described in `installer\branding\README.md`. Keep the `app_id` fixed once released.

## Where data lives

`%LOCALAPPDATA%\<short_name>\`: `pgdata` (the database), `logs`, `config.json` (generated database password and secret key). It is separate from the program folder, so upgrades and reinstalls keep it.

## Back up

Close the app, then copy the whole `%LOCALAPPDATA%\<short_name>` folder. To restore, close the app and copy it back.

## Uninstall

Use Windows Settings > Apps. The uninstaller asks "Also delete my data"; answer No (the default) to keep the data folder, Yes to remove it. Silent uninstalls keep the data unless `/DELETEDATA=1` is passed.

## Troubleshooting

- **PostgreSQL could not start: "Access is denied."** pg_ctl drops administrator rights before it starts postgres, so the data folder must be writable by your own user account, not only by Administrators. The launcher grants your user full control of the data folder (`icacls <folder> /grant "<DOMAIN>\<USER>:(OI)(CI)F" /T /Q`) each time it starts; if that failed (see the warning in the launcher output), run the same command yourself, or move the folder (`AEGIS_DESKTOP_DATA_DIR`) under `%LOCALAPPDATA%`.

## Known limits (until 12b)

- No technician account creation and no branding applied at first run yet; they follow in 12b.
- The installer is unsigned, so Windows SmartScreen may warn.
- 64-bit Windows only.
