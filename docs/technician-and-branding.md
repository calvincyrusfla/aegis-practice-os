# Technician, support sessions and branding rules enforced by Aegis

This document describes the technician account, the support session and the per-firm
branding. It is written for review by a lawyer before these features are built. Each rule says
what Aegis does and why. Role permissions are in `docs/permissions.md`, the audit log in
`docs/conventions.md`, and the demo edition in `docs/demo-edition.md`.

Aegis does not yet apply any specific jurisdiction's rules. Where the answer depends on the
jurisdiction, it is listed under "Open questions for a lawyer" at the end.

## Terms

| Term | Meaning in Aegis |
|------|------------------|
| Technician | The implementer who installs and supports Aegis for a firm. Not a firm user. |
| Technician account | A sign-in of the technician, separate from firm users. One or more per installation. |
| Branding | The per-firm white label: names, logo, icon, colours, letterhead and sender name. |
| Support session | A time-limited permission, approved by a managing partner, for the technician to view client data read-only. |
| Support viewer | The read-only view of the app the technician gets during an approved support session. |
| Technician activity | The insert-only log (`technician_activity`) of everything the technician does. |

## Technician account

**Rule 1. A technician account is not a firm user: it is not a seat, holds no firm role and does not appear in any user list.**
It is created by the installer or by a command-line command, never from the app's user
screens. One installation can have one or more technician accounts.
*Reason:* the firm's seats and user lists show only the firm's own people, and the firm cannot create or grant technician access by accident.

**Rule 2. The technician signs in with a username, a passphrase of at least 14 characters and a 6-digit authenticator code.**
The passphrase is stored only as a scrypt hash. The code follows RFC 6238 (TOTP, 30-second
step, SHA-1) and a code from one step before or after the current one is accepted.
*Reason:* technician access is powerful, so it needs two independent proofs.

**Rule 3. Five failed sign-in attempts lock the technician account for 15 minutes.**
Failed attempts are written to the technician activity log.
*Reason:* guessing passphrases or codes must be slow and visible.

**Rule 4. A technician session lasts 2 hours and uses its own cookie, `aegis_tech`.**
The cookie is never accepted as a firm user session, and a firm user session is never accepted
as a technician session.
*Reason:* the two kinds of access must not be mixed up or carried over into each other.

## What the technician can see

**Rule 5. By default the technician sees settings, not client data.**
The technician can manage: branding, edition and licence, connector settings, firm setup, user
account resets (password, two-factor, unlock, roles), data import, health and backups.
*Reason:* installing and maintaining the system does not require reading the firm's clients' records.

**Rule 6. Without an approved support session the technician can never read matters, clients, time narratives, invoices, trust ledgers, filed emails, documents or portal activity.**
This is enforced on the server for every request, not only hidden in the screens.
*Reason:* the firm's duty to protect client information cannot depend on the technician's good behaviour.

**Rule 7. A technician cannot change client data in any situation, with or without a support session.**
The support viewer is read-only.
*Reason:* the books and trust records must only be changed by the firm's own accountable users.

| Area | Technician without a support session | Technician in an approved support session |
|------|--------------------------------------|-------------------------------------------|
| Branding, edition and licence | View and change | View and change |
| Connector settings, firm setup | View and change | View and change |
| User resets (password, two-factor, unlock, roles) | Do | Do |
| Data import, health, backups | Do | Do |
| Technician activity log | Own entries only | Own entries only |
| Matters, clients, parties | No access | Read-only |
| Time entries and narratives | No access | Read-only |
| Invoices, payments, A/R | No access | Read-only |
| Trust ledgers and trust journal | No access | Read-only |
| Filed emails, documents | No access | Read-only |
| Portal activity | No access | Read-only |
| Matters behind an ethical wall | No access | No access |
| Change any client data | No | No |

**Rule 8. Ethical walls still apply in a support session.**
A matter screened from the managing partner who approved the session, or marked as walled by
the firm, stays hidden from the support viewer. [Open question 3 covers who decides.]
*Reason:* a support session must not open what the firm has chosen to keep closed.

## Support sessions

**Rule 9. The technician requests a support session with a reason and a length of 30 minutes to 8 hours; the default is 4 hours.**
A request without a reason, or with a length outside the limits, is refused.
*Reason:* the managing partner needs to know why access is wanted and for how long.

**Rule 10. Only a managing partner approves or denies a request, in the app.**
No one else, and not the technician, can approve it. The request shows the reason, the length
and the technician's name.
*Reason:* the firm, not the vendor, decides when client data is opened.

**Rule 11. While a session is APPROVED and not expired, the technician may open the app as a read-only support viewer of client data.**
The viewer shows a banner that a support session is open and when it ends.
*Reason:* everyone using the screen should know that a vendor is looking at the data.

**Rule 12. A managing partner can end an approved session at any time, and every session ends automatically when its length is up.**
Once it is ended or expired, the technician loses access to client data on the next request.
*Reason:* access that nobody remembers to close must close itself.

**Rule 13. A technician can have one open support session at a time (REQUESTED or APPROVED).**
A new request is refused until the open one is decided, ended or expired. An approved session
is never extended; the technician requests a new one.
*Reason:* every period of access needs its own decision.

Support session lifecycle:

| Status | Meaning | Moves to |
|--------|---------|----------|
| REQUESTED | The technician asked; waiting for a managing partner. | APPROVED, DENIED, EXPIRED (if not decided within its length) |
| APPROVED | Client data is open read-only until the end time. | ENDED (managing partner), EXPIRED (time up) |
| DENIED | A managing partner refused. Final. | none |
| ENDED | A managing partner closed it early. Final. | none |
| EXPIRED | The length passed. Final. | none |

