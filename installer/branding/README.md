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

Do not put secrets in these files; they are committed.
