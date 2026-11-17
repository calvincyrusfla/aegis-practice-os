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

Optional fields (applied by the first-run setup page; omit any you do not need):

| Field | Meaning |
| --- | --- |
| `primary_color` | Main brand colour as `#RRGGBB`, e.g. `#0F1E36`. |
| `accent_color` | Accent colour as `#RRGGBB`, e.g. `#C8A464`. |
| `portal_name` | Name shown on the client portal, e.g. `Client Portal`. |
| `email_sender_name` | Sender name on outgoing email. |
| `hide_powered_by` | `true` hides the "powered by" mention; default `false`. |
| `letterhead` | Object for invoices and letters: `firm_name`, `address_lines` (list of strings), `phone`, `email`, `website`. |
| `logo` | Path to a PNG or SVG, relative to the repository root. `build.ps1` copies it next to the bundled `firm.json` and rewrites this field to the file name; the build fails if the file is missing. Omit for no logo. |
| `timezone` | IANA time zone, e.g. `America/New_York`. |

`build.ps1` copies the whole file to `installer\branding\_bundle\firm.json` (generated, do not edit); the installed app reads it as `branding\firm.json`.

Do not put secrets in these files; they are committed.