## Technician activity log

**Rule 14. Everything the technician does is written to the insert-only `technician_activity` log.**
This covers: sign-in, failed sign-in, each settings change, each support-session request,
approval, denial and end, and each client-data screen or API call during a support session.
Each row has the technician, the action, the item, the support session (if any) and the time.
*Reason:* the firm can see exactly what a vendor did in its system.

**Rule 15. Technician activity rows are never edited or deleted.**
The database refuses updates and deletes.
*Reason:* a log the technician could change would prove nothing.

**Rule 16. A managing partner can read the technician activity log; users with `view_audit_log` can read it too.**
The technician cannot read other technicians' entries or change what the firm sees.
*Reason:* the firm must be able to review the vendor's access without the vendor's help.

**Rule 17. Changes to data by the technician (settings, resets, imports) are also written to the normal audit log.**
*Reason:* the audit log shows every change to the books and settings in one place, whoever made it.

## Branding

**Rule 18. Branding is per firm and set only by the technician, never by firm users.**
No firm role, including the managing partner, can change it.
*Reason:* the white label is part of the implementation agreement, and firm users must not be able to alter it, for example the "Powered by Aegis" line.

**Rule 19. Wherever a user or a client would see "Aegis", they see the firm's `app_name` instead.**
*Reason:* the firm presents the product as its own.

**Rule 20. Colours must pass a contrast check before they are saved.**
Text on `primary_color` and on `accent_color` must have a contrast ratio of at least 4.5 to 1
(WCAG), or the change is refused.
*Reason:* branding must not make the app unreadable.

**Rule 21. Logos and icons are checked on upload.**
An SVG logo must contain no script, no `foreignObject`, no event attributes (such as
`onclick`) and no external references. Files that fail are refused, not cleaned.
*Reason:* an uploaded image is shown to every user and must not be able to run code or fetch things from outside.

**Rule 22. Unless `hide_powered_by` is true, a small "Powered by Aegis" appears in the footer, the portal and PDFs.**
The default is false (the line is shown).
*Reason:* the vendor's credit stays unless the agreement says otherwise.

**Rule 23. Letterhead lines are used on every PDF Aegis produces.**
This includes invoices, statements, trust statements and reports. The letterhead is not
editable per document.
*Reason:* every document leaving the firm carries the same identity.

**Rule 24. Changing branding never changes documents already issued.**
Invoice PDFs already sent keep their stored content; new PDFs use the new branding.
*Reason:* a document sent to a client must stay as it was sent.

### Branding fields

| Field | Limit | Default | Where it appears |
|-------|-------|---------|------------------|
| `app_name` | 1 to 40 characters | Aegis Practice OS | Title bar, sign-in screen, about screen, installer, signing page, outbox emails, portal header, PDF footers |
| `short_name` | 1 to 16 characters | Aegis | Browser tab, installer shortcuts and windows |
| `logo` | PNG or SVG, at most 512 KB; SVG safety per Rule 21 | Aegis logo | Sign-in screen, title bar, portal, signing page, outbox emails, PDF letterhead |
| `icon` | PNG 256x256 or ICO | Aegis icon | Browser tab, installer, application window and shortcuts |
| `primary_color` | `#RRGGBB`; contrast per Rule 20 | Aegis blue | Title bar, buttons, links, portal, signing page, PDF headings |
| `accent_color` | `#RRGGBB`; contrast per Rule 20 | Aegis accent | Highlights, badges, portal, signing page |
| Letterhead lines | Firm name, address, phone, email, website; each at most 120 characters, each optional except firm name | The firm's name from firm setup | Every PDF (top of the first page) |
| `portal_name` | 1 to 60 characters | "<firm name> Client Portal" | Portal header, portal sign-in, invitation emails |
| `email_sender_name` | 1 to 60 characters | The firm's name | From name of every outbox email, including portal invitations and payment reminders |
| `hide_powered_by` | true or false | false | Footer, portal and PDFs (Rule 22) |

## Installer

**Rule 25. The installer creates the technician account and applies the firm's branding file.**
The branding file is checked by the same rules as branding saved in Settings -> Technician. A
file that fails a rule stops the branding step with the reason, and the installation uses the
default branding.
*Reason:* the first installation must follow the same rules as every later change.

## Demo edition

**Rule 26. The demo edition has a demo technician account and the Aegis default branding.**
No real passphrase or authenticator secret is shipped; the demo account is created on first
run with generated values shown once to the person installing.
*Reason:* the demo must show the technician panel without a shared credential.

## Open questions for a lawyer

1. **Telling clients.** Must the firm tell its clients, for example in the engagement letter,
   that a vendor may view their data under a support session?
2. **Technician activity retention.** How long should `technician_activity` be kept, and may
   the firm's clients ask to see entries about their own matters?
3. **Walled matters in support.** Who decides whether a walled matter may be shown in a
   support session, the managing partner, the wall's owner or nobody?
4. **Vendor confidentiality.** Which duties of confidentiality must the technician agree to
   before the first support session, and is a written agreement needed per firm?
5. **Approver conflicts.** If the managing partner is the only person who may approve and is
   unavailable, may another partner approve in an emergency?
6. **Session length.** Is a maximum of 8 hours acceptable, or should it be shorter?
7. **Branding disclosure.** Does hiding "Powered by Aegis" create any duty to name the software
   vendor to clients (for example for payment or e-signature pages)?
8. **Anything missing.** Are there vendor-access controls a reviewer would expect that are not
   in the rules above?
