"""Demo portal accounts, portal activity (showcase S9) and filed emails (docs/demo-edition.md 7.3.3).

- Portal accounts: the client of the A-12 off-cycle invoice (S9) and 8 other clients get ACTIVE
  accounts for their primary contact, invited between A-200 and A-30 by the bookkeeper and activated
  one day later. 3 more clients are INVITED: a token hash is set and they have no activity.
- Portal activity: a few visits per active account over the last 60 days at work hours firm time,
  each a sign-in followed by views of the client's sent invoices or trust statements. Showcase S9:
  the S9 client signs in on A-2 at 15:19 firm time and views the A-12 invoice at 15:20. That is the
  only view of the A-12 invoice, and the S9 account has no other visit on A-2.
- Filed emails: every OPEN EMAIL activity signal dated A gets the email behind it, filed to the
  signal's matter by the signal's user, with a body whose length gives the signal's minutes under
  the filing estimate (6 minutes per started 250 words, 6 to 30) where possible. 60 earlier emails
  (H to A-1) have no signal.

No checkout payments are generated. Rows are written directly; no services.
"""

from __future__ import annotations

import hashlib
import itertools
import random
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection

from aegis.demo.billing_history import BillingHistoryData
from aegis.demo.clients import ClientsData
from aegis.demo.dates import FIRM_TIMEZONE, DemoCalendar, local_instant, work_days
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.people import PeopleData
from aegis.demo.time_data import TimeData
from aegis.demo.trust_history import TrustHistoryData
from aegis.email_filing.match import MINUTES_PER_BLOCK, WORDS_PER_BLOCK, estimate_minutes
from aegis.models import metadata

Row = dict[str, Any]

INVITER_INITIALS = "VL"
S9_OFFSET = -12
S9_VIEW_OFFSET = -2
S9_VIEW_HOUR = 15
S9_VIEW_MINUTE = 20
OTHER_ACTIVE_COUNT = 8
INVITED_COUNT = 3
INVITE_FIRST_OFFSET = -200
INVITE_LAST_OFFSET = -30
INVITED_ONLY_FIRST_OFFSET = -25
INVITED_ONLY_LAST_OFFSET = -3
ACTIVITY_DAYS = 60
EARLIER_EMAIL_COUNT = 60
MESSAGE_DOMAIN = "example.com"

_ZONE = ZoneInfo(FIRM_TIMEZONE)

