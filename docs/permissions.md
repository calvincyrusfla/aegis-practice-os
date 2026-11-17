# Aegis permissions

Permissions live in `aegis/auth/permissions.py` (`ROLE_PERMISSIONS`). A user holds the union of
the permissions of all their roles. `x` means the role has the permission.

| Permission | MANAGING_PARTNER | PARTNER | OF_COUNSEL | ASSOCIATE | PARALEGAL | LAW_CLERK | BILLING_ADMIN | BOOKKEEPER |
|------------|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| view_firm_financials | x | x | | | | | x | x |
| manage_firm_settings | x | | | | | | | |
| manage_users | x | | | | | | | |
| lock_periods | x | | | | | | | |
| view_all_matters | x | x | x | | | | x | x |
| open_close_matters | x | x | x | | | | | |
| record_time | x | x | x | x | x | x | | |
| view_all_time | x | x | x | | | | x | |
| release_own_time | x | x | x | x | x | x | | |
| edit_others_time | x | x | | | | | x | |
| review_prebills | x | x | x | | | | x | |
| run_bill_runs | x | x | | | | | x | |
| send_invoices | x | x | | | | | x | |
| record_payments | x | x | | | | | x | x |
| write_off | x | x | | | | | x | |
| trust_deposit | x | x | | | | | | x |
| trust_request_disbursement | x | x | | | x | | | x |
| trust_approve_disbursement | x | x | | | | | | x |
| trust_reconcile | x | x | | | | | | x |
| view_trust | x | x | x | x | x | | x | x |
| run_reports | x | x | x | x | | | x | x |
| manage_rates_guidelines | x | x | | | | | x | |
| manage_conflicts | x | x | x | | | | | |
| view_audit_log | x | x | | | | | | x |
| manage_deadlines | x | x | x | x | x | | | |
| verify_deadlines | x | x | x | x | | | | |
| reset_demo | demo only | demo only | demo only | demo only | demo only | demo only | demo only | demo only |

## A/R actions

No new permissions are added; the A/R actions (rules in `docs/ar-rules.md`) use existing ones.

| Action | Permission | Roles |
|--------|------------|-------|
| Record a payment | record_payments | MANAGING_PARTNER, PARTNER, BILLING_ADMIN, BOOKKEEPER |
| Apply a payment to invoices | record_payments | same |
| Return a payment (bounced check, ACH return) | record_payments | same |
| Credit an invoice | record_payments | same |
| Write off an invoice balance | write_off | MANAGING_PARTNER, PARTNER, BILLING_ADMIN |
| Send a payment reminder | record_payments | same as record a payment |
| Open or resolve an invoice dispute | record_payments | same as record a payment |

A payment with method `TRUST` is created by applying trust to an invoice and follows the trust
permissions (`docs/trust-rules.md`), not these.

## Intake actions

No new permissions are added; the intake actions (rules in `docs/intake-rules.md`) use existing
ones. Ethical walls hide a walled matter's prospect, parties and conflict hits from walled users.

| Action | Permission | Roles |
|--------|------------|-------|
| Resolve a conflict hit as cleared | manage_conflicts | MANAGING_PARTNER, PARTNER, OF_COUNSEL |
| Waive a conflict hit (consent recorded) | manage_conflicts | same |
| Open the matter from an engaged prospect | open_close_matters | MANAGING_PARTNER, PARTNER, OF_COUNSEL |

## Deadlines

The deadline actions (rules in `docs/deadline-rules.md`) use two new permissions.

| Action | Permission | Roles |
|--------|------------|-------|
| Add, edit or complete a deadline, or add or move a trigger date | manage_deadlines | MANAGING_PARTNER, PARTNER, OF_COUNSEL, ASSOCIATE, PARALEGAL |
| Verify a deadline | verify_deadlines, and never the person who calculated it | MANAGING_PARTNER, PARTNER, OF_COUNSEL, ASSOCIATE |
| View deadlines and the calendar | none beyond seeing the matter | anyone who can see the matter |

Ethical walls apply: a walled user never sees a walled matter's deadlines or calendar entries.

## Portal, payments, email filing and settlements

No new permissions are added; these actions (rules in `docs/portal-rules.md` and
`docs/trust-rules.md`) use existing ones.

| Action | Permission | Roles |
|--------|------------|-------|
| Manage portal access (invite a client contact, disable a portal account) | record_payments | MANAGING_PARTNER, PARTNER, BILLING_ADMIN, BOOKKEEPER |
| Settle, fail or return a simulated checkout payment | record_payments | same |
| File an email to a matter | record_time | MANAGING_PARTNER, PARTNER, OF_COUNSEL, ASSOCIATE, PARALEGAL, LAW_CLERK |
| Prepare and send a closing statement | trust_request_disbursement | MANAGING_PARTNER, PARTNER, PARALEGAL, BOOKKEEPER |

Portal users are client contacts, not firm users: they hold no role or permission and see only
their own client's data. Ethical walls apply to filed emails and statements of a walled matter.

## Technician and support sessions

The technician and support session rules are in `docs/technician-and-branding.md`. The role
matrix above does not change: no permission is added to any role.

| Action | Permission | Roles |
|--------|------------|-------|
| Approve, deny or end a support session | managing partner only (the MANAGING_PARTNER role) | MANAGING_PARTNER |
| Read the technician activity log | MANAGING_PARTNER, and any role with view_audit_log | MANAGING_PARTNER, PARTNER, BOOKKEEPER |
| Set or change branding | technician only; no firm role holds it | none (technician) |
| Request a support session; reset users; import data; manage backups and connector settings | technician only | none (technician) |

The technician is not a firm user. It holds no role, uses its own sign-in and session
(`aegis_tech`), and never appears in user lists. Its access to client data exists only during an
approved support session and is read-only. Ethical walls apply in a support session.

## Reports

No new permissions are added; the standard reports (`docs/reports.md`) use existing ones.

| Report | Permission | Roles |
|--------|------------|-------|
| time_detail, time_summary, productivity | run_reports; without view_all_time only the user's own rows | MANAGING_PARTNER, PARTNER, OF_COUNSEL, ASSOCIATE, BILLING_ADMIN, BOOKKEEPER (all rows for roles with view_all_time: MANAGING_PARTNER, PARTNER, OF_COUNSEL, BILLING_ADMIN) |
| billing_register, realization, ar_aging, collections | run_reports | same roles as run_reports |
| trust_ledger, trust_journal, trust_reconciliation_summary | view_trust | MANAGING_PARTNER, PARTNER, OF_COUNSEL, ASSOCIATE, PARALEGAL, BILLING_ADMIN, BOOKKEEPER |

A timekeeper without `view_all_time` sees only their own rows in time_detail, time_summary and
productivity, and the totals cover only those rows. Ethical walls always apply: rows for walled
matters are left out of every report and every total.

## Ethical walls

A row in `ethical_walls` blocks one user from one matter. A walled user is denied access to
that matter even when their role has the permission (`view_all_matters` included).
`require_matter_access` raises `PermissionDenied` ("This matter is screened from you by an
ethical wall."), and `visible_matters_clause(user_id)` excludes walled matters from list queries.

## Demo reset rule

`reset_demo` is granted to every role (to users holding at least one role) when the edition is
demo (`AEGIS_EDITION=demo`), and to nobody in production. It is not part of the static matrix;
`permissions_for(role_keys, is_demo)` adds it.

## Period locking

Locking or unlocking an accounting month needs `lock_periods` (managing partner only) and a
reason of at least 10 characters, which is stored in the audit log. The database then refuses
entries dated in a locked month with `PERIOD_LOCKED`, mapped to `PeriodLocked`.
