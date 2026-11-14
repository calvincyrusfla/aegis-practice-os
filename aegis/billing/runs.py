"""The bill run service: open runs, build pre-bills, review them, move their states, rebuild, close.

A run builds one pre-bill per open matter that has released, unbilled time or expenses (or a due flat
fee or hybrid month) on or before the cut-off. Reviewing changes the stored lines through the pure
helpers of ``aegis.billing.prebill`` (``apply_writedown``, ``exclude_line``, ``include_line``) on a draft
rebuilt from the stored lines, and stores the recomputed totals. Finalizing is done elsewhere.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, exists, func, select, text
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.billing.prebill import (
    ZERO,
    CapStatus,
    DraftLine,
    LineSource,
    PrebillDraft,
    Warning,
    apply_writedown,
    build_prebill,
    exclude_line,
    include_line,
)
from aegis.billing.rows import (
    STORED_WRITEDOWN_REASONS,
    prebill_inputs_from_rows,
    prebill_rows,
    stored_writedown_reason,
)
from aegis.core.ids import uuid7
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.guidelines import Flag
from aegis.models.billing import (
    BillRun,
    Expense,
    Invoice,
    InvoiceLine,
    MatterBillingTerms,
    MatterFeeMilestone,
    MatterSplitPayer,
    Prebill,
    PrebillLine,
)
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import User
from aegis.models.time import TimeEntry
from aegis.time.settings import load_client_settings
from aegis.web.session import SessionUser

__all__ = [
    "REVIEW_STATES",
    "WRITEDOWN_REASON_LABELS",
    "BillRunService",
    "PrebillNotFound",
    "RunNotFound",
    "WrongState",
    "writedown_reasons",
]

REVIEW_STATES = ("BUILT", "ATTORNEY_REVIEW", "READY", "HELD")
_ALL_STATES = (*REVIEW_STATES, "FINALIZED")
_UNFINISHED = ("BUILT", "ATTORNEY_REVIEW", "READY")
_FEE_SOURCES = ("TIME", "FLAT_FEE", "HYBRID_FEE")

WRITEDOWN_REASON_LABELS: dict[str, str] = {
    "COURTESY": "Courtesy discount",
    "INEFFICIENCY": "Inefficiency",
    "CLIENT_GUIDELINE": "Client guideline",
    "RATE_DISCOUNT": "Rate discount",
    "DUPLICATE": "Duplicate entry",
    "NON_BILLABLE_WORK": "Non-billable work",
    "OTHER": "Other",
}

# Stored write-down reasons mapped to the reasons the pre-bill engine knows.
_ENGINE_REASON: dict[str, str] = {
    "COURTESY": "COURTESY",
    "INEFFICIENCY": "BILLING_JUDGMENT",
    "CLIENT_GUIDELINE": "GUIDELINE_VIOLATION",
    "RATE_DISCOUNT": "RATE_ADJUSTMENT",
    "DUPLICATE": "DUPLICATE_WORK",
    "NON_BILLABLE_WORK": "TRAINING_TIME",
    "OTHER": "OTHER",
}


def writedown_reasons() -> list[dict[str, str]]:
    return [{"code": code, "label": label} for code, label in WRITEDOWN_REASON_LABELS.items()]


class RunNotFound(NotFound):
    def __init__(self) -> None:
        super().__init__("RUN_NOT_FOUND", "That bill run does not exist. Reload the list and try again.")


class PrebillNotFound(NotFound):
    def __init__(self) -> None:
        super().__init__("PREBILL_NOT_FOUND", "That pre-bill does not exist. Reload the run and try again.")


class WrongState(AegisError):
    def __init__(self, message: str) -> None:
        super().__init__("WRONG_STATE", message)


def _money(value: Decimal | None) -> str:
    return f"{(value if value is not None else ZERO):.2f}"


def _now() -> datetime:
    return datetime.now(UTC)


def _flags(data: Sequence[Mapping[str, Any]]) -> tuple[Flag, ...]:
    return tuple(
        Flag(
            rule_id=str(f["rule_id"]),
            severity=f.get("severity", "WARN"),
            message=str(f.get("message", "")),
            field=f.get("field", "narrative"),
            suggestion=f.get("suggestion"),
        )
        for f in data
        if "rule_id" in f
    )


def _cap_json(cap: Decimal, billed: Decimal, net_fees: Decimal) -> dict[str, Any]:
    total = billed + net_fees
    return {
        "cap": _money(cap),
        "percent": int(total * 100 // cap) if cap > 0 else 0,
        "over_amount": _money(max(total - cap, ZERO)),
    }


class BillRunService:
    def __init__(self, session: Session, user: SessionUser, is_demo: bool = False) -> None:
        self.session = session
        self.user = user
        self.is_demo = is_demo

    # --- permissions ---

    def _can(self, permission: Permission) -> bool:
        return permission in self.user.permissions

    def _deny(self, action: str) -> PermissionDenied:
        return PermissionDenied(
            "PERMISSION_DENIED",
            f"You don't have permission to {action}. Ask a managing partner to change your role.",
        )

    def _need_manager(self, action: str) -> None:
        if not self._can(Permission.run_bill_runs):
            raise self._deny(action)

    def _need_reader(self) -> None:
        if not (self._can(Permission.run_bill_runs) or self._can(Permission.review_prebills)):
            raise self._deny("see bill runs")

    def _is_reviewer(self, prebill: Prebill) -> bool:
        return self._can(Permission.review_prebills) and prebill.reviewer_id == self.user.user_id

    def _authorize(self, prebill: Prebill, action: str) -> None:
        require_matter_access(self.session, self.user.user_id, prebill.matter_id)
        if not (self._can(Permission.run_bill_runs) or self._is_reviewer(prebill)):
            raise self._deny(action)

    # --- loading ---

    def _load_run(self, run_id: UUID) -> BillRun:
        run = self.session.get(BillRun, run_id)
        if run is None or run.firm_id != self.user.firm_id:
            raise RunNotFound
        return run

    def _load_prebill(self, prebill_id: UUID) -> tuple[Prebill, BillRun]:
        prebill = self.session.get(Prebill, prebill_id)
        if prebill is None or prebill.firm_id != self.user.firm_id:
            raise PrebillNotFound
        return prebill, self._load_run(prebill.bill_run_id)

    def _stored_lines(self, prebill_id: UUID) -> list[PrebillLine]:
        return list(
            self.session.scalars(
                select(PrebillLine)
                .where(PrebillLine.prebill_id == prebill_id)
                .order_by(PrebillLine.sort_order, PrebillLine.line_id)
            )
        )

    def _visible_prebills(self, run_id: UUID) -> list[Prebill]:
        stmt = (
            select(Prebill)
            .join(Matter, Matter.matter_id == Prebill.matter_id)
            .where(Prebill.bill_run_id == run_id, visible_matters_clause(self.user.user_id))
            .order_by(Matter.matter_number, Prebill.prebill_id)
        )
        if not self._can(Permission.run_bill_runs):
            stmt = stmt.where(Prebill.reviewer_id == self.user.user_id)
        return list(self.session.scalars(stmt))

    def _billed_fees(self, matter_ids: Sequence[UUID]) -> dict[UUID, Decimal]:
        if not matter_ids:
            return {}
        rows = self.session.execute(
            select(Invoice.matter_id, func.coalesce(func.sum(Invoice.fees_total), 0))
            .where(Invoice.matter_id.in_(matter_ids), Invoice.status.in_(("ISSUED", "SENT")))
            .group_by(Invoice.matter_id)
        )
        return {matter_id: to_money(total) for matter_id, total in rows}

    # --- building ---

    def _build_draft(self, matter: Matter, run: BillRun) -> PrebillDraft:
        sid = self.session
        terms_row = sid.get(MatterBillingTerms, matter.matter_id)
        terms_dict: dict[str, Any] | None = None
        if terms_row is not None:
            terms_dict = {
                "flat_fee_amount": terms_row.flat_fee_amount,
                "flat_fee_bill_on": terms_row.flat_fee_bill_on,
                "hybrid_monthly_amount": terms_row.hybrid_monthly_amount,
                "hybrid_included_minutes": terms_row.hybrid_included_minutes,
                "budget_amount": terms_row.budget_amount,
            }
        time_rows = [
            {
                "entry_id": t.entry_id,
                "entry_date": t.entry_date,
                "timekeeper_id": t.timekeeper_id,
                "billable_minutes": t.billable_minutes,
                "rate": t.rate,
                "amount": t.amount,
                "narrative": t.narrative,
                "task_code": t.task_code,
                "activity_code": t.activity_code,
                "is_billable": t.is_billable,
                "guideline_flags": t.guideline_flags,
                "timekeeper_name": name,
                "timekeeper_class": tk_class,
            }
            for t, name, tk_class in sid.execute(
                select(TimeEntry, User.full_name, User.timekeeper_class)
                .join(User, User.user_id == TimeEntry.timekeeper_id)
                .where(
                    TimeEntry.matter_id == matter.matter_id,
                    TimeEntry.status == "RELEASED",
                    TimeEntry.entry_date <= run.cut_off,
                )
                .order_by(TimeEntry.entry_date, TimeEntry.created_at, TimeEntry.entry_id)
            ).tuples()
        ]
        expense_rows = [
            {
                "expense_id": e.expense_id,
                "expense_date": e.expense_date,
                "description": e.description,
                "quantity": e.quantity,
                "unit_cost": e.unit_cost,
                "amount": e.amount,
                "expense_code": e.expense_code,
                "is_billable": e.is_billable,
            }
            for e in sid.scalars(
                select(Expense)
                .where(
                    Expense.matter_id == matter.matter_id,
                    Expense.status == "RELEASED",
                    Expense.expense_date <= run.cut_off,
                )
                .order_by(Expense.expense_date, Expense.created_at, Expense.expense_id)
            )
        ]
        milestone_rows = [
            {
                "milestone_id": m.milestone_id,
                "description": m.description,
                "amount": m.amount,
                "sequence": m.sequence,
                "completed_on": m.completed_on,
                "billed_invoice_id": m.billed_invoice_id,
            }
            for m in sid.scalars(
                select(MatterFeeMilestone).where(MatterFeeMilestone.matter_id == matter.matter_id)
            )
        ]
        flat_billed = bool(
            sid.execute(
                select(
                    exists().where(
                        InvoiceLine.invoice_id == Invoice.invoice_id,
                        Invoice.matter_id == matter.matter_id,
                        Invoice.status.in_(("ISSUED", "SENT")),
                        InvoiceLine.source == "FLAT_FEE",
                    )
                )
            ).scalar_one()
        )
        billed = self._billed_fees([matter.matter_id]).get(matter.matter_id, ZERO)
        terms, time_items, expense_items = prebill_inputs_from_rows(
            {"billing_arrangement": matter.billing_arrangement, "fee_cap_amount": matter.fee_cap_amount},
            terms_dict,
            time_rows,
            expense_rows,
            milestone_rows,
            billed,
            flat_fee_already_billed=flat_billed,
        )
        settings = load_client_settings(sid, matter.client_id)
        return build_prebill(
            run.period_start, run.cut_off, terms, time_items, expense_items, settings.guideline_set
        )

    def _store_new_prebill(self, matter: Matter, run: BillRun, draft: PrebillDraft) -> Prebill:
        prebill_row, line_rows = prebill_rows(
            self.user.firm_id, run.bill_run_id, matter.matter_id, matter.responsible_attorney_id,
            draft, "BUILT", uuid7,
        )
        prebill = Prebill(**prebill_row)
        self.session.add(prebill)
        self.session.flush()
        self.session.add_all(PrebillLine(**row) for row in line_rows)
        self.session.flush()
        return prebill

    def open_run(
        self,
        cut_off: date,
        period_start: date | None = None,
        name: str | None = None,
        matter_ids: Sequence[UUID] | None = None,
    ) -> dict[str, Any]:
        """Start a run and build a pre-bill for every open matter with something to bill."""
        self._need_manager("open a bill run")
        start = period_start or cut_off.replace(day=1)
        if start > cut_off:
            raise AegisError("INVALID_RANGE", "The period start is after the cut-off date. Swap the dates.")
        title = (name or "").strip() or f"{cut_off:%B %Y} run"
        stmt = (
            select(Matter)
            .where(
                Matter.firm_id == self.user.firm_id,
                Matter.status == "OPEN",
                visible_matters_clause(self.user.user_id),
            )
            .order_by(Matter.matter_number)
        )
        if matter_ids is not None:
            stmt = stmt.where(Matter.matter_id.in_(list(matter_ids)))
        skipped: list[dict[str, str]] = []
        with with_reason(self.session, f"Opened bill run {title}"):
            run = BillRun(
                firm_id=self.user.firm_id,
                name=title,
                period_start=start,
                cut_off=cut_off,
                status="OPEN",
                created_by=self.user.user_id,
            )
            self.session.add(run)
            self.session.flush()
            for matter in self.session.scalars(stmt).all():
                other = self.session.execute(
                    select(BillRun.name)
                    .join(Prebill, Prebill.bill_run_id == BillRun.bill_run_id)
                    .where(
                        Prebill.matter_id == matter.matter_id,
                        BillRun.status.in_(("OPEN", "FINALIZING")),
                        BillRun.bill_run_id != run.bill_run_id,
                    )
                    .limit(1)
                ).scalar_one_or_none()
                if other is not None:
                    skipped.append(
                        {
                            "matter_id": str(matter.matter_id),
                            "matter_number": matter.matter_number,
                            "code": "PREBILL_EXISTS",
                            "message": f"{matter.matter_number} already has a pre-bill in the open run "
                            f"'{other}'. Finalize or close that run first.",
                        }
                    )
                    continue
                draft = self._build_draft(matter, run)
                if not any(line.included for line in draft.lines):
                    continue
                self._store_new_prebill(matter, run, draft)
        detail = self.run_detail(run.bill_run_id)
        detail["skipped"] = skipped
        return detail

    # --- JSON ---

    def _counts_and_totals(self, prebills: Sequence[Prebill]) -> tuple[dict[str, int], dict[str, str]]:
        counts = dict.fromkeys(_ALL_STATES, 0)
        fees = expenses = adjustments = total = ZERO
        for p in prebills:
            counts[p.state] += 1
            fees += p.fees_total
            expenses += p.expenses_total
            adjustments += p.adjustments_total
            total += p.total
        return counts, {
            "fees": _money(fees),
            "expenses": _money(expenses),
            "adjustments": _money(adjustments),
            "total": _money(total),
        }

    def _run_head(self, run: BillRun, prebills: Sequence[Prebill]) -> dict[str, Any]:
        counts, totals = self._counts_and_totals(prebills)
        creator = self.session.execute(
            select(User.full_name).where(User.user_id == run.created_by)
        ).scalar_one_or_none()
        return {
            "run_id": str(run.bill_run_id),
            "name": run.name,
            "period_start": run.period_start.isoformat(),
            "cut_off": run.cut_off.isoformat(),
            "status": run.status,
            "created_by_name": creator,
            "counts": counts,
            "totals": totals,
        }

    def list_runs(self) -> list[dict[str, Any]]:
        self._need_reader()
        runs = self.session.scalars(
            select(BillRun)
            .where(BillRun.firm_id == self.user.firm_id)
            .order_by(BillRun.cut_off.desc(), BillRun.created_at.desc(), BillRun.bill_run_id)
        ).all()
        return [self._run_head(run, self._visible_prebills(run.bill_run_id)) for run in runs]

    def _unreleased_time(self, run: BillRun) -> list[dict[str, Any]]:
        minutes = func.sum(TimeEntry.actual_minutes)
        rows = self.session.execute(
            select(TimeEntry.timekeeper_id, User.full_name, TimeEntry.entry_date, minutes)
            .join(User, User.user_id == TimeEntry.timekeeper_id)
            .join(Matter, Matter.matter_id == TimeEntry.matter_id)
            .where(
                TimeEntry.firm_id == self.user.firm_id,
                TimeEntry.status == "DRAFT",
                TimeEntry.entry_date <= run.cut_off,
                visible_matters_clause(self.user.user_id),
            )
            .group_by(TimeEntry.timekeeper_id, User.full_name, TimeEntry.entry_date)
            .order_by(User.full_name, TimeEntry.entry_date)
        ).all()
        return [
            {
                "timekeeper_id": str(timekeeper_id),
                "timekeeper_name": name,
                "date": entry_date.isoformat(),
                "minutes": int(total),
            }
            for timekeeper_id, name, entry_date, total in rows
        ]

    def run_detail(self, run_id: UUID) -> dict[str, Any]:
        self._need_reader()
        run = self._load_run(run_id)
        prebills = self._visible_prebills(run_id)
        detail = self._run_head(run, prebills)
        detail["unreleased_time"] = self._unreleased_time(run)
        detail["prebills"] = self._summaries(prebills)
        return detail

    def _summaries(self, prebills: Sequence[Prebill]) -> list[dict[str, Any]]:
        if not prebills:
            return []
        matter_ids = [p.matter_id for p in prebills]
        matters = {
            row.matter_id: row
            for row in self.session.execute(
                select(
                    Matter.matter_id,
                    Matter.matter_number,
                    Matter.title,
                    Matter.client_id,
                    Matter.fee_cap_amount,
                    func.coalesce(Client.display_name, Client.legal_name).label("client_name"),
                )
                .join(Client, Client.client_id == Matter.client_id)
                .where(Matter.matter_id.in_(matter_ids))
            )
        }
        reviewers = {p.reviewer_id for p in prebills if p.reviewer_id is not None}
        names: dict[UUID, str] = {}
        if reviewers:
            names = dict(
                self.session.execute(select(User.user_id, User.full_name).where(User.user_id.in_(reviewers)))
                .tuples()
                .all()
            )
        splits: dict[UUID, list[dict[str, str]]] = {}
        for row in self.session.execute(
            select(
                MatterSplitPayer.matter_id,
                MatterSplitPayer.client_id,
                MatterSplitPayer.percent,
                func.coalesce(Client.display_name, Client.legal_name),
            )
            .join(Client, Client.client_id == MatterSplitPayer.client_id)
            .where(MatterSplitPayer.matter_id.in_(matter_ids))
            .order_by(MatterSplitPayer.is_primary.desc(), MatterSplitPayer.percent.desc(), Client.legal_name)
        ):
            splits.setdefault(row[0], []).append(
                {"client_id": str(row[1]), "client_name": row[3], "percent": _money(row[2])}
            )
        net = {
            prebill_id: total
            for prebill_id, total in self.session.execute(
                select(
                    PrebillLine.prebill_id,
                    func.coalesce(func.sum(PrebillLine.amount - PrebillLine.writedown_amount), 0),
                )
                .where(
                    PrebillLine.prebill_id.in_([p.prebill_id for p in prebills]),
                    PrebillLine.included.is_(True),
                    PrebillLine.source.in_(_FEE_SOURCES),
                )
                .group_by(PrebillLine.prebill_id)
            )
        }
        billed = self._billed_fees(matter_ids)
        result: list[dict[str, Any]] = []
        for p in prebills:
            m = matters[p.matter_id]
            cap: dict[str, Any] | None = None
            if p.state == "FINALIZED":
                stored = next((w.get("cap") for w in p.warnings if isinstance(w.get("cap"), dict)), None)
                if stored is not None:
                    cap = {k: stored[k] for k in ("cap", "percent", "over_amount") if k in stored}
            elif m.fee_cap_amount is not None:
                cap = _cap_json(
                    m.fee_cap_amount, billed.get(p.matter_id, ZERO), to_money(net.get(p.prebill_id, 0))
                )
            payers = splits.get(p.matter_id) or [
                {"client_id": str(m.client_id), "client_name": m.client_name, "percent": "100.00"}
            ]
            available = self.session.execute(
                text("SELECT available FROM aegis_trust_available(:m)"), {"m": p.matter_id}
            ).scalar_one_or_none()
            result.append(
                {
                    "prebill_id": str(p.prebill_id),
                    "matter_id": str(p.matter_id),
                    "matter_number": m.matter_number,
                    "matter_title": m.title,
                    "client_name": m.client_name,
                    "reviewer_id": None if p.reviewer_id is None else str(p.reviewer_id),
                    "reviewer_name": None if p.reviewer_id is None else names.get(p.reviewer_id),
                    "state": p.state,
                    "fees_total": _money(p.fees_total),
                    "expenses_total": _money(p.expenses_total),
                    "adjustments_total": _money(p.adjustments_total),
                    "total": _money(p.total),
                    "flag_count": p.flag_count,
                    "warnings": [{"code": w["code"], "message": w["message"]} for w in p.warnings],
                    "cap": cap,
                    "split": payers,
                    "trust_available": _money(None if available is None else to_money(available)),
                }
            )
        return result

    def _line_json(self, prebill_id: UUID) -> list[dict[str, Any]]:
        rows = self.session.execute(
            select(
                PrebillLine,
                User.full_name,
                TimeEntry.task_code,
                TimeEntry.activity_code,
                Expense.expense_code,
            )
            .outerjoin(TimeEntry, TimeEntry.entry_id == PrebillLine.time_entry_id)
            .outerjoin(User, User.user_id == TimeEntry.timekeeper_id)
            .outerjoin(Expense, Expense.expense_id == PrebillLine.expense_id)
            .where(PrebillLine.prebill_id == prebill_id)
            .order_by(PrebillLine.sort_order, PrebillLine.line_id)
        ).all()
        return [
            {
                "line_id": str(line.line_id),
                "source": line.source,
                "line_date": line.line_date.isoformat(),
                "timekeeper_name": name,
                "description": line.description,
                "edited_description": line.edited_description,
                "task_code": task_code,
                "activity_code": activity_code,
                "expense_code": expense_code,
                "quantity": f"{line.quantity:.2f}",
                "rate": None if line.rate is None else f"{line.rate:.4f}",
                "amount": _money(line.amount),
                "included": line.included,
                "writedown_amount": _money(line.writedown_amount),
                "writedown_reason": line.writedown_reason,
                "writedown_note": line.writedown_note,
                "flags": [
                    {
                        "rule_id": f.get("rule_id"),
                        "severity": f.get("severity"),
                        "message": f.get("message"),
                        "field": f.get("field"),
                        "suggestion": f.get("suggestion"),
                    }
                    for f in line.flags
                ],
            }
            for line, name, task_code, activity_code, expense_code in rows
        ]

    def prebill_detail(self, prebill_id: UUID) -> dict[str, Any]:
        self._need_reader()
        prebill, _run = self._load_prebill(prebill_id)
        self._authorize(prebill, "see this pre-bill")
        detail = self._summaries([prebill])[0]
        detail["lines"] = self._line_json(prebill_id)
        return detail

    # --- reviewing ---

    def _editable(self, prebill_id: UUID, action: str) -> tuple[Prebill, BillRun]:
        prebill, run = self._load_prebill(prebill_id)
        self._authorize(prebill, action)
        if prebill.state == "FINALIZED":
            raise WrongState("This pre-bill is finalized and can no longer be changed.")
        if run.status != "OPEN":
            raise WrongState("This bill run is no longer open, so its pre-bills cannot be changed.")
        return prebill, run

    def _stored_draft(self, prebill: Prebill, lines: Sequence[PrebillLine]) -> PrebillDraft:
        matter = self.session.get(Matter, prebill.matter_id)
        assert matter is not None
        billed = self._billed_fees([prebill.matter_id]).get(prebill.matter_id, ZERO)
        terms = self.session.get(MatterBillingTerms, prebill.matter_id)
        cap = None
        if matter.fee_cap_amount is not None and matter.fee_cap_amount > 0:
            cap = CapStatus(to_money(matter.fee_cap_amount), billed, ZERO, 0, ZERO)
        budget = None
        if terms is not None and terms.budget_amount is not None and terms.budget_amount > 0:
            budget = CapStatus(to_money(terms.budget_amount), billed, ZERO, 0, ZERO)
        return PrebillDraft(
            lines=[
                DraftLine(
                    source=cast(LineSource, line.source),
                    ref_id=line.line_id,
                    line_date=line.line_date,
                    description=line.description,
                    quantity=line.quantity,
                    rate=line.rate,
                    amount=line.amount,
                    included=line.included,
                    writedown_amount=line.writedown_amount,
                    writedown_reason=line.writedown_reason,
                    flags=_flags(line.flags),
                    sort_order=line.sort_order,
                    writedown_note=line.writedown_note,
                )
                for line in lines
            ],
            fees_total=ZERO,
            expenses_total=ZERO,
            adjustments_total=ZERO,
            total=ZERO,
            warnings=[Warning(w["code"], w["message"]) for w in prebill.warnings],
            cap_status=cap,
            budget_status=budget,
        )

    def _apply_totals(self, prebill: Prebill, draft: PrebillDraft) -> None:
        row, _ = prebill_rows(
            prebill.firm_id, prebill.bill_run_id, prebill.matter_id, prebill.reviewer_id,
            draft, prebill.state, uuid7,
        )
        for key in ("fees_total", "expenses_total", "adjustments_total", "total", "flag_count", "warnings"):
            setattr(prebill, key, row[key])

    def _change_line(
        self,
        prebill_id: UUID,
        line_id: UUID,
        action: str,
        reason: str,
        change: Callable[[PrebillDraft], PrebillDraft],
        code: str,
    ) -> dict[str, Any]:
        prebill, _run = self._editable(prebill_id, action)
        lines = self._stored_lines(prebill_id)
        if line_id not in {line.line_id for line in lines}:
            raise NotFound("LINE_NOT_FOUND", "That line is not on this pre-bill. Reload the pre-bill.")
        try:
            draft = change(self._stored_draft(prebill, lines))
        except ValueError as exc:
            raise AegisError(code, str(exc)) from None
        with with_reason(self.session, reason):
            for stored, new in zip(lines, draft.lines, strict=True):
                stored.included = new.included
                stored.writedown_amount = new.writedown_amount
                stored.writedown_reason = stored_writedown_reason(new.writedown_reason)
                stored.writedown_note = new.writedown_note
            self._apply_totals(prebill, draft)
            self.session.flush()
        self.session.refresh(prebill)
        return self.prebill_detail(prebill_id)

    def writedown(
        self,
        prebill_id: UUID,
        line_id: UUID,
        amount: Decimal | int | str,
        reason: str | None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Write a line down by ``amount`` with a reason code (replacing an earlier write-down)."""
        code = (reason or "").strip().upper()
        if not code:
            raise AegisError(
                "WRITEDOWN_REASON_REQUIRED", "Choose a reason for the write-down (see /writedown-reasons)."
            )
        if code not in STORED_WRITEDOWN_REASONS:
            raise AegisError(
                "INVALID_WRITEDOWN_REASON",
                f"'{reason}' is not a write-down reason. Use one of: {', '.join(STORED_WRITEDOWN_REASONS)}.",
            )
        try:
            cents = to_money(amount)
        except (TypeError, ValueError, ArithmeticError):
            raise AegisError("INVALID_WRITEDOWN", "The write-down must be an amount such as 25.00.") from None
        return self._change_line(
            prebill_id,
            line_id,
            "write down lines on this pre-bill",
            f"Wrote down a pre-bill line ({code})",
            lambda d: apply_writedown(d, line_id, cents, _ENGINE_REASON[code], note),
            "INVALID_WRITEDOWN",
        )

    def exclude_line(self, prebill_id: UUID, line_id: UUID) -> dict[str, Any]:
        return self._change_line(
            prebill_id,
            line_id,
            "change lines on this pre-bill",
            "Excluded a pre-bill line",
            lambda d: exclude_line(d, line_id),
            "INVALID_CHANGE",
        )

    def include_line(self, prebill_id: UUID, line_id: UUID) -> dict[str, Any]:
        return self._change_line(
            prebill_id,
            line_id,
            "change lines on this pre-bill",
            "Included a pre-bill line",
            lambda d: include_line(d, line_id),
            "INVALID_CHANGE",
        )

    def edit_description(self, prebill_id: UUID, line_id: UUID, description: str | None) -> dict[str, Any]:
        """Set the description shown on the invoice for a line; empty text goes back to the original."""
        prebill, _run = self._editable(prebill_id, "change lines on this pre-bill")
        line = self.session.get(PrebillLine, line_id)
        if line is None or line.prebill_id != prebill_id:
            raise NotFound("LINE_NOT_FOUND", "That line is not on this pre-bill. Reload the pre-bill.")
        with with_reason(self.session, "Edited a pre-bill line description"):
            line.edited_description = (description or "").strip() or None
            self.session.flush()
        return self.prebill_detail(prebill.prebill_id)

    def set_state(self, prebill_id: UUID, state: str) -> dict[str, Any]:
        """Move a pre-bill between BUILT, ATTORNEY_REVIEW, READY and HELD."""
        if state not in REVIEW_STATES:
            raise AegisError(
                "INVALID_STATE",
                f"'{state}' is not a state you can set. Use one of: {', '.join(REVIEW_STATES)}.",
            )
        prebill, _run = self._editable(prebill_id, "move this pre-bill")
        with with_reason(self.session, f"Moved a pre-bill to {state}"):
            prebill.state = state
            prebill.reviewed_at = _now() if state == "READY" else None
            self.session.flush()
        self.session.refresh(prebill)
        return self.prebill_detail(prebill_id)

    def rebuild(self, prebill_id: UUID) -> dict[str, Any]:
        """Build the pre-bill again from current data, keeping write-downs, exclusions and edits."""
        prebill, run = self._editable(prebill_id, "rebuild this pre-bill")
        matter = self.session.get(Matter, prebill.matter_id)
        assert matter is not None
        kept: dict[UUID, PrebillLine] = {}
        for old in self._stored_lines(prebill_id):
            ref = old.time_entry_id or old.expense_id
            if ref is not None:
                kept[ref] = old
        draft = self._build_draft(matter, run)
        refs = [line.ref_id for line in draft.lines if isinstance(line.ref_id, UUID)]
        for ref in refs:
            previous = kept.get(ref)
            current = next(x for x in draft.lines if x.ref_id == ref)
            if previous is not None and not previous.included and current.included and current.amount != 0:
                draft = exclude_line(draft, ref)
        for ref in refs:
            previous = kept.get(ref)
            current = next(x for x in draft.lines if x.ref_id == ref)
            if (
                previous is None
                or previous.writedown_reason is None
                or previous.writedown_amount <= 0
                or not current.included
            ):
                continue
            try:
                draft = apply_writedown(
                    draft,
                    ref,
                    min(previous.writedown_amount, current.amount),
                    _ENGINE_REASON[previous.writedown_reason],
                    previous.writedown_note,
                )
            except ValueError:
                continue
        edited = {ref: line.edited_description for ref, line in kept.items()}
        with with_reason(self.session, "Rebuilt a pre-bill from current data"):
            self.session.execute(delete(PrebillLine).where(PrebillLine.prebill_id == prebill_id))
            _row, line_rows = prebill_rows(
                prebill.firm_id, prebill.bill_run_id, prebill.matter_id, prebill.reviewer_id,
                draft, "BUILT", uuid7,
            )
            for row in line_rows:
                row["prebill_id"] = prebill_id
                ref = row["time_entry_id"] or row["expense_id"]
                row["edited_description"] = edited.get(ref) if ref is not None else None
            self.session.add_all(PrebillLine(**row) for row in line_rows)
            prebill.state = "BUILT"
            prebill.reviewed_at = None
            self._apply_totals(prebill, draft)
            self.session.flush()
        self.session.refresh(prebill)
        return self.prebill_detail(prebill_id)

    # --- closing ---

    def close_run(self, run_id: UUID) -> dict[str, Any]:
        """Close a run once every pre-bill is finalized or held; held items stay unbilled."""
        self._need_manager("close a bill run")
        run = self._load_run(run_id)
        if run.status != "OPEN":
            raise WrongState(f"This bill run is {run.status.lower()}, so it cannot be closed.")
        unfinished = self.session.execute(
            select(func.count())
            .select_from(Prebill)
            .where(Prebill.bill_run_id == run_id, Prebill.state.in_(_UNFINISHED))
        ).scalar_one()
        if unfinished:
            raise AegisError(
                "RUN_NOT_CLOSABLE",
                f"{unfinished} pre-bill(s) are still being built or reviewed. Finalize them or put "
                "them on hold, then close the run.",
            )
        with with_reason(self.session, "Closed bill run"):
            run.status = "CLOSED"
            run.closed_at = _now()
            self.session.flush()
        self.session.refresh(run)
        return self.run_detail(run_id)
