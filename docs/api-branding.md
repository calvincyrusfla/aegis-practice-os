# Branding API

Public routes that give every page the firm's name, colours, logo and icon. They need no sign-in: the
sign-in page and the client portal use them before anyone signs in. Rules: `docs/technician-and-branding.md`
(Rules 18 to 24). Branding is changed only by the technician, never through these routes.

## Which firm

A single-firm install has one firm, and it is used. With several firms, the firm of the staff cookie
(`aegis_session`) or the portal cookie (`aegis_portal`) is used when one is present and valid; otherwise
the first firm by creation.

## Routes

| Route | Answer |
|-------|--------|
| `GET /api/branding` | The branding as JSON (below). Never the logo bytes. |
| `GET /branding/theme.css` | `:root{...}` with the brand colour tokens. `Content-Type: text/css`, `Cache-Control: no-cache`, `ETag` set to the `version`. |
| `GET /branding/logo` | The stored logo with its mime type (`image/png` or `image/svg+xml`). 404 `NOT_FOUND` when none. |
| `GET /branding/icon` | The stored icon with its mime type. 404 `NOT_FOUND` when none. |

## JSON fields

| Field | Meaning |
|-------|---------|
| `app_name` | Shown wherever users or clients would see "Aegis". Default `Aegis`. |
| `short_name` | Browser tab and installer shortcuts. |
| `primary_color`, `accent_color` | `#RRGGBB`. Defaults are the current Aegis colours. |
| `has_logo`, `has_icon` | Whether an image is stored. Fetch it from the logo or icon route. |
| `letterhead` | `{firm_name, address_lines, phone, email, website}`; `firm_name` defaults to the firm's name. |
| `portal_name` | Default "<firm name> Client Portal". |
| `email_sender_name` | Default the firm's name. |
| `show_powered_by` | True unless the technician hid the "Powered by Aegis" line. |
| `version` | A hash of the stored values (including the images). Use it to bust caches. |

## Service (for the technician routes)

`aegis.branding.service`: `get_branding`, `update_branding` (returns the new view and contrast warnings;
bad values raise `BAD_COLOR` or `BAD_BRANDING`), `set_logo` / `clear_logo` (unsafe files raise
`BAD_LOGO`), `set_icon` / `clear_icon` (`BAD_ICON`) and `letterhead_for`. Each change writes one
`SETTINGS_CHANGE` row to the technician activity log listing the changed fields.
