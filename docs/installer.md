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

Besides the installer fields, the branding file may carry what the setup page applies on the first start:

| Field | Meaning |
| --- | --- |
| `primary_color`, `accent_color` | Hex colours (`#RRGGBB`) for the firm's theme. |
| `portal_name` | Name shown on the client portal. |
| `email_sender_name` | Sender name on outgoing email. |
| `hide_powered_by` | `true` hides the "Powered by" line. |
| `letterhead` | `{firm_name, address_lines[], phone, email, website}` used on every PDF. `firm_name` is also the suggested firm name in the live edition. |
| `logo` | Path to a PNG or SVG logo, relative to the branding file. `build.ps1` copies it next to the bundled `firm.json`. |
| `timezone` | IANA time zone suggested for the live edition's firm (for example `America/Chicago`). |

`build.ps1` copies the whole file into the frozen app as `branding\firm.json`, and the launcher passes its path to the setup routes in `AEGIS_BRANDING_FILE`. A bad value in these fields never stops the setup: the page shows a warning and the technician can fix the branding later.

## First start

On the first start the launcher creates a one-time setup token, keeps it in `config.json` as `setup_token`, and opens `http://127.0.0.1:<port>/setup/#<token>` instead of the app. The implementer does this once:

1. **Live edition only: the firm.** Enter the firm name (suggested from the branding file) and the time zone. No demo data is created. The demo edition uses its existing demo firm and skips this step.
2. **The technician account.** Enter a username, a display name and the passphrase twice. The passphrase must be at least 14 characters long and mix at least two kinds of characters.
3. **The authenticator.** The page shows the authenticator secret and the `otpauth://` link once. Add it to an authenticator app now: it will not be shown again. Type the 6-digit code the app shows to prove it works, then choose "Open <app name>" (the technician console at `/tech/`, or the app itself in the demo edition).

Setup applies the branding file as the installer, writes `setup_done` in the data folder and signs the technician in. The setup routes (`/api/setup/state`, `/api/setup/complete`) answer 404 `SETUP_NOT_AVAILABLE` when the token is wrong or missing, when setup is already done (any ACTIVE technician account exists) and for any address other than `127.0.0.1` or `::1`. The token is never logged. If the browser is closed before the end, start the app again: the launcher opens the same setup page until it is complete, then removes `setup_token`.

## Where data lives

`%LOCALAPPDATA%\<short_name>\`: `pgdata` (the database), `logs`, `config.json` (generated database password and secret key). It is separate from the program folder, so upgrades and reinstalls keep it.

## Back up

Close the app, then copy the whole `%LOCALAPPDATA%\<short_name>` folder. To restore, close the app and copy it back.

## Uninstall

Use Windows Settings > Apps. The uninstaller asks "Also delete my data"; answer No (the default) to keep the data folder, Yes to remove it. Silent uninstalls keep the data unless `/DELETEDATA=1` is passed.

## Troubleshooting

- **PostgreSQL could not start: "Access is denied."** pg_ctl drops administrator rights before it starts postgres, so the data folder must be writable by your own user account, not only by Administrators. The launcher grants your user full control of the data folder (`icacls <folder> /grant "<DOMAIN>\<USER>:(OI)(CI)F" /T /Q`) each time it starts; if that failed (see the warning in the launcher output), run the same command yourself, or move the folder (`AEGIS_DESKTOP_DATA_DIR`) under `%LOCALAPPDATA%`.

## Known limits

- The installer is unsigned, so Windows SmartScreen may warn.
- 64-bit Windows only.
