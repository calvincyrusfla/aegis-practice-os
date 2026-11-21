"""Reading matters: the filtered list, the detail of one matter, its time and its invoices.

Every read is limited to the matters the user may see: never a matter an ethical wall screens from
them, and only the matters they are on (or are responsible for) unless they hold ``view_all_matters``.
A matter the user may not see answers ``MATTER_NOT_FOUND``, as if it did not exist.

Money fields are ``None`` for a user who lacks ``view_firm_financials`` and is not on the matter's team.
Totals use the same rules as the reports and A/R: unbilled is released, unbilled, billable time; the A/R
balance is the open balance of issued or sent invoices (credit memos left out); trust balances come from
``matter_trust_balances``. The list aggregates for all the rows of a page in a fixed number of grouped
queries, never one query per matter.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.orm import Session, aliased

from aegis.ar.aging import days_overdue
from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.core.firm_time import firm_today
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound
from aegis.models.ar import InvoiceAdjustment, PaymentApplication
from aegis.models.billing import Invoice, InvoiceLine, MatterBillingTerms, MatterSplitPayer
from aegis.models.billing_setup import RateRuleRow
from aegis.models.deadlines import Deadline as DeadlineRow
from aegis.models.matters import Matter, MatterParty, MatterTeamMember
from aegis.models.parties import Client, Party
from aegis.models.platform import User
from aegis.models.portal import FiledEmail, SettlementStatement
from aegis.models.time import TimeEntry
from aegis.models.trust import MatterTrustBalance
from aegis.web.session import SessionUser

__all__ = [
    "HOURLY_ARRANGEMENTS",
    "InvoiceItem",
    "MatterDetail",
    "MatterInvoices",
    "MatterList",
    "MatterQueries",
    "MatterRow",
    "MatterTime",
    "TimeItem",
]

STATUS_FILTERS = ("OPEN", "CLOSED", "ALL")
TIME_STATUS_FILTERS = ("ALL", "DRAFT", "RELEASED", "BILLED")
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
TIME_WINDOW_DAYS = 90
# The evergreen retainer floor the trust screens use (aegis/web/routers/trust.py).
EVERGREEN_MINIMUM = Decimal("5000.00")
_ZERO = Decimal("0.00")
_OPEN_INVOICE = ("ISSUED", "SENT")
# Arrangements whose time is billed by the hour. Time on the others (flat fee, contingency, pro bono) is
# tracked but never becomes unbilled value.
HOURLY_ARRANGEMENTS = ("HOURLY", "HYBRID")


@dataclass(frozen=True)
class MatterRow:
    matter_id: UUID
    matter_number: str
    title: str
    client_id: UUID
    client_name: str
    practice_area: str
    billing_arrangement: str
    status: str
    responsible_attorney_id: UUID
    responsible_attorney_name: str
    opened_date: date | None
    unbilled_minutes: int
    unbilled_amount: str | None
    tracked_minutes: int
    ar_balance: str | None
    trust_balance: str | None
    next_deadline_date: date | None
    next_deadline_title: str | None


@dataclass(frozen=True)
class MatterList:
    matters: list[MatterRow]
    practice_areas: list[str]


@dataclass(frozen=True)
class MatterDetail(MatterRow):
    closed_date: date | None
    claim_number: str | None
    fee_cap_amount: str | None
    contingency_percent: str | None
    team: list[dict[str, Any]]
    parties: list[dict[str, Any]]
    billing_terms: dict[str, Any]
    totals: dict[str, str | None]
    walled: bool
    counts: dict[str, int]


@dataclass(frozen=True)
class TimeItem:
    entry_id: UUID
    entry_date: date
    timekeeper_name: str
    minutes: int
    billable_minutes: int
    narrative: str
    status: str
    rate: str | None
    amount: str | None
    invoice_number: str | None


@dataclass(frozen=True)
class MatterTime:
    entries: list[TimeItem]
    totals: dict[str, Any]


@dataclass(frozen=True)
class InvoiceItem:
    invoice_id: UUID
    invoice_number: str | None
    invoice_date: date
    due_date: date
    total: str | None
    paid: str | None
    adjusted: str | None
    balance: str | None
    status: str
    days_past_due: int


@dataclass(frozen=True)
class MatterInvoices:
    invoices: list[InvoiceItem]
    totals: dict[str, str | None]


def _money(value: Decimal | int | None) -> str | None:
    if value is None:
        return None
    return format(to_money(value), "f")


def _paid_sq() -> Any:
    return (
        select(func.coalesce(func.sum(PaymentApplication.amount), 0))
        .where(PaymentApplication.invoice_id == Invoice.invoice_id)
        .correlate(Invoice)
        .scalar_subquery()
    )


def _adjusted_sq() -> Any:
    return (
        select(func.coalesce(func.sum(InvoiceAdjustment.amount), 0))
        .where(InvoiceAdjustment.invoice_id == Invoice.invoice_id)
        .correlate(Invoice)
        .scalar_subquery()
    )


def _like(text_value: str) -> str:
    escaped = text_value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class MatterQueries:
    def __init__(self, session: Session, user: SessionUser, today: date | None = None) -> None:
        self.session = session
        self.user = user
        self.today = today or firm_today(session, user.firm_id)

    # --- visibility ---

    def _matter_filters(self) -> list[Any]:
        """WHERE clauses on Matter for the matters this user may see."""
        clauses: list[Any] = [Matter.firm_id == self.user.firm_id, visible_matters_clause(self.user.user_id)]
        if Permission.view_all_matters not in self.user.permissions:
            on_team = select(MatterTeamMember.matter_id).where(MatterTeamMember.user_id == self.user.user_id)
            clauses.append(
                or_(
                    Matter.responsible_attorney_id == self.user.user_id,
                    Matter.matter_id.in_(on_team),
                )
            )
        return clauses

    def _my_matters(self, matter_ids: list[UUID]) -> set[UUID]:
        """Those of the matters the user is on the team of or responsible for."""
        if not matter_ids:
            return set()
        team = self.session.execute(
            select(MatterTeamMember.matter_id).where(
                MatterTeamMember.user_id == self.user.user_id, MatterTeamMember.matter_id.in_(matter_ids)
            )
        ).scalars()
        responsible = self.session.execute(
            select(Matter.matter_id).where(
                Matter.matter_id.in_(matter_ids), Matter.responsible_attorney_id == self.user.user_id
            )
        ).scalars()
        return set(team) | set(responsible)

    def _sees_money(self, matter_id: UUID, mine: set[UUID]) -> bool:
        return Permission.view_firm_financials in self.user.permissions or matter_id in mine

    def _sees_trust(self, matter_id: UUID, mine: set[UUID]) -> bool:
        return Permission.view_trust in self.user.permissions or self._sees_money(matter_id, mine)

    def _matter_row(self, matter_id: UUID) -> Any:
        row = self.session.execute(self._matter_select().where(Matter.matter_id == matter_id)).one_or_none()
        if row is None:
            raise NotFound("MATTER_NOT_FOUND", "That matter does not exist. Reload and try again.")
        require_matter_access(self.session, self.user.user_id, matter_id)
        return row

    def _matter_select(self) -> Select[Any]:
        attorney = aliased(User)
        return (
            select(
                Matter,
                func.coalesce(Client.display_name, Client.legal_name).label("client_name"),
                attorney.full_name.label("attorney_name"),
            )
            .join(Client, Client.client_id == Matter.client_id)
            .join(attorney, attorney.user_id == Matter.responsible_attorney_id)
            .where(*self._matter_filters())
        )

    # --- grouped totals ---

    def _unbilled(self, ids: list[UUID]) -> dict[UUID, tuple[int, Decimal, int]]:
        """Released, unbilled, billable time per matter: unbilled minutes and amount, tracked minutes.

        Only hourly and hybrid matters have unbilled value; on the others the minutes are tracked.
        """
        hourly = Matter.billing_arrangement.in_(HOURLY_ARRANGEMENTS)
        rows = self.session.execute(
            select(
                TimeEntry.matter_id,
                hourly,
                func.sum(TimeEntry.billable_minutes),
                func.sum(TimeEntry.amount),
            )
            .join(Matter, Matter.matter_id == TimeEntry.matter_id)
            .where(
                TimeEntry.firm_id == self.user.firm_id,
                TimeEntry.matter_id.in_(ids),
                TimeEntry.status == "RELEASED",
                TimeEntry.is_billable.is_(True),
            )
            .group_by(TimeEntry.matter_id, Matter.billing_arrangement)
        ).tuples().all()
        result: dict[UUID, tuple[int, Decimal, int]] = {}
        for matter_id, is_hourly, minutes, amount in rows:
            total = int(minutes or 0)
            if is_hourly:
                value = to_money(amount) if amount is not None else _ZERO
                result[matter_id] = (total, value, 0)
            else:
                result[matter_id] = (0, _ZERO, total)
        return result

    def _open_balances(self, ids: list[UUID]) -> dict[UUID, tuple[Decimal, Decimal, int]]:
        """Open invoice balance, the part past due, and the open invoice count per matter."""
        balance = Invoice.total - _paid_sq() - _adjusted_sq()
        rows = self.session.execute(
            select(
                Invoice.matter_id,
                func.sum(balance),
                func.coalesce(func.sum(case((Invoice.due_date < self.today, balance), else_=0)), 0),
                func.count(),
            )
            .where(
                Invoice.firm_id == self.user.firm_id,
                Invoice.matter_id.in_(ids),
                Invoice.status.in_(_OPEN_INVOICE),
                Invoice.credit_of_invoice_id.is_(None),
                balance != 0,
            )
            .group_by(Invoice.matter_id)
        ).tuples().all()
        return {m: (to_money(total), to_money(late), int(n)) for m, total, late, n in rows}

    def _trust(self, ids: list[UUID]) -> dict[UUID, tuple[Decimal, Decimal]]:
        rows = self.session.execute(
            select(
                MatterTrustBalance.matter_id,
                func.sum(MatterTrustBalance.balance),
                func.sum(MatterTrustBalance.cleared_balance),
            )
            .where(MatterTrustBalance.firm_id == self.user.firm_id, MatterTrustBalance.matter_id.in_(ids))
            .group_by(MatterTrustBalance.matter_id)
        ).tuples().all()
        return {m: (to_money(bal), to_money(cleared)) for m, bal, cleared in rows}

    def _next_deadlines(self, ids: list[UUID]) -> dict[UUID, tuple[date, str]]:
        """The earliest open deadline on or after today, per matter."""
        ranked = (
            select(
                DeadlineRow.matter_id.label("matter_id"),
                DeadlineRow.due_date.label("due_date"),
                DeadlineRow.title.label("title"),
                func.row_number()
                .over(
                    partition_by=DeadlineRow.matter_id,
                    order_by=(DeadlineRow.due_date, DeadlineRow.title, DeadlineRow.deadline_id),
                )
                .label("rank"),
            )
            .where(
                DeadlineRow.firm_id == self.user.firm_id,
                DeadlineRow.matter_id.in_(ids),
                DeadlineRow.status == "OPEN",
                DeadlineRow.due_date >= self.today,
            )
            .subquery()
        )
        rows = self.session.execute(
            select(ranked.c.matter_id, ranked.c.due_date, ranked.c.title).where(ranked.c.rank == 1)
        ).tuples().all()
        return {m: (due, title) for m, due, title in rows}

    # --- rows ---

    def _rows(self, found: list[Any]) -> list[MatterRow]:
        ids = [r[0].matter_id for r in found]
        if not ids:
            return []
        mine = self._my_matters(ids)
        unbilled = self._unbilled(ids)
        balances = self._open_balances(ids)
        trust = self._trust(ids)
        deadlines = self._next_deadlines(ids)
        result: list[MatterRow] = []
        for matter, client_name, attorney_name in found:
            mid: UUID = matter.matter_id
            money = self._sees_money(mid, mine)
            minutes, amount, tracked = unbilled.get(mid, (0, _ZERO, 0))
            due = deadlines.get(mid)
            result.append(
                MatterRow(
                    matter_id=mid,
                    matter_number=matter.matter_number,
                    title=matter.title,
                    client_id=matter.client_id,
                    client_name=client_name,
                    practice_area=matter.practice_area,
                    billing_arrangement=matter.billing_arrangement,
                    status=matter.status,
                    responsible_attorney_id=matter.responsible_attorney_id,
                    responsible_attorney_name=attorney_name,
                    opened_date=matter.opened_date,
                    unbilled_minutes=minutes,
                    unbilled_amount=_money(amount) if money else None,
                    tracked_minutes=tracked,
                    ar_balance=_money(balances.get(mid, (_ZERO, _ZERO, 0))[0]) if money else None,
                    trust_balance=(
                        _money(trust.get(mid, (_ZERO, _ZERO))[0]) if self._sees_trust(mid, mine) else None
                    ),
                    next_deadline_date=due[0] if due else None,
                    next_deadline_title=due[1] if due else None,
                )
            )
        return result

    # --- the list ---

    def list_matters(
        self,
        *,
        q: str | None = None,
        status: str = "OPEN",
        practice_area: str | None = None,
        responsible: UUID | None = None,
        client_id: UUID | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> MatterList:
        """Matters the user may see, by matter number, plus the practice areas among them."""
        if status not in STATUS_FILTERS:
            raise AegisError("INVALID_FILTER", "status must be OPEN, CLOSED or ALL.")
        if limit < 1:
            raise AegisError("INVALID_FILTER", "limit must be at least 1.")
        stmt = self._matter_select()
        if status == "OPEN":
            stmt = stmt.where(Matter.status != "CLOSED")
        elif status == "CLOSED":
            stmt = stmt.where(Matter.status == "CLOSED")
        if q is not None and q.strip():
            pattern = _like(q.strip())
            stmt = stmt.where(
                or_(
                    Matter.matter_number.ilike(pattern, escape="\\"),
                    Matter.title.ilike(pattern, escape="\\"),
                    Client.legal_name.ilike(pattern, escape="\\"),
                    Client.display_name.ilike(pattern, escape="\\"),
                    Matter.claim_number.ilike(pattern, escape="\\"),
                )
            )
        if practice_area:
            stmt = stmt.where(Matter.practice_area == practice_area)
        if responsible is not None:
            stmt = stmt.where(Matter.responsible_attorney_id == responsible)
        if client_id is not None:
            stmt = stmt.where(Matter.client_id == client_id)
        stmt = stmt.order_by(Matter.matter_number, Matter.matter_id).limit(min(limit, MAX_LIMIT))
        found = list(self.session.execute(stmt).all())
        areas = self.session.execute(
            select(Matter.practice_area)
            .where(*self._matter_filters())
            .distinct()
            .order_by(Matter.practice_area)
        ).scalars()
        return MatterList(matters=self._rows(found), practice_areas=list(areas))

    # --- the detail ---

    def get_matter(self, matter_id: UUID) -> MatterDetail:
        found = self._matter_row(matter_id)
        (base,) = self._rows([found])
        matter: Matter = found[0]
        mine = self._my_matters([matter_id])
        money = self._sees_money(matter_id, mine)
        trust_ok = self._sees_trust(matter_id, mine)

        invoice_money = self._invoice_money(matter_id)
        balance, overdue, open_count = self._open_balances([matter_id]).get(matter_id, (_ZERO, _ZERO, 0))
        trust_balance, cleared = self._trust([matter_id]).get(matter_id, (_ZERO, _ZERO))
        terms = self.session.execute(
            select(MatterBillingTerms.trust_apply_consent).where(MatterBillingTerms.matter_id == matter_id)
        ).scalar_one_or_none()
        minimum = EVERGREEN_MINIMUM if terms == "YES" else None
        totals: dict[str, str | None] = {
            "billed_to_date": _money(invoice_money[0]) if money else None,
            "collected_to_date": _money(invoice_money[1]) if money else None,
            "written_off": _money(invoice_money[2]) if money else None,
            "unbilled_amount": base.unbilled_amount,
            "ar_balance": _money(balance) if money else None,
            "ar_overdue": _money(overdue) if money else None,
            "trust_balance": _money(trust_balance) if trust_ok else None,
            "trust_cleared_balance": _money(cleared) if trust_ok else None,
            "trust_minimum": _money(minimum) if trust_ok else None,
        }
        counts = {
            "open_deadlines": self._count(
                DeadlineRow.deadline_id, DeadlineRow.matter_id == matter_id, DeadlineRow.status == "OPEN"
            ),
            "filed_emails": self._count(FiledEmail.email_id, FiledEmail.matter_id == matter_id),
            "open_invoices": open_count,
            "settlements": self._count(
                SettlementStatement.statement_id,
                SettlementStatement.matter_id == matter_id,
                SettlementStatement.status != "VOID",
            ),
        }
        return MatterDetail(
            **{k: getattr(base, k) for k in MatterRow.__dataclass_fields__},
            closed_date=matter.closed_date,
            claim_number=matter.claim_number,
            fee_cap_amount=_money(matter.fee_cap_amount) if money else None,
            contingency_percent=(
                format(matter.contingency_percent.quantize(Decimal("0.01")), "f")
                if matter.contingency_percent is not None
                else None
            ),
            team=self._team(matter_id, money),
            parties=self._parties(matter_id),
            billing_terms=self._billing_terms(matter),
            totals=totals,
            walled=False,
            counts=counts,
        )

    def _count(self, column: Any, *where: Any) -> int:
        return int(self.session.execute(select(func.count(column)).where(*where)).scalar_one())

    def _invoice_money(self, matter_id: UUID) -> tuple[Decimal, Decimal, Decimal]:
        """Billed, collected and written off over the matter's issued or sent invoices."""
        row = self.session.execute(
            select(
                func.coalesce(func.sum(Invoice.total), 0),
                func.coalesce(func.sum(_paid_sq()), 0),
                func.coalesce(
                    func.sum(
                        select(func.coalesce(func.sum(InvoiceAdjustment.amount), 0))
                        .where(
                            InvoiceAdjustment.invoice_id == Invoice.invoice_id,
                            InvoiceAdjustment.kind == "WRITE_OFF",
                        )
                        .correlate(Invoice)
                        .scalar_subquery()
                    ),
                    0,
                ),
            ).where(
                Invoice.firm_id == self.user.firm_id,
                Invoice.matter_id == matter_id,
                Invoice.status.in_(_OPEN_INVOICE),
                Invoice.credit_of_invoice_id.is_(None),
            )
        ).one()
        return to_money(row[0]), to_money(row[1]), to_money(row[2])

    def _team(self, matter_id: UUID, money: bool) -> list[dict[str, Any]]:
        rows = self.session.execute(
            select(MatterTeamMember, User.full_name)
            .join(User, User.user_id == MatterTeamMember.user_id)
            .where(MatterTeamMember.matter_id == matter_id)
            .order_by(
                case((MatterTeamMember.team_role == "RESPONSIBLE", 0), else_=1), User.full_name, User.user_id
            )
        ).all()
        return [
            {
                "user_id": str(member.user_id),
                "name": name,
                "team_role": member.team_role,
                "rate": _money(member.rate_override) if money and member.rate_override is not None else None,
            }
            for member, name in rows
        ]

    def _parties(self, matter_id: UUID) -> list[dict[str, Any]]:
        rows = self.session.execute(
            select(Party.name, MatterParty.role)
            .join(Party, Party.party_id == MatterParty.party_id)
            .where(MatterParty.matter_id == matter_id)
            .order_by(MatterParty.role, Party.name)
        ).tuples().all()
        return [{"name": name, "role": role} for name, role in rows]

    def _billing_terms(self, matter: Matter) -> dict[str, Any]:
        """Arrangement, where its rates come from (MATTER, CLIENT or FIRM), terms and split payers."""
        rule_on = (
            select(RateRuleRow.rule_id)
            .where(RateRuleRow.firm_id == self.user.firm_id, RateRuleRow.matter_id == matter.matter_id)
            .exists()
        )
        client_rule = (
            select(RateRuleRow.rule_id)
            .where(
                RateRuleRow.firm_id == self.user.firm_id,
                RateRuleRow.client_id == matter.client_id,
                RateRuleRow.scope == "CLIENT",
            )
            .exists()
        )
        has_matter, has_client = self.session.execute(select(rule_on, client_rule)).one()
        source = "MATTER" if has_matter else "CLIENT" if has_client else "FIRM"
        terms_days = self.session.execute(
            select(Client.payment_terms_days).where(Client.client_id == matter.client_id)
        ).scalar_one()
        payers = self.session.execute(
            select(func.count()).where(MatterSplitPayer.matter_id == matter.matter_id)
        ).scalar_one()
        return {
            "arrangement": matter.billing_arrangement,
            "rates_source": source,
            "payment_terms_days": int(terms_days),
            "split_payers": int(payers),
        }

    # --- time ---

    def list_time(
        self,
        matter_id: UUID,
        date_from: date | None = None,
        date_to: date | None = None,
        status: str = "ALL",
    ) -> MatterTime:
        """The matter's time entries, newest first. Without ``view_all_time`` only the user's own."""
        if status not in TIME_STATUS_FILTERS:
            raise AegisError("INVALID_FILTER", "status must be ALL, DRAFT, RELEASED or BILLED.")
        self._matter_row(matter_id)
        end = date_to or self.today
        start = date_from or (end - timedelta(days=TIME_WINDOW_DAYS))
        if start > end:
            raise AegisError("INVALID_FILTER", "from must not be after to.")
        money = self._sees_money(matter_id, self._my_matters([matter_id]))
        invoice_number = (
            select(Invoice.invoice_number)
            .join(InvoiceLine, InvoiceLine.invoice_id == Invoice.invoice_id)
            .where(InvoiceLine.time_entry_id == TimeEntry.entry_id, Invoice.status != "VOID")
            .order_by(Invoice.invoice_date.desc(), Invoice.invoice_number.desc())
            .limit(1)
            .correlate(TimeEntry)
            .scalar_subquery()
        )
        stmt = (
            select(TimeEntry, User.full_name, invoice_number.label("invoice_number"))
            .join(User, User.user_id == TimeEntry.timekeeper_id)
            .where(
                TimeEntry.firm_id == self.user.firm_id,
                TimeEntry.matter_id == matter_id,
                TimeEntry.entry_date >= start,
                TimeEntry.entry_date <= end,
            )
            .order_by(TimeEntry.entry_date.desc(), TimeEntry.created_at.desc(), TimeEntry.entry_id)
        )
        if status != "ALL":
            stmt = stmt.where(TimeEntry.status == status)
        if Permission.view_all_time not in self.user.permissions:
            stmt = stmt.where(TimeEntry.timekeeper_id == self.user.user_id)
        entries: list[TimeItem] = []
        minutes = 0
        billable = 0
        amount = _ZERO
        for entry, name, number in self.session.execute(stmt).tuples().all():
            minutes += entry.actual_minutes
            billable += entry.billable_minutes
            if entry.amount is not None:
                amount += to_money(entry.amount)
            entries.append(
                TimeItem(
                    entry_id=entry.entry_id,
                    entry_date=entry.entry_date,
                    timekeeper_name=name,
                    minutes=entry.actual_minutes,
                    billable_minutes=entry.billable_minutes,
                    narrative=entry.narrative,
                    status=entry.status,
                    rate=_money(entry.rate) if money and entry.rate is not None else None,
                    amount=_money(entry.amount) if money and entry.amount is not None else None,
                    invoice_number=number,
                )
            )
        totals = {
            "minutes": minutes,
            "billable_minutes": billable,
            "amount": _money(amount) if money else None,
        }
        return MatterTime(entries=entries, totals=totals)

    # --- invoices ---

    def list_invoices(self, matter_id: UUID) -> MatterInvoices:
        """The matter's numbered invoices (including credit memos and void ones), newest first."""
        self._matter_row(matter_id)
        money = self._sees_money(matter_id, self._my_matters([matter_id]))
        rows = self.session.execute(
            select(Invoice, _paid_sq().label("paid"), _adjusted_sq().label("adjusted"))
            .where(
                Invoice.firm_id == self.user.firm_id,
                Invoice.matter_id == matter_id,
                Invoice.status != "DRAFT",
            )
            .order_by(Invoice.invoice_date.desc(), Invoice.invoice_number.desc(), Invoice.invoice_id)
        ).all()
        items: list[InvoiceItem] = []
        sums = {"total": _ZERO, "paid": _ZERO, "adjusted": _ZERO, "balance": _ZERO}
        for invoice, paid_raw, adjusted_raw in rows:
            total, paid, adjusted = to_money(invoice.total), to_money(paid_raw), to_money(adjusted_raw)
            void = invoice.status == "VOID"
            balance = _ZERO if void else total - paid - adjusted
            if not void:
                sums["total"] += total
                sums["paid"] += paid
                sums["adjusted"] += adjusted
                sums["balance"] += balance
            late = days_overdue(invoice.due_date, self.today) if balance > 0 else 0
            items.append(
                InvoiceItem(
                    invoice_id=invoice.invoice_id,
                    invoice_number=invoice.invoice_number,
                    invoice_date=invoice.invoice_date,
                    due_date=invoice.due_date,
                    total=_money(total) if money else None,
                    paid=_money(paid) if money else None,
                    adjusted=_money(adjusted) if money else None,
                    balance=_money(balance) if money else None,
                    status=invoice.status,
                    days_past_due=late,
                )
            )
        totals = {k: (_money(v) if money else None) for k, v in sums.items()}
        return MatterInvoices(invoices=items, totals=totals)