_SENTENCES = (
    "Thank you for the update on where things stand.",
    "We reviewed the documents you sent over and have a few questions about the dates.",
    "Could you confirm whether the figures in the second schedule are final?",
    "Our team met yesterday and agreed that we should move forward as you suggested.",
    "Please let us know if the proposed timeline still works on your side.",
    "We would like to keep the costs within the budget we discussed at the start.",
    "The other side has not yet replied to our last letter, so we are waiting on them.",
    "I have attached nothing further for now, but more papers should follow next week.",
    "Our accounts team asked whether the invoice reference can be added to the payment.",
    "We are happy to make ourselves available for a call on Thursday or Friday afternoon.",
    "There was some confusion internally about who should sign the final version.",
    "If anything in the draft is unclear, we would rather raise it now than later.",
    "The board will meet at the end of the month and expects a short summary from you.",
    "We found two more emails from last spring that may be relevant to the timeline.",
    "Please treat the attached notes as confidential and for your review only.",
    "We understand the hearing date may move and would appreciate an early warning.",
    "Our insurer asked for a brief report on the likely outcome and the expected costs.",
    "The witness we mentioned earlier is willing to speak with you next week.",
    "We have checked our records and can confirm that the delivery took place in March.",
    "Let us know what else you need from us to keep things moving.",
)
_EARLIER_TOPICS = (
    "documents for the file",
    "questions on the draft agreement",
    "update on the schedule",
    "invoice question",
    "witness availability",
    "board summary",
    "records from last spring",
    "next steps",
    "call next week",
    "signed copies",
    "insurer report",
    "comments on the latest draft",
)
_ATTACHMENTS = (
    ("Signed letter.pdf", "application/pdf"),
    ("Schedule of dates.pdf", "application/pdf"),
    ("Board notes.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("Delivery records.pdf", "application/pdf"),
)


@dataclass(frozen=True)
class PortalData:
    portal_accounts: list[Row] = field(default_factory=list)
    portal_activity: list[Row] = field(default_factory=list)
    filed_emails: list[Row] = field(default_factory=list)


def target_minutes(measured_minutes: int) -> int:
    """The minutes a filed email can give for a signal: measured minutes rounded up to 6, in 6..30.

    The body length is then chosen so that ``estimate_minutes`` of its word count gives exactly this.
    """
    blocks = -(-max(measured_minutes, 0) // MINUTES_PER_BLOCK)
    return estimate_minutes(blocks * WORDS_PER_BLOCK)


def _word_target(rng: random.Random, minutes: int) -> int:
    blocks = minutes // MINUTES_PER_BLOCK
    if blocks <= 1:
        return rng.randint(60, WORDS_PER_BLOCK - 10)
    return rng.randint(WORDS_PER_BLOCK * (blocks - 1) + 20, WORDS_PER_BLOCK * blocks - 10)


def _body(rng: random.Random, words: int, recipient: str, sender: str) -> str:
    """A plain-text body of exactly ``words`` words (split on whitespace)."""
    greeting = f"Dear {recipient.split()[0]},"
    closing = f"Best regards,\n{sender}"
    need = words - len(greeting.split()) - len(closing.split())
    if need < 1:
        raise ValueError("The email body is too short for a greeting and a closing")
    paragraphs: list[str] = []
    current: list[str] = []
    used = 0
    size = rng.randint(3, 5)
    while used < need:
        sentence = rng.choice(_SENTENCES).split()
        taken = sentence[: need - used]
        if len(taken) < len(sentence):
            taken[-1] = taken[-1].rstrip(".,;?") + "."
        used += len(taken)
        current.append(" ".join(taken))
        if len(current) >= size:
            paragraphs.append(" ".join(current))
            current = []
            size = rng.randint(3, 5)
    if current:
        paragraphs.append(" ".join(current))
    body = "\n\n".join([greeting, *paragraphs, closing])
    if len(body.split()) != words:
        raise ValueError("The email body has the wrong length")
    return body


def _local_day(instant: datetime) -> date:
    return instant.astimezone(_ZONE).date()


class _Builder:
    def __init__(
        self,
        seed: int,
        calendar: DemoCalendar,
        people: PeopleData,
        clients: ClientsData,
        time_data: TimeData,
        billing_history: BillingHistoryData,
        trust_history: TrustHistoryData,
    ) -> None:
        self.seed = seed
        self.rng = module_rng(seed, "portal_history")
        self.id_rng = module_rng(seed, "portal_history.ids")
        self.calendar = calendar
        self.people = people
        self.clients = clients
        self.time_data = time_data
        self.history = billing_history
        self.trust = trust_history
        self.firm_id = people.firm_id
        self.data = PortalData()
        self._ticks = itertools.count()
        self._messages = itertools.count(1)
        self.users = {u["user_id"]: u for u in people.users}
        self.client_rows = {c["client_id"]: c for c in clients.clients}
        self.matters = {m["matter_id"]: m for m in clients.matters}
        self.primary: dict[uuid.UUID, Row] = {}
        contacts = sorted(clients.client_contacts, key=lambda c: (c["created_at"], str(c["contact_id"])))
        for contact in contacts:
            if contact["is_primary"] and contact["email"] and contact["client_id"] not in self.primary:
                self.primary[contact["client_id"]] = contact
        self.invoices: dict[uuid.UUID, list[Row]] = {}
        for invoice in sorted(
            billing_history.invoices, key=lambda i: (i["invoice_date"], i["invoice_number"])
        ):
            if invoice["status"] == "SENT" and invoice["sent_at"] is not None:
                self.invoices.setdefault(invoice["bill_to_client_id"], []).append(invoice)
        self.trust_first: dict[uuid.UUID, dict[uuid.UUID, date]] = {}
        for entry in trust_history.trust_ledger_entries:
            per_client = self.trust_first.setdefault(entry["client_id"], {})
            day = entry["transaction_date"]
            if entry["matter_id"] not in per_client or day < per_client[entry["matter_id"]]:
                per_client[entry["matter_id"]] = day
        s9 = [
            i
            for i in billing_history.invoices
            if i["bill_run_id"] is None and i["invoice_date"] == calendar.offset(S9_OFFSET)
        ]
        if len(s9) != 1:
            raise ValueError("The off-cycle invoice dated A-12 (showcase S9) is missing")
        self.s9_invoice = s9[0]

    def _new_id(self, instant: datetime) -> uuid.UUID:
        return deterministic_uuid7(instant + timedelta(milliseconds=next(self._ticks)), self.id_rng)

    def _created_day(self, client_id: uuid.UUID) -> date:
        created: datetime = self.client_rows[client_id]["created_at"]
        return _local_day(created)

    # ------------------------------------------------------------------ portal

    def _account(self, client_id: uuid.UUID, invited_at: datetime, active: bool) -> Row:
        contact = self.primary[client_id]
        number = self.client_rows[client_id]["client_number"]
        token = hashlib.sha256(f"demo-portal-invite:{self.seed}:{number}".encode()).hexdigest()
        activated_at = invited_at + timedelta(days=1) if active else None
        row: Row = {
            "account_id": self._new_id(invited_at),
            "firm_id": self.firm_id,
            "client_id": client_id,
            "contact_id": contact["contact_id"],
            "email": contact["email"],
            "display_name": contact["full_name"],
            "status": "ACTIVE" if active else "INVITED",
            "invite_token_hash": None if active else token,
            "invited_by": self.people.user_ids[INVITER_INITIALS],
            "invited_at": invited_at,
            "activated_at": activated_at,
            "last_sign_in_at": None,
            "created_at": invited_at,
            "updated_at": activated_at or invited_at,
        }
        self.data.portal_accounts.append(row)
        return row

    def _invite_instant(self, client_id: uuid.UUID, first: int, last: int) -> datetime:
        low = max(self.calendar.offset(first), self._created_day(client_id) + timedelta(days=1))
        days = work_days(low, self.calendar.offset(last))
        if not days:
            raise ValueError("No day to invite a demo portal client")
        day = self.rng.choice(days)
        return local_instant(day, self.rng.randint(10, 15), self.rng.randrange(60))

    def _activity(self, account: Row, kind: str, object_id: uuid.UUID | None, at: datetime) -> None:
        self.data.portal_activity.append(
            {
                "activity_id": self._new_id(at),
                "firm_id": self.firm_id,
                "account_id": account["account_id"],
                "client_id": account["client_id"],
                "kind": kind,
                "object_id": object_id,
                "occurred_at": at,
            }
        )
        if kind == "SIGN_IN" and (account["last_sign_in_at"] is None or at > account["last_sign_in_at"]):
            account["last_sign_in_at"] = at
            account["updated_at"] = max(account["updated_at"], at)

    def _visits(self, account: Row, skip: date | None) -> None:
        activated: datetime = account["activated_at"]
        low = max(self.calendar.offset(-ACTIVITY_DAYS), _local_day(activated) + timedelta(days=1))
        days = [d for d in work_days(low, self.calendar.offset(-1)) if d != skip]
        count = min(len(days), self.rng.randint(2, 4))
        client_id = account["client_id"]
        s9_id = self.s9_invoice["invoice_id"]
        for day in sorted(self.rng.sample(days, count)):
            signed_in = local_instant(day, self.rng.randint(9, 16), self.rng.randrange(50))
            self._activity(account, "SIGN_IN", None, signed_in)
            choices: list[tuple[str, uuid.UUID]] = [
                ("VIEW_INVOICE", i["invoice_id"])
                for i in self.invoices.get(client_id, [])
                if i["invoice_id"] != s9_id and i["sent_at"] < signed_in
            ]
            choices += [
                ("VIEW_TRUST_STATEMENT", matter_id)
                for matter_id, first in sorted(
                    self.trust_first.get(client_id, {}).items(), key=lambda item: str(item[0])
                )
                if first < day
            ]
            if not choices:
                continue
            at = signed_in
            for kind, object_id in self.rng.sample(choices, min(len(choices), self.rng.randint(1, 2))):
                at += timedelta(minutes=self.rng.randint(1, 4))
                self._activity(account, kind, object_id, at)

    def _portal(self) -> None:
        cutoff = self.calendar.offset(INVITE_LAST_OFFSET - 1)
        s9_client = self.s9_invoice["bill_to_client_id"]
        if s9_client not in self.primary:
            raise ValueError("The S9 client has no primary contact with an email address")
        eligible = sorted(
            (
                c
                for c in self.primary
                if c != s9_client and self._created_day(c) <= cutoff
            ),
            key=lambda c: self.client_rows[c]["client_number"],
        )
        with_invoices = [c for c in eligible if self.invoices.get(c)]
        if len(with_invoices) < OTHER_ACTIVE_COUNT or len(eligible) < OTHER_ACTIVE_COUNT + INVITED_COUNT:
            raise ValueError("Not enough clients for the demo portal accounts")
        active = self.rng.sample(with_invoices, OTHER_ACTIVE_COUNT)
        rest = [c for c in eligible if c not in active]
        invited = self.rng.sample(rest, INVITED_COUNT)

        s9_account = self._account(
            s9_client, self._invite_instant(s9_client, INVITE_FIRST_OFFSET, INVITE_LAST_OFFSET), True
        )
        view_day = self.calendar.offset(S9_VIEW_OFFSET)
        self._visits(s9_account, skip=view_day)
        view_at = local_instant(view_day, S9_VIEW_HOUR, S9_VIEW_MINUTE)
        self._activity(s9_account, "SIGN_IN", None, view_at - timedelta(minutes=1))
        self._activity(s9_account, "VIEW_INVOICE", self.s9_invoice["invoice_id"], view_at)

        for client_id in sorted(active, key=lambda c: self.client_rows[c]["client_number"]):
            invited_at = self._invite_instant(client_id, INVITE_FIRST_OFFSET, INVITE_LAST_OFFSET)
            self._visits(self._account(client_id, invited_at, True), skip=None)
        for client_id in sorted(invited, key=lambda c: self.client_rows[c]["client_number"]):
            invited_at = self._invite_instant(
                client_id, INVITED_ONLY_FIRST_OFFSET, INVITED_ONLY_LAST_OFFSET
            )
            self._account(client_id, invited_at, False)

        self.data.portal_accounts.sort(key=lambda a: (a["invited_at"], str(a["account_id"])))
        self.data.portal_activity.sort(key=lambda a: (a["occurred_at"], str(a["activity_id"])))

    # ------------------------------------------------------------------ filed emails

    def _message_id(self, day: date) -> str:
        return f"<demo-{day:%Y%m%d}-{next(self._messages):04d}@{MESSAGE_DOMAIN}>"

    def _email(
        self,
        *,
        matter_id: uuid.UUID,
        filer_id: uuid.UUID,
        subject: str,
        sent_at: datetime,
        filed_at: datetime,
        words: int,
        signal_id: uuid.UUID | None,
        attachments: list[dict[str, Any]],
    ) -> None:
        matter = self.matters[matter_id]
        contact = self.primary[matter["client_id"]]
        filer = self.users[filer_id]
        body = _body(self.rng, words, filer["full_name"], contact["full_name"])
        self.data.filed_emails.append(
            {
                "email_id": self._new_id(filed_at),
                "firm_id": self.firm_id,
                "matter_id": matter_id,
                "filed_by": filer_id,
                "message_id": self._message_id(_local_day(sent_at)),
                "from_address": contact["email"],
                "from_name": contact["full_name"],
                "to_addresses": [filer["email"]],
                "cc_addresses": [],
                "subject": f"{subject} [{matter['matter_number']}]",
                "sent_at": sent_at,
                "body_text": body,
                "attachments": attachments,
                "word_count": len(body.split()),
                "signal_id": signal_id,
                "filed_at": filed_at,
            }
        )

    def _signal_emails(self) -> None:
        signals = sorted(
            (
                s
                for s in self.time_data.activity_signals
                if s["source"] == "EMAIL"
                and s["status"] == "OPEN"
                and _local_day(s["occurred_at"]) == self.calendar.A
            ),
            key=lambda s: (s["occurred_at"], str(s["signal_id"])),
        )
        for signal in signals:
            title: str = signal["title"]
            topic = title.split(" re: ", 1)[1] if " re: " in title else title
            filed_at: datetime = signal["occurred_at"]
            self._email(
                matter_id=signal["matter_id"],
                filer_id=signal["user_id"],
                subject=f"Re: {topic}",
                sent_at=filed_at - timedelta(minutes=self.rng.randint(5, 40)),
                filed_at=filed_at,
                words=_word_target(self.rng, target_minutes(signal["measured_minutes"])),
                signal_id=signal["signal_id"],
                attachments=[],
            )

    def _earlier_emails(self) -> None:
        walled = {(w["matter_id"], w["user_id"]) for w in self.clients.ethical_walls}
        team: dict[uuid.UUID, list[uuid.UUID]] = {}
        for link in self.clients.matter_team:
            pair = (link["matter_id"], link["user_id"])
            if pair not in walled and self.users[link["user_id"]]["is_timekeeper"]:
                team.setdefault(link["matter_id"], []).append(link["user_id"])
        matters = sorted(self.clients.matters, key=lambda m: m["matter_number"])
        days = work_days(self.calendar.H, self.calendar.offset(-1))
        open_days: dict[uuid.UUID, list[date]] = {}
        for m in matters:
            if m["client_id"] not in self.primary or not team.get(m["matter_id"]):
                continue
            matter_days = [
                d
                for d in days
                if m["opened_date"] < d and (m["closed_date"] is None or m["closed_date"] >= d)
            ]
            if matter_days:
                open_days[m["matter_id"]] = matter_days
        options = [m for m in matters if m["matter_id"] in open_days]
        if not options:
            raise ValueError("No open matter can carry an earlier filed email")
        chosen: list[tuple[date, Row]] = []
        for _ in range(EARLIER_EMAIL_COUNT):
            matter = self.rng.choice(options)
            chosen.append((self.rng.choice(open_days[matter["matter_id"]]), matter))
        chosen.sort(key=lambda pair: (pair[0], pair[1]["matter_number"]))
        for day, matter in chosen:
            filer_id = self.rng.choice(team[matter["matter_id"]])
            sent_at = local_instant(day, self.rng.randint(8, 16), self.rng.randrange(60))
            attachments: list[dict[str, Any]] = []
            if self.rng.random() < 0.25:
                name, content_type = self.rng.choice(_ATTACHMENTS)
                size = self.rng.randint(20_000, 900_000)
                attachments.append({"name": name, "size": size, "content_type": content_type})
            self._email(
                matter_id=matter["matter_id"],
                filer_id=filer_id,
                subject=f"Re: {self.rng.choice(_EARLIER_TOPICS)}",
                sent_at=sent_at,
                filed_at=sent_at + timedelta(minutes=self.rng.randint(10, 60)),
                words=self.rng.randint(40, 900),
                signal_id=None,
                attachments=attachments,
            )

    def build(self) -> PortalData:
        self._portal()
        self._earlier_emails()
        self._signal_emails()
        self.data.filed_emails.sort(key=lambda e: (e["filed_at"], str(e["email_id"])))
        return self.data


def build_portal_history(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    time_data: TimeData,
    billing_history: BillingHistoryData,
    trust_history: TrustHistoryData,
) -> PortalData:
    """Portal accounts, portal activity and filed emails. Deterministic for a seed and anchor."""
    return _Builder(seed, calendar, people, clients, time_data, billing_history, trust_history).build()


def _insert(connection: Connection, counts: dict[str, int], table: str, rows: list[Row]) -> None:
    if rows:
        connection.execute(metadata.tables[table].insert(), rows)
    counts[table] = counts.get(table, 0) + len(rows)


def write_portal_history(connection: Connection, counts: dict[str, int], data: PortalData) -> None:
    """Write on the generator's open transaction, after the time data and before the period locks."""
    _insert(connection, counts, "portal_accounts", data.portal_accounts)
    _insert(connection, counts, "portal_activity", data.portal_activity)
    _insert(connection, counts, "filed_emails", data.filed_emails)


__all__ = [
    "PortalData",
    "build_portal_history",
    "target_minutes",
    "write_portal_history",
]
