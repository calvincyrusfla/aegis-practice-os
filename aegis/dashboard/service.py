"""The firm dashboard: one call that returns the tiles each user may see (docs/api-dashboard.md).

Each tile is built by its own method and is left out when the user's role does not allow it.
Ethical walls always apply: a matter screened from the user never adds to any tile. Aging buckets
come from ``aegis.ar.aging`` and realization from ``aegis.reports.billing_reports``, so the
dashboard never defines them a second time.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from aegis.ar.aging import BUCKETS, OpenItem, aging_rows, aging_totals, bucket_for, days_overdue
from aegis.ar.service import ARService
from aegis.auth.permissions import Permission, visible_matters_clause
from aegis.core.money import to_money
from aegis.deadlines.queries import Deadline, DeadlineQueries
from aegis.errors import PermissionDenied
from aegis.matters.queries import HOURLY_ARRANGEMENTS
from aegis.models.ar import InvoiceAdjustment, PaymentApplication
from aegis.models.billing import BillRun, Invoice, MatterBillingTerms, Prebill
from aegis.models.intake import ConflictHit, ConflictSearch, Prospect
from aegis.models.matters import EthicalWall, Matter
from aegis.models.parties import Client
from aegis.models.platform import Firm, User
from aegis.models.portal import CheckoutPayment
from aegis.models.time import ActivitySignal, TimeEntry, Timer
from aegis.models.trust import BankAccount, MatterTrustBalance
from aegis.models.trust_ops import TrustDisbursementRequest
from aegis.portal.service import PortalAdmin
from aegis.reports.billing_reports import realization
from aegis.reports.model import ReportFilters
from aegis.web.routers.trust import EVERGREEN_MINIMUM
from aegis.web.session import SessionUser

DEFAULT_TIMEZONE = "America/New_York"
TOP_TIMEKEEPERS = 8
RECENT_PORTAL = 10
DEADLINES_PER_LIST = 50
NEXT_DAYS = 6  # today plus six more days: a seven-day window
_ZERO = Decimal("0.00")
# The API names the last bucket "120+"; aging.py calls it "over 120".
_BUCKET_NAMES = {name: ("120+" if name == "over 120" else name) for name in BUCKETS}


def _money(value: Decimal | int | None) -> str:
    return f"{to_money(value or 0):.2f}"


def _dec(value: object) -> Decimal:
    return _ZERO if value is None else Decimal(str(value))


def _instant(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _client_name() -> Any:
    return func.coalesce(Client.display_name, Client.legal_name)


class DashboardService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- helpers ---

    def _can(self, permission: Permission) -> bool:
        return permission in self.user.permissions

    def _need(self, permission: Permission, action: str) -> None:
        if not self._can(permission):
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _firm_today(self) -> date:
        zone_name = self.session.execute(
            select(Firm.timezone).where(Firm.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        try:
            zone = ZoneInfo(zone_name or DEFAULT_TIMEZONE)
        except (ZoneInfoNotFoundError, ValueError):
            zone = ZoneInfo(DEFAULT_TIMEZONE)
        return datetime.now(zone).date()

    def _not_walled(self, matter_id: Any) -> Any:
        """A WHERE expression: the matter column is not screened from this user."""
        return ~(
            select(EthicalWall.wall_id)
            .where(EthicalWall.matter_id == matter_id, EthicalWall.user_id == self.user.user_id)
            .exists()
        )

    # --- the whole dashboard ---

    def dashboard(self, as_of: date | None = None) -> dict[str, Any]:
        """``{as_of, firm_name, tiles}``; a tile is present only when the user may see it."""
        day = as_of or self._firm_today()
        tiles: dict[str, Any] = {}
        if self._can(Permission.view_firm_financials):
            tiles["ar_aging"] = self.ar_aging(day)
        if (
            self._can(Permission.view_firm_financials)
            or self._can(Permission.view_all_time)
            or self._can(Permission.record_time)
        ):
            tiles["unbilled"] = self.unbilled()
        if self._can(Permission.view_firm_financials):
            tiles["realization"] = self.realization(day)
        if self._can(Permission.view_trust):
            tiles["trust"] = self.trust()
        if self._can(Permission.review_prebills):
            tiles["bill_run"] = self.bill_run()
        tiles["deadlines"] = self.deadlines(day)
        if self._can(Permission.manage_conflicts):
            tiles["conflicts"] = self.conflicts()
        if self._can(Permission.record_payments):
            tiles["portal"] = self.portal()
        if self._can(Permission.record_time):
            tiles["my_day"] = self.my_day(day)
        return {"as_of": day.isoformat(), "firm_name": self.user.firm_name, "tiles": tiles}

    # --- A/R aging ---

    def ar_aging(self, as_of: date) -> dict[str, Any]:
        self._need(Permission.view_firm_financials, "see A/R aging")
        paid = (
            select(func.coalesce(func.sum(PaymentApplication.amount), 0))
            .where(
                PaymentApplication.invoice_id == Invoice.invoice_id,
                PaymentApplication.applied_on <= as_of,
            )
            .correlate(Invoice)
            .scalar_subquery()
        )
        adjusted = (
            select(func.coalesce(func.sum(InvoiceAdjustment.amount), 0))
            .where(
                InvoiceAdjustment.invoice_id == Invoice.invoice_id,
                InvoiceAdjustment.adjusted_on <= as_of,
            )
            .correlate(Invoice)
            .scalar_subquery()
        )
        stmt = (
            select(
                Invoice.invoice_id,
                Invoice.bill_to_client_id,
                Invoice.matter_id,
                Invoice.invoice_number,
                Invoice.invoice_date,
                Invoice.due_date,
                Invoice.total,
                paid.label("paid"),
                adjusted.label("adjusted"),
            )
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .where(
                Invoice.firm_id == self.user.firm_id,
                Invoice.status.in_(("ISSUED", "SENT")),
                Invoice.credit_of_invoice_id.is_(None),
                Invoice.invoice_date <= as_of,
                *ARService(self.session, self.user)._matter_filters(),
            )
        )
        items: list[OpenItem] = []
        for row in self.session.execute(stmt).all():
            item = OpenItem(
                invoice_id=row.invoice_id,
                client_id=row.bill_to_client_id,
                matter_id=row.matter_id,
                invoice_number=row.invoice_number or "",
                invoice_date=row.invoice_date,
                due_date=row.due_date,
                total=to_money(row.total),
                paid=to_money(row.paid),
                adjusted=to_money(row.adjusted),
            )
            if item.balance > 0:
                items.append(item)
        totals, grand = aging_totals(aging_rows(items, as_of))
        counts = Counter(bucket_for(item.invoice_date, as_of) for item in items)
        overdue = sum((i.balance for i in items if days_overdue(i.due_date, as_of) > 0), _ZERO)
        return {
            "buckets": [
                {"bucket": _BUCKET_NAMES[name], "amount": _money(totals[name]), "count": counts[name]}
                for name in BUCKETS
            ],
            "total": _money(grand),
            "overdue_total": _money(overdue),
        }

    # --- unbilled time ---

    def unbilled(self) -> dict[str, Any]:
        """Released, billable time not yet on an invoice: the firm's, or only the user's own.

        Only hourly and hybrid matters count as unbilled value; released billable time on flat-fee,
        contingency and pro bono matters is reported as ``tracked_minutes`` (it is never billed by the hour).
        """
        see_all = self._can(Permission.view_firm_financials) or self._can(Permission.view_all_time)
        if not see_all:
            self._need(Permission.record_time, "see unbilled time")
        value = func.coalesce(
            TimeEntry.amount,
            func.round(TimeEntry.billable_minutes * func.coalesce(TimeEntry.rate, 0) / 60, 2),
        )
        conditions: list[Any] = [
            TimeEntry.firm_id == self.user.firm_id,
            TimeEntry.status == "RELEASED",
            TimeEntry.is_billable.is_(True),
            visible_matters_clause(self.user.user_id),
        ]
        if not see_all:
            conditions.append(TimeEntry.timekeeper_id == self.user.user_id)
        base: Select[Any] = (
            select(
                User.full_name,
                func.sum(TimeEntry.billable_minutes).label("minutes"),
                func.sum(value).label("amount"),
                func.min(TimeEntry.entry_date).label("oldest"),
            )
            .select_from(TimeEntry)
            .join(Matter, Matter.matter_id == TimeEntry.matter_id)
            .join(User, User.user_id == TimeEntry.timekeeper_id)
            .where(*conditions, Matter.billing_arrangement.in_(HOURLY_ARRANGEMENTS))
            .group_by(User.user_id, User.full_name)
        )
        groups = self.session.execute(base).all()
        tracked = self.session.execute(
            select(func.coalesce(func.sum(TimeEntry.billable_minutes), 0))
            .select_from(TimeEntry)
            .join(Matter, Matter.matter_id == TimeEntry.matter_id)
            .where(*conditions, Matter.billing_arrangement.not_in(HOURLY_ARRANGEMENTS))
        ).scalar_one()
        minutes = sum(int(g.minutes or 0) for g in groups)
        amount = sum((to_money(g.amount or 0) for g in groups), _ZERO)
        oldest = min((g.oldest for g in groups), default=None)
        top = sorted(groups, key=lambda g: (-to_money(g.amount or 0), g.full_name))[:TOP_TIMEKEEPERS]
        return {
            "minutes": minutes,
            "amount": _money(amount),
            "by_timekeeper": [
                {"name": g.full_name, "minutes": int(g.minutes or 0), "amount": _money(g.amount)}
                for g in top
            ],
            "oldest_entry_date": oldest.isoformat() if oldest is not None else None,
            "tracked_minutes": int(tracked or 0),
        }

    # --- realization ---

    def realization(self, as_of: date) -> dict[str, Any]:
        """The last 12 full months, from the realization report's totals."""
        self._need(Permission.view_firm_financials, "see realization")
        this_month = as_of.replace(day=1)
        period_to = this_month - timedelta(days=1)
        period_from = date(this_month.year - 1, this_month.month, 1)
        report = realization(
            self.session,
            self.user,
            ReportFilters(date_from=period_from, date_to=period_to, group_by="timekeeper"),
        )
        totals = report.totals or {}

        def percent(key: str) -> str | None:
            value = totals.get(key)
            return None if value is None else f"{_dec(value):.1f}"

        return {
            "period_from": period_from.isoformat(),
            "period_to": period_to.isoformat(),
            "standard_value": _money(_dec(totals.get("standard_value"))),
            "billed": _money(_dec(totals.get("billed_value"))),
            "collected": _money(_dec(totals.get("collected_value"))),
            "billing_realization_pct": percent("billing_realization"),
            "collection_realization_pct": percent("collection_realization"),
        }

    # --- trust ---

    def trust(self) -> dict[str, Any]:
        self._need(Permission.view_trust, "see trust balances")
        firm = self.user.firm_id
        accounts = self.session.execute(
            select(
                BankAccount.display_name,
                func.coalesce(func.sum(MatterTrustBalance.balance), 0).label("balance"),
            )
            .select_from(MatterTrustBalance)
            .join(Matter, Matter.matter_id == MatterTrustBalance.matter_id)
            .join(BankAccount, BankAccount.bank_account_id == MatterTrustBalance.bank_account_id)
            .where(MatterTrustBalance.firm_id == firm, visible_matters_clause(self.user.user_id))
            .group_by(BankAccount.bank_account_id, BankAccount.display_name)
            .order_by(BankAccount.display_name)
        ).all()
        low = self.session.execute(
            select(
                Matter.matter_id,
                Matter.matter_number,
                _client_name().label("client_name"),
                MatterTrustBalance.cleared_balance,
            )
            .select_from(MatterTrustBalance)
            .join(Matter, Matter.matter_id == MatterTrustBalance.matter_id)
            .join(Client, Client.client_id == Matter.client_id)
            .join(MatterBillingTerms, MatterBillingTerms.matter_id == Matter.matter_id)
            .where(
                MatterTrustBalance.firm_id == firm,
                MatterBillingTerms.trust_apply_consent == "YES",
                MatterTrustBalance.cleared_balance < EVERGREEN_MINIMUM,
                visible_matters_clause(self.user.user_id),
            )
            .order_by(Matter.matter_number)
        ).all()
        pending = self.session.execute(
            select(func.count(TrustDisbursementRequest.request_id))
            .join(Matter, Matter.matter_id == TrustDisbursementRequest.matter_id)
            .where(
                TrustDisbursementRequest.firm_id == firm,
                TrustDisbursementRequest.status == "PENDING",
                visible_matters_clause(self.user.user_id),
            )
        ).scalar_one()
        return {
            "total_balance": _money(sum((to_money(a.balance) for a in accounts), _ZERO)),
            "accounts": [{"name": a.display_name, "balance": _money(a.balance)} for a in accounts],
            "low_retainers": [
                {
                    "matter_id": str(r.matter_id),
                    "matter_number": r.matter_number,
                    "client_name": r.client_name,
                    "cleared_balance": _money(r.cleared_balance),
                    "minimum": _money(EVERGREEN_MINIMUM),
                }
                for r in low
            ],
            "pending_approvals": int(pending),
        }

    # --- bill run ---

    def bill_run(self) -> dict[str, Any] | None:
        """The bill run still open (or finalizing), with its pre-bills by state; None when none."""
        self._need(Permission.review_prebills, "see the bill run")
        run = self.session.execute(
            select(BillRun)
            .where(BillRun.firm_id == self.user.firm_id, BillRun.status != "CLOSED")
            .order_by(BillRun.cut_off.desc(), BillRun.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if run is None:
            return None
        states = self.session.execute(
            select(Prebill.state, func.count(Prebill.prebill_id), func.coalesce(func.sum(Prebill.total), 0))
            .join(Matter, Matter.matter_id == Prebill.matter_id)
            .where(Prebill.bill_run_id == run.bill_run_id, visible_matters_clause(self.user.user_id))
            .group_by(Prebill.state)
            .order_by(Prebill.state)
        ).tuples().all()
        return {
            "run_id": str(run.bill_run_id),
            "period": f"{run.period_start.isoformat()} to {run.cut_off.isoformat()}",
            "status": run.status,
            "prebills_total": _money(sum((to_money(total) for _, _, total in states), _ZERO)),
            "by_state": [{"state": state, "count": int(count)} for state, count, _ in states],
        }

    # --- deadlines ---

    def deadlines(self, as_of: date) -> dict[str, Any]:
        queries = DeadlineQueries(self.session, self.user)
        overdue = queries.list_deadlines(status="OPEN", date_to=as_of - timedelta(days=1))
        coming = queries.list_deadlines(
            status="OPEN", date_from=as_of, date_to=as_of + timedelta(days=NEXT_DAYS)
        )
        return {
            "overdue": self._deadline_rows(overdue),
            "next_7_days": self._deadline_rows(coming),
        }

    def _deadline_rows(self, rows: list[Deadline]) -> list[dict[str, Any]]:
        ordered = sorted(rows, key=lambda d: (d.assigned_to != self.user.user_id, d.due_date, d.title))
        return [
            {
                "deadline_id": str(d.deadline_id),
                "due_date": d.due_date.isoformat(),
                "title": d.title,
                "matter_number": d.matter_number,
                "assigned_to_name": d.assigned_to_name,
                "verification_status": d.verification_status,
            }
            for d in ordered[:DEADLINES_PER_LIST]
        ]

    # --- conflicts ---

    def conflicts(self) -> dict[str, Any]:
        """Open hits of each prospect's latest search; hits on matters walled from the user are hidden."""
        self._need(Permission.manage_conflicts, "see conflicts")
        newer = (
            select(func.max(ConflictSearch.run_at))
            .where(ConflictSearch.prospect_id == Prospect.prospect_id)
            .correlate(Prospect)
            .scalar_subquery()
        )
        rows = self.session.execute(
            select(Prospect.prospect_id, Prospect.name, Prospect.status, func.count(ConflictHit.hit_id))
            .join(ConflictSearch, ConflictSearch.prospect_id == Prospect.prospect_id)
            .join(ConflictHit, ConflictHit.search_id == ConflictSearch.search_id)
            .where(
                Prospect.firm_id == self.user.firm_id,
                Prospect.status.notin_(("DECLINED", "OPENED")),
                ConflictSearch.run_at == newer,
                ConflictHit.resolution == "OPEN",
                or_(
                    ConflictHit.matched_matter_id.is_(None),
                    self._not_walled(ConflictHit.matched_matter_id),
                ),
            )
            .group_by(Prospect.prospect_id, Prospect.name, Prospect.status)
            .order_by(Prospect.name, Prospect.prospect_id)
        ).tuples().all()
        return {
            "unresolved_hits": sum(int(count) for *_, count in rows),
            "prospects": [
                {"prospect_id": str(pid), "name": name, "status": status, "open_hits": int(count)}
                for pid, name, status, count in rows
            ],
        }

    # --- portal ---

    def portal(self) -> dict[str, Any]:
        self._need(Permission.record_payments, "see portal activity")
        activity = PortalAdmin(self.session, self.user).activity(limit=RECENT_PORTAL)
        names: dict[Any, str] = {}
        client_ids = {a.client_id for a in activity}
        if client_ids:
            for client_id, name in (
                self.session.execute(
                    select(Client.client_id, _client_name()).where(Client.client_id.in_(client_ids))
                )
                .tuples()
                .all()
            ):
                names[client_id] = name
        pending = self.session.execute(
            select(func.count(CheckoutPayment.checkout_id)).where(
                CheckoutPayment.firm_id == self.user.firm_id, CheckoutPayment.status == "PENDING"
            )
        ).scalar_one()
        return {
            "recent": [
                {
                    "occurred_at": _instant(a.occurred_at),
                    "client_name": names.get(a.client_id, ""),
                    "label": a.label,
                }
                for a in activity
            ],
            "pending_checkouts": int(pending),
        }

    # --- my day ---

    def my_day(self, as_of: date) -> dict[str, Any]:
        self._need(Permission.record_time, "see your day")
        me = self.user.user_id

        def draft_minutes(day: date) -> int:
            total = self.session.execute(
                select(func.coalesce(func.sum(TimeEntry.actual_minutes), 0))
                .join(Matter, Matter.matter_id == TimeEntry.matter_id)
                .where(
                    TimeEntry.firm_id == self.user.firm_id,
                    TimeEntry.timekeeper_id == me,
                    TimeEntry.status == "DRAFT",
                    TimeEntry.entry_date == day,
                    visible_matters_clause(me),
                )
            ).scalar_one()
            return int(total)

        suggestions = self.session.execute(
            select(func.count(ActivitySignal.signal_id)).where(
                ActivitySignal.firm_id == self.user.firm_id,
                ActivitySignal.user_id == me,
                ActivitySignal.status == "OPEN",
                or_(ActivitySignal.matter_id.is_(None), self._not_walled(ActivitySignal.matter_id)),
            )
        ).scalar_one()
        timer = self.session.execute(
            select(Matter.matter_number, Timer.started_at, self._not_walled(Timer.matter_id))
            .select_from(Timer)
            .outerjoin(Matter, Matter.matter_id == Timer.matter_id)
            .where(Timer.firm_id == self.user.firm_id, Timer.user_id == me, Timer.state == "RUNNING")
            .limit(1)
        ).tuples().first()
        running: dict[str, Any] | None = None
        if timer is not None:
            number, started, visible = timer
            running = {
                "matter_number": number if visible else None,
                "started_at": _instant(started) if started is not None else None,
            }
        return {
            "draft_minutes_today": draft_minutes(as_of),
            "draft_minutes_yesterday": draft_minutes(as_of - timedelta(days=1)),
            "open_suggestions": int(suggestions),
            "running_timer": running,
        }


__all__ = ["DashboardService"]
