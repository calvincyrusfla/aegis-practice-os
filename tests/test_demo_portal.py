"""Demo portal accounts, activity (showcase S9) and filed emails (docs/demo-edition.md 7.3.3)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from functools import cache
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from aegis.demo.billing_history import BillingHistoryData, build_billing_history
from aegis.demo.billing_setup_data import build_billing_setup
from aegis.demo.clients import ClientsData, build_clients
from aegis.demo.dates import FIRM_TIMEZONE, DemoCalendar, local_instant
from aegis.demo.people import PeopleData, build_people
from aegis.demo.portal_history import PortalData, build_portal_history, target_minutes
from aegis.demo.time_data import TimeData, build_time
from aegis.demo.trust_history import TrustHistoryData, build_trust_history
from aegis.email_filing.match import estimate_minutes

Row = dict[str, Any]
Inputs = tuple[DemoCalendar, PeopleData, ClientsData, TimeData, BillingHistoryData, TrustHistoryData]

SEED = 2026
ANCHORS = (date(2026, 11, 13), date(2026, 11, 14))
ZONE = ZoneInfo(FIRM_TIMEZONE)
MESSAGE_ID = re.compile(r"^<demo-\d{8}-\d{4}@example\.com>$")


@cache
def inputs(anchor: date) -> Inputs:
    calendar = DemoCalendar(anchor)
    people = build_people(SEED, calendar)
    clients = build_clients(SEED, calendar, people)
    time_data = build_time(SEED, calendar, people, clients)
    setup = build_billing_setup(SEED, calendar, people, clients)
    history = build_billing_history(SEED, calendar, people, clients, time_data, setup)
    trust = build_trust_history(SEED, calendar, people, clients, setup, history)
    return calendar, people, clients, time_data, history, trust


@cache
def built(anchor: date) -> PortalData:
    return build_portal_history(SEED, *inputs(anchor))


def _s9_invoice(anchor: date) -> Row:
    calendar, *_, history, _trust = inputs(anchor)
    (invoice,) = [
        i
        for i in history.invoices
        if i["bill_run_id"] is None and i["invoice_date"] == calendar.offset(-12)
    ]
    return invoice


def test_build_is_deterministic() -> None:
    anchor = ANCHORS[0]
    assert build_portal_history(SEED, *inputs(anchor)) == built(anchor)
    data = built(anchor)
    ids = [a["account_id"] for a in data.portal_accounts]
    ids += [a["activity_id"] for a in data.portal_activity]
    ids += [e["email_id"] for e in data.filed_emails]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("seed", [2026, 7, 99])
@pytest.mark.parametrize(
    "anchor", [date(2026, 11, 13), date(2026, 11, 30), date(2026, 12, 1), date(2027, 1, 4)]
)
def test_build_works_for_other_seeds_and_anchors(seed: int, anchor: date) -> None:
    calendar = DemoCalendar(anchor)
    people = build_people(seed, calendar)
    clients = build_clients(seed, calendar, people)
    time_data = build_time(seed, calendar, people, clients)
    setup = build_billing_setup(seed, calendar, people, clients)
    history = build_billing_history(seed, calendar, people, clients, time_data, setup)
    trust = build_trust_history(seed, calendar, people, clients, setup, history)
    data = build_portal_history(seed, calendar, people, clients, time_data, history, trust)
    matters = {m["matter_id"]: m for m in clients.matters}
    assert data.filed_emails
    for email in data.filed_emails:
        matter = matters[email["matter_id"]]
        day = email["sent_at"].astimezone(ZONE).date()
        assert matter["opened_date"] < day or email["signal_id"] is not None


@pytest.mark.parametrize("anchor", ANCHORS)
def test_s9_exact(anchor: date) -> None:
    calendar = inputs(anchor)[0]
    data = built(anchor)
    invoice = _s9_invoice(anchor)
    (account,) = [a for a in data.portal_accounts if a["client_id"] == invoice["bill_to_client_id"]]
    assert account["status"] == "ACTIVE"
    views = [
        a
        for a in data.portal_activity
        if a["kind"] == "VIEW_INVOICE" and a["object_id"] == invoice["invoice_id"]
    ]
    assert len(views) == 1
    (view,) = views
    view_at = local_instant(calendar.offset(-2), 15, 20)
    assert view["occurred_at"] == view_at
    assert view["account_id"] == account["account_id"]
    sign_ins = [
        a
        for a in data.portal_activity
        if a["account_id"] == account["account_id"]
        and a["kind"] == "SIGN_IN"
        and a["occurred_at"].astimezone(ZONE).date() == calendar.offset(-2)
    ]
    assert [s["occurred_at"] for s in sign_ins] == [view_at - timedelta(minutes=1)]
    others_that_day = [
        a
        for a in data.portal_activity
        if a["account_id"] == account["account_id"]
        and a["occurred_at"].astimezone(ZONE).date() == calendar.offset(-2)
    ]
    assert len(others_that_day) == 2


@pytest.mark.parametrize("anchor", ANCHORS)
def test_accounts_and_activity(anchor: date) -> None:
    calendar, people, clients, *_ = inputs(anchor)
    data = built(anchor)
    contacts = {c["contact_id"]: c for c in clients.client_contacts}
    active = [a for a in data.portal_accounts if a["status"] == "ACTIVE"]
    invited = [a for a in data.portal_accounts if a["status"] == "INVITED"]
    assert len(active) == 9
    assert len(invited) == 3
    assert len({a["client_id"] for a in data.portal_accounts}) == 12
    for account in data.portal_accounts:
        contact = contacts[account["contact_id"]]
        assert contact["is_primary"]
        assert contact["client_id"] == account["client_id"]
        assert account["email"] == contact["email"]
        assert account["email"].endswith("@example.com")
        assert account["invited_by"] == people.user_ids["VL"]
    for account in active:
        invited_day = account["invited_at"].astimezone(ZONE).date()
        assert calendar.offset(-200) <= invited_day <= calendar.offset(-30)
        assert account["activated_at"] == account["invited_at"] + timedelta(days=1)
        assert account["invite_token_hash"] is None
        sign_ins = [
            a["occurred_at"]
            for a in data.portal_activity
            if a["account_id"] == account["account_id"] and a["kind"] == "SIGN_IN"
        ]
        assert 2 <= len(sign_ins) <= 6
        assert account["last_sign_in_at"] == max(sign_ins)
    activity_accounts = {a["account_id"] for a in data.portal_activity}
    for account in invited:
        assert account["activated_at"] is None
        assert account["last_sign_in_at"] is None
        assert len(account["invite_token_hash"]) == 64
        assert account["account_id"] not in activity_accounts
    by_id = {a["account_id"]: a for a in data.portal_accounts}
    for activity in data.portal_activity:
        local = activity["occurred_at"].astimezone(ZONE)
        assert calendar.offset(-60) <= local.date() <= calendar.offset(-1)
        assert 8 <= local.hour <= 17
        account = by_id[activity["account_id"]]
        assert activity["client_id"] == account["client_id"]
        assert activity["occurred_at"] > account["activated_at"]


@pytest.mark.parametrize("anchor", ANCHORS)
def test_every_email_signal_on_a_has_its_filed_email(anchor: date) -> None:
    calendar, people, clients, time_data, *_ = inputs(anchor)
    data = built(anchor)
    signals = [
        s
        for s in time_data.activity_signals
        if s["source"] == "EMAIL"
        and s["status"] == "OPEN"
        and s["occurred_at"].astimezone(ZONE).date() == calendar.A
    ]
    assert signals
    filed = {e["signal_id"]: e for e in data.filed_emails if e["signal_id"] is not None}
    assert set(filed) == {s["signal_id"] for s in signals}
    contacts: dict[Any, set[str]] = {}
    for contact in clients.client_contacts:
        contacts.setdefault(contact["client_id"], set()).add(contact["email"])
    client_of = {m["matter_id"]: m["client_id"] for m in clients.matters}
    emails = {u["user_id"]: u["email"] for u in people.users}
    for signal in signals:
        email = filed[signal["signal_id"]]
        assert email["matter_id"] == signal["matter_id"]
        assert email["filed_by"] == signal["user_id"]
        assert email["filed_at"] == signal["occurred_at"]
        assert email["sent_at"] < email["filed_at"]
        assert email["from_address"] in contacts[client_of[signal["matter_id"]]]
        assert email["to_addresses"] == [emails[signal["user_id"]]]
        assert email["word_count"] == len(email["body_text"].split())
        assert estimate_minutes(email["word_count"]) == target_minutes(signal["measured_minutes"])
        if signal["measured_minutes"] in (6, 12, 18, 24, 30):
            assert estimate_minutes(email["word_count"]) == signal["measured_minutes"]


@pytest.mark.parametrize("anchor", ANCHORS)
def test_earlier_filed_emails(anchor: date) -> None:
    calendar, _people, clients, *_ = inputs(anchor)
    data = built(anchor)
    earlier = [e for e in data.filed_emails if e["signal_id"] is None]
    assert len(earlier) == 60
    matters = {m["matter_id"]: m for m in clients.matters}
    walled = {(w["matter_id"], w["user_id"]) for w in clients.ethical_walls}
    for email in earlier:
        day = email["sent_at"].astimezone(ZONE).date()
        assert calendar.H <= day <= calendar.offset(-1)
        assert matters[email["matter_id"]]["opened_date"] < day
        assert (email["matter_id"], email["filed_by"]) not in walled
        assert email["word_count"] == len(email["body_text"].split())
    for email in data.filed_emails:
        assert MESSAGE_ID.match(email["message_id"])
        assert email["from_address"].endswith("@example.com")
        assert matters[email["matter_id"]]["matter_number"] in email["subject"]
    assert len({e["message_id"] for e in data.filed_emails}) == len(data.filed_emails)


def test_target_minutes() -> None:
    assert [target_minutes(m) for m in (0, 4, 6, 7, 12, 29, 30, 95)] == [6, 6, 6, 12, 12, 30, 30, 30]
