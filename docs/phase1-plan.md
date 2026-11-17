# Build plan

Aegis Practice OS is a desktop billing, trust and time system for US law firms with 2 to 50
timekeepers, built first to replace Sage Timeslips. This plan sets the scope of phase 1 and
phase 2 and the order the batches are built in.

Every batch follows `docs/conventions.md`. Trust features follow `docs/trust-rules.md`. Every
feature batch adds its own demo data as described in `docs/demo-edition.md`.

## Phase 1 scope

| Area | What is included |
|------|------------------|
| Time capture | Weekly time grid; start/stop timers (seconds rounded up to whole minutes); a daily Time Review inbox of suggested entries to accept, edit or dismiss; release of draft time. |
| Rate rules | Rates by timekeeper, client, matter, task and date range, resolved in a fixed order of precedence. |
| Rounding | Per-client `RoundingRule`: increment, mode (up/nearest/down) and minimum. |
| Client billing guidelines | Rate caps, required UTBMS codes, block-billing and other entry rules; flags shown on entries and pre-bills. |
| Split billing | One matter billed to several payors by percentage, using `allocate()`. |
| Budgets | Matter budgets and fee caps with warnings as they are approached. |
| Bill runs | Monthly bill runs moving through states: pre-bills built → attorney review → ready → sent. |
| Invoice layouts | Configurable invoice layouts for printed and PDF invoices. |
| LEDES | LEDES 1998B and 1998BI export. |
| A/R | Aging, payments, credits, write-offs and payment reminders. |
| Trust | Trust ledgers per matter, deposits with cleared funds, applications, disbursements with second approval, three-way reconciliation. |
| Reports | Standard reports: time, billing, realization, A/R aging, trust ledgers and reconciliation, productivity. |
| Accounting sync | QuickBooks Online and Xero summary journal sync. |
| Migration | Timeslips migration with a tie-out report that proves balances match. |
| Security and control | Roles and permissions, ethical walls, audit log, accounting period lock. |

## Phase 2 scope (delivered in the same demo)

| Area | What is included |
|------|------------------|
| Matter intake | Intake forms, conflict search, engagement letter with e-signature. |
| Deadlines | Court deadline calculation with the sample Westmark rules (labelled sample rules), cascading changes when a date moves. |
| Verification | Second-person verification of calculated deadlines. |
| Calendar | Calendar view of deadlines and events. |
| Client portal | Invoices, trust statements and online payments. |
| Email filing | Filing emails to matters, feeding Time Review suggestions. |
| Mobile | Mobile companion screens for time entry and approvals. |
| Contingency | Settlement statements and payouts checked against them. |

In the demo edition every outside service in both phases is a local simulator
(`docs/demo-edition.md`, section 9).

## Batch order

Batches with the same number prefix can be built in parallel. A batch never depends on
another batch's unmerged work.

| Order | Batch | Content |
|-------|-------|---------|
| 1 | **1a** Skeleton, core, specs | Server skeleton with database and migrations; `aegis.core` money, time rounding and ID library; these documents. |
| 2 | **1b** Core schema and engines | Core business tables (firm, users, clients, matters, timekeepers, rates, guidelines, trust accounts); SQL UUIDv7 default; row-level security; rate engine and guideline engine. |
| 3 | **1c** Trust, audit, permissions, demo generator | Trust posting service; audit log service; period-lock service; roles and permissions; the demo generator with the firm, people, clients, matters and trust history. |
| 4 | Time capture | Weekly grid, timers, Time Review inbox, release; demo time history. |
| 5 | Billing | Rounding and rates applied, split billing, budgets, bill runs, invoice layouts, LEDES; demo bill runs and invoices. |
| 6 | A/R | Payments, credits, write-offs, reminders, aging; demo payment history. |
| 7 | Reports | Standard reports, accounting summary sync; demo checks that reports tie out. |
| 8 | Migration | Timeslips import and tie-out report; synthetic Timeslips sample files. |
| 9 | Intake | Intake, conflict search, engagement e-signature; demo prospects. |
| 10 | Deadlines | Sample Westmark rules, deadline cascade, verification, calendar view; demo deadlines. |
| 11 | Portal | Client portal with payments, email filing, mobile companion screens, contingency settlement statements; demo portal activity. |
| 11.5 | Matters and dashboard | The Matters screen (list, matter page with time, billing, A/R and trust tabs) and a firm dashboard for the demo landing page: A/R by age, unbilled time, realization, trust balances with low-retainer alerts, the bill run in progress, upcoming deadlines, conflicts and portal activity. |
| 11.7 | Branding and technician panel | Per-firm white label set by the implementer only: app name replacing "Aegis" everywhere users see it, logo and icon, primary and accent colours with a contrast check, letterhead on every PDF, portal and email sender name, optional hiding of "Powered by Aegis". A technician account (own passphrase and authenticator code, not a firm seat, invisible to the firm) with Settings -> Technician: branding, edition and licence, connector settings, firm setup, user resets, data import, health, backups. By default it sees settings, not client data; a support session approved by a managing partner, time-limited and fully audited, opens client data. |
| 12 | Desktop installer | Windows desktop installer with a bundled PostgreSQL 16 database, demo edition preset. Also creates the technician account and applies the firm's branding file. |
| 13 | Guided tour | Per-role tours and scripted scenarios. |
| 14 | Real-world connectors | For the first live client: replace each simulator with a real connection to that firm's products: email and calendar (Microsoft 365 or Google Workspace), accounting (QuickBooks Online/Desktop or Xero), online payments (e.g. LawPay, Stripe), trust bank statement import, e-signature (e.g. DocuSign, Adobe Acrobat Sign), a licensed court rules service, LEDES e-billing portals, document storage, bulk email sending, single sign-on, phone call logging, check printing, backup and hosting. Chosen from the client's answers to the phase 14 checklist. |

## Done means

A batch is done when its code passes the gates (syntax, ruff, mypy, tests), its demo data
passes its own rules, and its documents are updated where it changed a rule.
