# Branding files

One JSON file per firm. Build with `installer\build.ps1 -Branding installer\branding\<firm>.json`.

| Field | Meaning |
| --- | --- |
| `app_name` | Full product name shown in the installer, Start menu and Apps list, e.g. `Aegis Practice OS (Demo)`. |
| `short_name` | Short name with letters, digits, `-` and `_` only. Used for the install folder (`%LOCALAPPDATA%\Programs\<short_name>`), the data folder (`%LOCALAPPDATA%\<short_name>`), the program name and the setup file name. |
| `publisher` | Company name shown as the publisher. |
| `icon` | Path to a multi-size `.ico`, relative to the repository root. If the file does not exist, `build.ps1` generates a simple placeholder icon there. |
| `edition` | `demo` (seeds demo data on first run) or `live`. |
| `app_id` | A fixed GUID for this firm, without braces. Never change it after release: Windows uses it to recognise upgrades. Make one per firm with `[guid]::NewGuid()`. |

Optional fields (used by the first-run setup page and the app's look; leave one out to use the default):

| Field | Meaning |
| --- | --- |
| `primary_color` | Main brand colour as `#RRGGBB`, e.g. `#1E3A5F`. |
| `accent_color` | Accent colour as `#RRGGBB`, e.g. `#C8A464`. |
| `portal_name` | Name shown on the client portal, e.g. `Hale & Whitcombe Client Portal`. |
| `email_sender_name` | Display name on outgoing email. |
| `hide_powered_by` | `true` hides the "powered by" line. |
| `timezone` | IANA time zone of the firm, e.g. `America/New_York`. |
| `email` | The firm's contact email address. |
| `website` | The firm's website address. |
| `letterhead` | Object with `firm_name`, `address_lines` (list of strings), `phone`, `email` and `website`, printed on documents. |
| `logo` | Path to a PNG or SVG logo, relative to this file's folder or the repository root. Omit for no logo. |

`build.ps1` copies the whole file to `installer\branding\_bundle\firm.json`, copies the `logo` file next to it and rewrites `logo` to that file name; the build fails if the logo file is missing. The frozen app carries them as `branding\firm.json`, and the launcher passes that path to the setup page through `AEGIS_BRANDING_FILE`. `_bundle` is generated; do not commit it.

Do not put secrets in these files; they are committed.
