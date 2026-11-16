"""Intake, signing and outbox JSON API, driven through TestClient on a demo database."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import intake as intake_router
from aegis.web.routers import outbox as outbox_router
from aegis.web.routers import signing as signing_router
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

TERMS = {
    "scope": "Advice on the lease dispute.",
    "hourly_rates": [{"title": "Partner", "rate": "425.00"}],
    "retainer_amount": "5000.00",
}
UNKNOWN_TOKEN = "x" * 43


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[Engine]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


@pytest.fixture()
def sign_in(world: Engine) -> Iterator[Callable[[str | None], TestClient]]:
    settings = Settings(
        database_url=world.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(role_key: str | None) -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = world
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            for module in (intake_router, signing_router, outbox_router):
                app.include_router(module.router)
            client = stack.enter_context(TestClient(app))
            if role_key is not None:
                options = client.get("/api/demo/sign-in-options").json()["options"]
                user_id = next(o["user_id"] for o in options if o["role_key"] == role_key)
                assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in


def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def _user_id(world: Engine, name: str) -> str:
    with world.connect() as conn:
        row = conn.execute(text("SELECT user_id FROM users WHERE full_name = :n"), {"n": name})
        return str(row.scalar_one())


def _new(client: TestClient, world: Engine, name: str, **extra: Any) -> str:
    body = {
        "kind": "ORGANIZATION",
        "name": name,
        "email": "owner@example.com",
        "practice_area": "Litigation",
        "matter_title": "Lease dispute",
        "billing_arrangement": "HOURLY",
        "responsible_attorney_id": _user_id(world, "Thomas Whitcombe"),
        "terms": TERMS,
        **extra,
    }
    return str(_ok(client.post("/api/intake/prospects", json=body))["prospect_id"])


def _token(signing_url: str) -> str:
    found = re.fullmatch(r"/sign/([A-Za-z0-9_-]{32,})", signing_url)
    assert found
    return found.group(1)


def test_full_path_with_a_waived_hit(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    pid = _new(client, world, "Larkspur Lantern Works LLC", aliases=["Larkspur Lanterns"])
    base = f"/api/intake/prospects/{pid}"
    prospect = _ok(client.get(base))
    assert prospect["status"] == "DRAFT" and prospect["responsible_attorney_name"] == "Thomas Whitcombe"
    assert _ok(client.patch(base, json={"phone": "555-0100"}))["phone"] == "555-0100"

    adverse = {"name": "Pellmont Builders, Inc.", "role": "ADVERSE_PARTY"}
    party = _ok(client.post(f"{base}/parties", json=adverse))
    other = _ok(client.post(f"{base}/parties", json={"name": "Mara Penhallow", "role": "WITNESS"}))
    assert {p["name"] for p in _ok(client.get(f"{base}/parties"))} == {party["name"], other["name"]}
    assert client.delete(f"{base}/parties/{other['prospect_party_id']}").status_code == 204
    assert len(_ok(client.get(f"{base}/parties"))) == 1

    assert _ok(client.get(f"{base}/conflict-search")) is None
    assert client.post(f"{base}/engagement").status_code == 400

    search = _ok(client.post(f"{base}/conflict-search"))
    assert search["run_by_name"] and search["run_at"] and search["hits"]
    hit = next(h for h in search["hits"] if "Pellmont" in h["matched_name"])
    assert hit["resolution"] == "OPEN" and hit["hidden"] is False
    assert _ok(client.get(f"{base}/conflict-search"))["search_id"] == search["search_id"]
    assert _ok(client.get(base))["status"] == "CONFLICT_CHECK"
    listed = _ok(client.get("/api/intake/prospects?status=CONFLICT_CHECK"))
    row = next(p for p in listed if p["prospect_id"] == pid)
    assert row["open_hits"] >= 1 and row["responsible_attorney_name"] == "Thomas Whitcombe"

    # Unresolved hits block the letter; a reason is required to resolve.
    assert client.post(f"{base}/engagement").status_code == 400
    blank = {"resolution": "WAIVED", "reason": " "}
    bad = client.post(f"/api/intake/hits/{hit['hit_id']}/resolve", json=blank)
    assert bad.status_code == 400 and bad.json()["code"] == "RESOLUTION_REASON_REQUIRED"
    for h in search["hits"]:
        resolved = _ok(
            client.post(
                f"/api/intake/hits/{h['hit_id']}/resolve",
                json={
                    "resolution": "WAIVED",
                    "reason": "Informed consent obtained",
                    "consent_by": "Client counsel",
                    "consent_on": "2026-11-10",
                },
            )
        )
        assert resolved["resolution"] == "WAIVED" and resolved["resolved_by_name"] == "Eleanor Vance"
        assert resolved["consent_on"] == "2026-11-10"
    assert _ok(client.get(base))["status"] == "WAIVED"

    assert _ok(client.get(f"{base}/engagement")) is None
    sent = _ok(client.post(f"{base}/engagement"))
    token = _token(sent["signing_url"])
    assert sent["request_id"] and sent["outbox_message_id"]
    letter = _ok(client.get(f"{base}/engagement"))
    assert letter["status"] == "SENT" and letter["signer_name"] == "Larkspur Lantern Works LLC"
    assert letter["signing_url"] == sent["signing_url"]
    pdf = client.get(f"{base}/engagement.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    assert pdf.headers["content-type"] == "application/pdf"
    assert client.patch(base, json={"name": "Other"}).json()["code"] == "PROSPECT_LOCKED"
    assert client.post(f"{base}/open-matter").json()["code"] == "NOT_ENGAGED"

    # The public signing endpoints need no session.
    anon = sign_in(None)
    page = _ok(anon.get(f"/api/sign/{token}"))
    assert page["status"] == "SENT" and page["demo"] is True and page["firm_name"] == "Hale & Whitcombe LLP"
    assert anon.get(f"/api/sign/{token}/document.pdf").content.startswith(b"%PDF-")
    html = anon.get(f"/sign/{token}")
    assert html.status_code == 200
    empty = anon.post(f"/api/sign/{token}/sign", json={"signer_name": " "})
    assert empty.json()["code"] == "SIGNER_NAME_REQUIRED"
    signed = _ok(anon.post(f"/api/sign/{token}/sign", json={"signer_name": "Larkspur Owner"}))
    assert signed["status"] == "SIGNED" and signed["signer_name"] == "Larkspur Owner"
    assert signed["completed_at"]
    again = anon.post(f"/api/sign/{token}/sign", json={"signer_name": "Someone"})
    assert again.status_code == 409 and again.json()["code"] == "SIGNATURE_ALREADY_COMPLETED"
    assert anon.post(f"/api/sign/{token}/decline", json={"reason": "No"}).status_code == 409
    assert _ok(client.get(base))["status"] == "ENGAGED"
    assert _ok(client.get(f"{base}/engagement"))["status"] == "SIGNED"

    opened = _ok(client.post(f"{base}/open-matter"))
    assert re.fullmatch(r"\d{4}-\d{4}-\d{3}", opened["matter_number"])
    final = _ok(client.get(base))
    assert final["status"] == "OPENED" and final["opened_matter_id"] == opened["matter_id"]


def test_decline_and_unknown_tokens(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    anon = sign_in(None)
    pid = _new(client, world, "Zyxwv Qprst Holdings LLC")
    base = f"/api/intake/prospects/{pid}"
    assert _ok(client.post(f"{base}/conflict-search"))["hits"] == []
    assert _ok(client.get(base))["status"] == "CLEARED"
    token = _token(_ok(client.post(f"{base}/engagement"))["signing_url"])

    assert anon.post(f"/api/sign/{token}/decline", json={"reason": " "}).json()["code"] == "REASON_REQUIRED"
    declined = _ok(anon.post(f"/api/sign/{token}/decline", json={"reason": "Changed my mind"}))
    assert declined["status"] == "DECLINED"
    assert anon.post(f"/api/sign/{token}/sign", json={"signer_name": "X Y"}).status_code == 409
    prospect = _ok(client.get(base))
    assert prospect["status"] == "CLEARED" and prospect["declined_reason"] == "Changed my mind"
    letter = _ok(client.get(f"{base}/engagement"))
    assert letter["status"] == "DECLINED" and letter["decline_reason"] == "Changed my mind"

    for url in (f"/api/sign/{UNKNOWN_TOKEN}", f"/api/sign/{UNKNOWN_TOKEN}/document.pdf", "/api/sign/short"):
        assert anon.get(url).status_code == 404
    for tail in ("sign", "decline"):
        body = {"signer_name": "A B"} if tail == "sign" else {"reason": "No"}
        assert anon.post(f"/api/sign/{UNKNOWN_TOKEN}/{tail}", json=body).status_code == 404


def test_walled_hit_is_hidden(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    pid = _new(client, world, "Quennell Harbor Tours LLC")
    with world.begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'API test setup', true)"))
        info = conn.execute(
            text(
                "SELECT m.matter_id, m.matter_number, u.user_id, u.firm_id FROM matters m, users u "
                "WHERE u.full_name = 'Eleanor Vance' ORDER BY m.matter_number LIMIT 1"
            )
        ).one()
        search_id = conn.execute(
            text(
                "INSERT INTO conflict_searches (firm_id, prospect_id, run_by, hit_count) "
                "VALUES (:f, :p, :u, 2) RETURNING search_id"
            ),
            {"f": info.firm_id, "p": pid, "u": info.user_id},
        ).scalar_one()
        for matter in (info.matter_id, None):
            conn.execute(
                text(
                    "INSERT INTO conflict_hits (firm_id, search_id, searched_name, matched_name, "
                    "matched_matter_id, kind, score) VALUES (:f, :s, 'Quennell', 'Secret Name', :m, "
                    "'NAME_SIMILAR', 0.800)"
                ),
                {"f": info.firm_id, "s": search_id, "m": matter},
            )
        conn.execute(
            text(
                "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                "VALUES (:f, :m, :u, 'API test', :u)"
            ),
            {"f": info.firm_id, "m": info.matter_id, "u": info.user_id},
        )
    try:
        hits = _ok(client.get(f"/api/intake/prospects/{pid}/conflict-search"))["hits"]
        walled = [h for h in hits if h["hidden"]]
        assert len(walled) == 1 and len(hits) == 2
        assert walled[0]["matter_number"] is None and walled[0]["client_name"] is None
        assert "Secret" not in walled[0]["matched_name"]
        resolve = client.post(
            f"/api/intake/hits/{walled[0]['hit_id']}/resolve", json={"resolution": "CLEARED", "reason": "x"}
        )
        assert resolve.status_code == 404
    finally:
        with world.begin() as conn:
            conn.execute(text("DELETE FROM ethical_walls WHERE reason = 'API test'"))


def test_contact_name_and_current_client_hit(
    world: Engine, sign_in: Callable[[str | None], TestClient]
) -> None:
    client = sign_in("MANAGING_PARTNER")
    pid = _new(client, world, "Corvane Freight LLC", contact_name="Dana Mercer")
    base = f"/api/intake/prospects/{pid}"
    assert _ok(client.get(base))["contact_name"] == "Dana Mercer"
    assert _ok(client.patch(base, json={"contact_name": " Dana Mercer "}))["contact_name"] == "Dana Mercer"

    with world.begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'API test setup', true)"))
        current = conn.execute(
            text(
                "SELECT c.client_id, c.firm_id, c.legal_name, count(*) AS open_matters FROM clients c "
                "JOIN matters m ON m.client_id = c.client_id "
                "WHERE m.status IN ('OPEN', 'PENDING_SETTLEMENT', 'STAYED') "
                "GROUP BY c.client_id, c.firm_id, c.legal_name ORDER BY c.legal_name LIMIT 1"
            )
        ).one()
        search_id = conn.execute(
            text(
                "INSERT INTO conflict_searches (firm_id, prospect_id, run_by, hit_count) "
                "VALUES (:f, :p, :u, 1) RETURNING search_id"
            ),
            {"f": current.firm_id, "p": pid, "u": _user_id(world, "Eleanor Vance")},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO conflict_hits (firm_id, search_id, searched_name, matched_name, "
                "matched_client_id, kind, score) VALUES (:f, :s, 'Corvane Freight LLC', :n, :c, "
                "'CURRENT_CLIENT_ADVERSE', 1.000)"
            ),
            {"f": current.firm_id, "s": search_id, "n": current.legal_name, "c": current.client_id},
        )
    hit = _ok(client.get(f"{base}/conflict-search"))["hits"][0]
    assert hit["client_name"] == current.legal_name
    assert hit["open_matter_count"] == current.open_matters
    assert hit["matter_number"] is None and hit["hidden"] is False

    # A real search covers the names; the letter goes to the contact person.
    search = _ok(client.post(f"{base}/conflict-search"))
    for h in search["hits"]:
        _ok(
            client.post(
                f"/api/intake/hits/{h['hit_id']}/resolve",
                json={
                    "resolution": "WAIVED",
                    "reason": "Informed consent obtained",
                    "consent_by": "Client counsel",
                    "consent_on": "2026-11-10",
                },
            )
        )
    _ok(client.post(f"{base}/engagement"))
    assert _ok(client.get(f"{base}/engagement"))["signer_name"] == "Dana Mercer"


def test_permissions(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    associate = sign_in("ASSOCIATE")
    denied = associate.post("/api/intake/prospects", json={"kind": "PERSON", "name": "Nobody Here"})
    assert denied.status_code == 403 and denied.json()["code"] == "PERMISSION_DENIED"
    anon = sign_in(None)
    assert anon.get("/api/intake/prospects").status_code == 401
    assert anon.get("/api/outbox").status_code == 401
    bad = sign_in("MANAGING_PARTNER").post("/api/intake/prospects", json={"kind": "ROBOT", "name": "X"})
    assert bad.status_code == 400 and bad.json()["code"] == "INVALID_KIND"
    missing = sign_in("MANAGING_PARTNER").get("/api/intake/prospects/00000000-0000-4000-8000-000000000000")
    assert missing.status_code == 404


def test_outbox_list_and_attachment_download(
    world: Engine, sign_in: Callable[[str | None], TestClient]
) -> None:
    client = sign_in("MANAGING_PARTNER")
    pid = _new(client, world, "Brindle Quay Traders LLC")
    base = f"/api/intake/prospects/{pid}"
    _ok(client.post(f"{base}/conflict-search"))
    sent = _ok(client.post(f"{base}/engagement"))

    listing = _ok(client.get("/api/outbox", params={"kind": "ENGAGEMENT_LETTER"}))
    assert listing["total"] >= 1
    assert all(m["kind"] == "ENGAGEMENT_LETTER" for m in listing["messages"])
    mine = next(m for m in listing["messages"] if m["message_id"] == sent["outbox_message_id"])
    assert mine["to"] == ["owner@example.com"] and mine["created_by_name"] == "Eleanor Vance"
    attachment = mine["attachments"][0]
    assert attachment["index"] == 0 and attachment["filename"] == "engagement-letter.pdf"
    assert attachment["content_type"] == "application/pdf" and attachment["size"] > 0
    assert "body" not in mine

    assert _ok(client.get("/api/outbox", params={"kind": "INVOICE", "page": 9999}))["messages"] == []
    assert client.get("/api/outbox", params={"page": 0}).status_code == 422

    message = _ok(client.get(f"/api/outbox/{sent['outbox_message_id']}"))
    assert "/sign/" in message["body"] and message["subject"].startswith("Engagement letter")
    file = client.get(f"/api/outbox/{sent['outbox_message_id']}/attachments/0")
    assert file.status_code == 200 and file.content.startswith(b"%PDF-")
    assert len(file.content) == attachment["size"]
    assert file.headers["content-type"] == "application/pdf"
    assert "engagement-letter.pdf" in file.headers["content-disposition"]
    assert client.get(f"/api/outbox/{sent['outbox_message_id']}/attachments/5").status_code == 404
    assert client.get("/api/outbox/00000000-0000-4000-8000-000000000000").status_code == 404
