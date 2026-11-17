"""Email filing JSON API, driven through TestClient on a demo database. All people are fictional."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import email_filing as email_router
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

SIGNED_IN = Callable[[str | None], TestClient]


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[Engine]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


@pytest.fixture()
def sign_in(world: Engine) -> Iterator[SIGNED_IN]:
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
            app.include_router(email_router.router)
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


def _fails(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def _matter(world: Engine) -> tuple[str, str]:
    sql = (
        "SELECT m.matter_id, m.matter_number FROM matters m JOIN trust_ledger_entries t "
        "ON t.matter_id = m.matter_id WHERE t.entry_type = 'DEPOSIT' AND t.amount = 150000.00"
    )
    with world.connect() as conn:
        row = conn.execute(text(sql)).one()
    return str(row.matter_id), str(row.matter_number)


def _eml(number: str, message_id: str = "<api-filing-1@example.com>") -> bytes:
    lines = [
        "From: Marguerite Dunleavy <m.dunleavy@example.com>",
        "To: Eleanor Vance <e.vance@example.com>",
        "Cc: Ruth Hale <r.hale@example.com>",
        f"Subject: Medical records for {number}",
        "Date: Mon, 16 Nov 2026 09:30:00 +0000",
        f"Message-ID: {message_id}",
        "MIME-Version: 1.0",
        "Content-Type: text/plain; charset=utf-8",
        "",
        "Please find the clinic's records summary. " * 40,
    ]
    return "\r\n".join(lines).encode("utf-8")


def _post(client: TestClient, path: str, eml: bytes, **fields: str) -> Any:
    return client.post(path, files={"file": ("note.eml", eml, "message/rfc822")}, data=fields)


def test_requires_a_session(sign_in: SIGNED_IN) -> None:
    client = sign_in(None)
    assert _post(client, "/api/email-filing/preview", b"x").status_code == 401
    assert _post(client, "/api/email-filing", b"x").status_code == 401
    assert client.get(f"/api/matters/{uuid4()}/emails").status_code == 401
    assert client.get(f"/api/emails/{uuid4()}").status_code == 401


def test_preview_file_list_get_and_duplicate(world: Engine, sign_in: SIGNED_IN) -> None:
    client = sign_in("MANAGING_PARTNER")
    matter_id, number = _matter(world)
    eml = _eml(number)

    preview = _ok(_post(client, "/api/email-filing/preview", eml))
    email = preview["email"]
    assert email["subject"] == f"Medical records for {number}"
    assert email["from"] == "m.dunleavy@example.com"
    assert email["to"] == ["e.vance@example.com"] and email["cc"] == ["r.hale@example.com"]
    assert email["sent_at"] == "2026-11-16T09:30:00Z"
    assert email["word_count"] > 100 and email["attachments"] == []
    assert 0 < len(email["body_preview"]) <= 2000
    top = preview["matches"][0]
    assert top["matter_id"] == matter_id and top["matter_number"] == number
    assert top["reason"] == "MATTER_NUMBER" and top["score"] == 1.0
    assert top["matter_title"] and top["client_name"]

    filed = _ok(_post(client, "/api/email-filing", eml, matter_id=matter_id))
    assert filed["matter_id"] == matter_id and filed["message_id"] == "<api-filing-1@example.com>"
    assert filed["sent_at"] == "2026-11-16T09:30:00Z" and filed["signal_id"]
    assert filed["body_text"].startswith("Please find")

    listed = _ok(client.get(f"/api/matters/{matter_id}/emails"))
    assert [e["email_id"] for e in listed] == [filed["email_id"]]
    assert "body_text" not in listed[0]
    detail = _ok(client.get(f"/api/emails/{filed['email_id']}"))
    assert detail["body_text"] == filed["body_text"] and detail["attachments"] == []

    _fails(_post(client, "/api/email-filing", eml, matter_id=matter_id), 400, "EMAIL_ALREADY_FILED")


def test_refusals(world: Engine, sign_in: SIGNED_IN) -> None:
    client = sign_in("MANAGING_PARTNER")
    _, number = _matter(world)
    _fails(_post(client, "/api/email-filing/preview", b"just some words"), 400, "EMAIL_UNREADABLE")
    too_big = _eml(number) + b"x" * (10 * 1024 * 1024)
    _fails(_post(client, "/api/email-filing/preview", too_big), 413, "FILE_TOO_LARGE")
    _fails(client.post("/api/email-filing/preview", json={}), 400, "UPLOAD_NOT_MULTIPART")
    other = _eml(number, "<api-filing-2@example.com>")
    _fails(_post(client, "/api/email-filing", other), 400, "MATTER_REQUIRED")
    _fails(_post(client, "/api/email-filing", other, matter_id=str(uuid4())), 404, "NOT_FOUND")
    _fails(client.get(f"/api/emails/{uuid4()}"), 404, "NOT_FOUND")
    _fails(client.get(f"/api/matters/{uuid4()}/emails"), 404, "NOT_FOUND")


def test_role_without_permission(world: Engine, sign_in: SIGNED_IN) -> None:
    client = sign_in("BILLING_ADMIN")
    matter_id, number = _matter(world)
    _fails(_post(client, "/api/email-filing/preview", _eml(number)), 403, "PERMISSION_DENIED")
    _fails(_post(client, "/api/email-filing", _eml(number), matter_id=matter_id), 403, "PERMISSION_DENIED")
    _fails(client.get(f"/api/matters/{matter_id}/emails"), 403, "PERMISSION_DENIED")
    _fails(client.get(f"/api/emails/{uuid4()}"), 403, "PERMISSION_DENIED")
