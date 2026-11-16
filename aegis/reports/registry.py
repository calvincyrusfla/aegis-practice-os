"""The report registry: the ten standard reports with their titles, groups, filters and permissions.

The API (aegis/web/routers/reports.py) lists reports from here and runs them through ``run``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from aegis.auth.permissions import Permission
from aegis.reports import ar_trust_reports, billing_reports, time_reports
from aegis.reports.model import ReportResult
from aegis.web.session import SessionUser

__all__ = ["REPORTS", "ReportSpec", "available_reports", "get_report"]

ReportFunction = Callable[..., ReportResult]


@dataclass(frozen=True)
class ReportSpec:
    key: str
    title: str
    group: str
    description: str
    filters: tuple[str, ...]
    permission: Permission
    run: ReportFunction
    group_by_options: tuple[str, ...] = ()

    def allowed(self, user: SessionUser) -> bool:
        return self.permission in user.permissions


_RANGE = "date_range"

REPORTS: tuple[ReportSpec, ...] = (
    ReportSpec(
        "time_detail",
        "Time detail",
        "Time",
        "Every released and billed time entry in the date range.",
        (_RANGE, "timekeepers", "clients", "matters", "practice_areas"),
        Permission.run_reports,
        time_reports.time_detail,
    ),
    ReportSpec(
        "time_summary",
        "Time summary",
        "Time",
        "Worked, billable and billed time grouped by timekeeper, client, matter or practice area.",
        (_RANGE, "timekeepers", "clients", "matters", "practice_areas", "group_by"),
        Permission.run_reports,
        time_reports.time_summary,
        time_reports.GROUP_BY_CHOICES,
    ),
    ReportSpec(
        "productivity",
        "Productivity",
        "Time",
        "Each timekeeper's worked and billable time against the firm target.",
        (_RANGE, "timekeepers"),
        Permission.run_reports,
        time_reports.productivity,
    ),
    ReportSpec(
        "billing_register",
        "Billing register",
        "Billing",
        "Every invoice issued in the date range.",
        (_RANGE, "clients", "matters"),
        Permission.run_reports,
        billing_reports.billing_register,
    ),
    ReportSpec(
        "realization",
        "Realization",
        "Billing",
        "Standard value, billed and collected amounts by timekeeper or matter.",
        (_RANGE, "timekeepers", "clients", "matters", "group_by"),
        Permission.run_reports,
        billing_reports.realization,
        ("timekeeper", "matter"),
    ),
    ReportSpec(
        "collections",
        "Collections",
        "Billing",
        "Payments received in the date range.",
        (_RANGE, "clients"),
        Permission.run_reports,
        billing_reports.collections,
    ),
    ReportSpec(
        "ar_aging",
        "A/R aging",
        "Receivables",
        "Unpaid invoice balances by age as of a date.",
        ("as_of", "clients", "matters"),
        Permission.run_reports,
        ar_trust_reports.ar_aging,
    ),
    ReportSpec(
        "trust_ledger",
        "Trust ledger",
        "Trust",
        "One matter's trust ledger with opening, running and closing balances.",
        (_RANGE, "matter"),
        Permission.view_trust,
        ar_trust_reports.trust_ledger,
    ),
    ReportSpec(
        "trust_journal",
        "Trust journal",
        "Trust",
        "Every transaction of one trust account in the date range.",
        (_RANGE, "bank_account"),
        Permission.view_trust,
        ar_trust_reports.trust_journal,
    ),
    ReportSpec(
        "trust_reconciliation_summary",
        "Trust reconciliation summary",
        "Trust",
        "Each trust account's reconciliation state for every month in the range.",
        (_RANGE, "bank_account"),
        Permission.view_trust,
        ar_trust_reports.trust_reconciliation_summary,
    ),
)

_BY_KEY = {spec.key: spec for spec in REPORTS}


def get_report(key: str) -> ReportSpec | None:
    return _BY_KEY.get(key)


def available_reports(user: SessionUser) -> list[ReportSpec]:
    """The reports the user's permissions allow, in registry order."""
    return [spec for spec in REPORTS if spec.allowed(user)]
