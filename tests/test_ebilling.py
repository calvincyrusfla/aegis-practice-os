"""The simulated e-billing portal: the decision rules and the routes under /api/invoices."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.billing.ebilling import review_lines
from aegis.billing.ledes import LedesLine
from aegis.config import Settings
from aegis.demo.ebilling_history import S8_REASON
from aegis.demo.generate import generate
from aegis.guidelines.examples import harborline_example
from aegis.web import auth_routes
from aegis.web.routers import ebilling as ebilling_router
from tests.test_invoices import ANCHOR, MISSING, SECRET, _fresh_engine

REASON = "Rate 425.00 for timekeeper RH exceeds the guideline cap of 395.00."


def _fee(who: str, cls: str, rate: str, task: str = "L120", activity: str = "A104") -> LedesLine:
    cost = Decimal(rate)
    return LedesLine(
        line_type="F",
        units=Decimal("1.0"),
        unit_cost=cost,
        adjustment=Decimal("0.00"),
        total=cost,
        task_code=task,
        activity_code=activity,
        timekeeper_id=who,
        timekeeper_class=cls,
    )


# --- the decision, no database ---


def test_lines_within_the_caps_are_accepted() -> None:
    decision = review_lines(
        [_fee("RH", "PARTNER", "395.00"), _fee("DO", "ASSOCIATE", "250.00")], harborline_example()
    )
    assert decision.status == "ACCEPTED"
    assert decision.reason is None
    assert [r["status"] for r in decision.line_results] == ["PASSED", "PASSED"]


def test_rate_over_the_cap_is_rejected_with_the_exact_reason() -> None:
    decision = review_lines(
        [
            _fee("DO", "ASSOCIATE", "250.00"),
            _fee("RH", "PARTNER", "425.00"),
            _fee("PR", "ASSOCIATE", "275.00", task=""),
        ],
        harborline_example(),
    )
    assert decision.status == "REJECTED"
    assert decision.reason == REASON == S8_REASON
    results = decision.line_results
    assert [r["status"] for r in results] == ["PASSED", "FAILED", "FAILED"]
    assert results[1]["messages"] == [REASON]
    assert results[2]["messages"] == [
        "Rate 275.00 for timekeeper PR exceeds the guideline cap of 250.00.",
        "Line 3 for timekeeper PR has no UTBMS task code.",
    ]


def test_no_guideline_set_accepts() -> None:
    assert review_lines([_fee("RH", "PARTNER", "900.00")], None).status == "ACCEPTED"


# --- the routes, on the generated demo ---


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.connect() as conn:
            s8 = conn.execute(
                text(
                    "SELECT s.invoice_id FROM ebilling_submissions s WHERE s.status = 'REJECTED' "
                    "ORDER BY s.submitted_at DESC LIMIT 1"
                )
            ).scalar_one()
            plain = conn.execute(
                text(
                    "SELECT i.invoice_id FROM invoices i WHERE i.ledes_format = 'NONE' "
                    "AND i.status IN ('ISSUED', 'SENT') ORDER BY i.invoice_number LIMIT 1"
                )
            ).scalar_one()
        yield {"engine": engine, "s8": str(s8), "plain": str(plain)}


@pytest.fixture()
def sign_in(world: dict[str, Any]) -> Iterator[Callable[[str], TestClient]]:
    engine: Engine = world["engine"]
    settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(full_name: str) -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = engine
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            app.include_router(ebilling_router.router)
            client = stack.enter_context(TestClient(app))
            options = client.get("/api/demo/sign-in-options").json()["options"]
            user_id = next(o["user_id"] for o in options if o["full_name"] == full_name)
            assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in


def _url(invoice_id: str) -> str:
    return f"/api/invoices/{invoice_id}/ebilling-submissions"


def _fix_s8_rate(engine: Engine, invoice_id: str) -> None:
    """Bring the S8 line down to the cap. Issued lines are guarded, so the test lifts the triggers."""
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text("UPDATE invoice_lines SET rate = 395.0000 WHERE invoice_id = :i AND rate = 425.0000"),
            {"i": invoice_id},
        )


@pytest.mark.db
def test_rejected_then_resubmitted_and_accepted(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    kerr = sign_in("Hannah Kerr")
    before = kerr.get(_url(world["s8"]))
    assert before.status_code == 200, before.text
    history = before.json()["submissions"]
    assert history[0]["status"] == "REJECTED" and history[0]["reason"] == REASON

    again = kerr.post(_url(world["s8"]))
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["status"] == "REJECTED"
    assert body["reason"] == REASON
    assert body["submitted_by_name"] == "Hannah Kerr"
    assert body["portal_name"] == "Simulated LEDES portal"
    failed = [r for r in body["line_results"] if r["status"] == "FAILED"]
    assert failed and failed[0]["messages"][0] == REASON

    _fix_s8_rate(world["engine"], world["s8"])
    fixed = kerr.post(_url(world["s8"]))
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["status"] == "ACCEPTED"
    assert fixed.json()["reason"] is None
    assert all(r["status"] == "PASSED" for r in fixed.json()["line_results"])

    listed = kerr.get(_url(world["s8"])).json()["submissions"]
    assert [s["status"] for s in listed[:3]] == ["ACCEPTED", "REJECTED", "REJECTED"]
    assert listed[0]["submission_id"] == fixed.json()["submission_id"]
    stamps = [s["submitted_at"] for s in listed]
    assert stamps == sorted(stamps, reverse=True)

    done = kerr.post(_url(world["s8"]))
    assert done.status_code == 400
    assert done.json()["code"] == "EBILLING_ALREADY_ACCEPTED"


@pytest.mark.db
def test_permission_and_errors(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    lund = sign_in("Victor Lund")
    assert lund.get(_url(world["s8"])).status_code == 200
    refused = lund.post(_url(world["s8"]))
    assert refused.status_code == 403
    assert refused.json()["code"] == "PERMISSION_DENIED"

    kerr = sign_in("Hannah Kerr")
    missing = kerr.post(_url(MISSING))
    assert missing.status_code == 404
    assert missing.json()["code"] == "INVOICE_NOT_FOUND"
    plain = kerr.post(_url(world["plain"]))
    assert plain.status_code == 400
    assert plain.json()["code"] == "NOT_LEDES_CLIENT"
