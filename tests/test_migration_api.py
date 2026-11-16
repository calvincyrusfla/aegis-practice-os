"""Timeslips import JSON API, driven through TestClient as signed-in demo users.

Uses the synthetic Marlow & Pierce sample files (``aegis.migration.samples``).
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.migration.samples import CUTOVER, FILENAMES, build_sample
from aegis.migration.service import SANDBOX_FIRM_NAME
from aegis.web import auth_routes
from aegis.web.routers import migration as migration_router
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

BASE = "/api/migration"
FIGURE_KEYS = {
    "unbilled_time",
    "unbilled_expenses",
    "ar_balance",
    "trust_balance",
    "hours",
    "billed_fees",
}


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[Engine]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


@pytest.fixture()
def sign_in(world: Engine) -> Iterator[Callable[[str], TestClient]]:
    settings = Settings(
        database_url=world.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(role_key: str) -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = world
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            app.include_router(migration_router.router)
            client = stack.enter_context(TestClient(app))
            options = client.get("/api/demo/sign-in-options").json()["options"]
            user_id = next(o["user_id"] for o in options if o["role_key"] == role_key)
            assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in


def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def _sample_zip(client: TestClient, with_errors: bool = False) -> bytes:
    params = {"with_errors": "true"} if with_errors else {}
    response = client.get(f"{BASE}/sample.zip", params=params)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    return response.content


def _archive(name: str, content: bytes) -> dict[str, tuple[str, bytes, str]]:
    return {"archive": (name, content, "application/zip")}


def _csv_files() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [(name, (name, body.encode("utf-8"), "text/csv")) for name, body in build_sample().items()]


def _firm_count(world: Engine) -> int:
    with world.connect() as conn:
        return int(conn.execute(text("select count(*) from firms")).scalar_one())


def test_sample_zip_holds_the_nine_files(sign_in: Callable[[str], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    with zipfile.ZipFile(io.BytesIO(_sample_zip(client))) as archive:
        assert sorted(archive.namelist()) == sorted(FILENAMES)
    with zipfile.ZipFile(io.BytesIO(_sample_zip(client, with_errors=True))) as archive:
        slips = archive.read("slips.csv").decode("utf-8")
    assert slips != build_sample()["slips.csv"]


def test_upload_dry_run_and_tieout_exports(world: Engine, sign_in: Callable[[str], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    archive = _sample_zip(client)
    body = _ok(client.post(f"{BASE}/imports", files=_archive("sample.zip", archive)))
    assert body["status"] == "STAGED"
    assert body["error_count"] == 0
    assert body["balances_as_of"] == CUTOVER.isoformat()
    assert {f["name"] for f in body["files"]} == set(FILENAMES)
    assert all(len(f["sha256"]) == 64 and f["rows"] >= 0 for f in body["files"])
    slips = next(f for f in body["files"] if f["name"] == "slips.csv")
    assert slips["rows"] == len(list(csv.reader(io.StringIO(build_sample()["slips.csv"])))) - 1
    import_id = body["import_id"]

    current = _ok(client.get(f"{BASE}/imports/current"))
    assert current["import_id"] == import_id and current["status"] == "STAGED"
    assert current["tieout"] is None
    assert current["balances_as_of"] == CUTOVER.isoformat()
    assert set(current["counts"]) == set(FILENAMES)

    missing = client.get(f"{BASE}/imports/{import_id}/tieout.csv")
    assert missing.status_code == 404 and missing.json()["code"] == "TIEOUT_NOT_FOUND"

    firms = _firm_count(world)
    run = _ok(client.post(f"{BASE}/imports/{import_id}/dry-run", json={"cutover": CUTOVER.isoformat()}))
    assert run["status"] == "DRY_RUN_OK", run["issues"][:3]
    tieout = run["tieout"]
    assert tieout["accepted"] is True
    assert tieout["rows"] and {"matter", "matter_number", "found", "figures"} <= set(tieout["rows"][0])
    assert set(tieout["rows"][0]["figures"]) == FIGURE_KEYS
    assert set(tieout["totals"]["figures"]["unbilled_time"]) == {"timeslips", "aegis", "difference"}
    assert tieout["totals"]["figures"]["unbilled_time"]["difference"] == "0.00"
    assert isinstance(tieout["totals"]["figures"]["hours"]["timeslips"], int)
    assert tieout["counts"] and {"file", "in_file", "imported", "difference", "detail"} <= set(
        tieout["counts"][0]
    )
    # The preview ran in a sandbox firm that was rolled back.
    assert _firm_count(world) == firms
    with world.connect() as conn:
        sandbox = conn.execute(
            text("select count(*) from firms where name = :n"), {"n": SANDBOX_FIRM_NAME}
        ).scalar_one()
    assert sandbox == 0

    again = _ok(client.get(f"{BASE}/imports/current"))
    assert again["status"] == "DRY_RUN_OK" and again["tieout"]["accepted"] is True
    assert again["cutover"] == CUTOVER.isoformat()

    exported = client.get(f"{BASE}/imports/{import_id}/tieout.csv")
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("text/csv")
    assert "attachment" in exported.headers["content-disposition"]
    assert exported.text.startswith("Matter,Aegis matter,")
    assert "Unbilled time value: Timeslips" in exported.text
    pdf = client.get(f"{BASE}/imports/{import_id}/tieout.pdf")
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")

    refused = client.post(f"{BASE}/imports/{import_id}/commit", json={})
    assert refused.status_code == 400 and refused.json()["code"] == "DEMO_DRY_RUN_ONLY"


def test_upload_of_csv_fields_with_mistakes(sign_in: Callable[[str], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    body = _ok(client.post(f"{BASE}/imports", files=_csv_files()))
    assert body["status"] == "STAGED" and body["error_count"] == 0

    archive = _sample_zip(client, with_errors=True)
    bad = _ok(client.post(f"{BASE}/imports", files=_archive("bad.zip", archive)))
    assert bad["error_count"] > 0
    assert {"slips.csv", "clients.csv"} <= {i["file"] for i in bad["issues"] if i["severity"] == "error"}
    assert {"file", "row", "column", "severity", "code", "message"} <= set(bad["issues"][0])
    current = _ok(client.get(f"{BASE}/imports/current"))
    assert current["import_id"] == bad["import_id"]


def test_upload_refusals(sign_in: Callable[[str], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    unknown = client.post(f"{BASE}/imports", files={"notes.csv": ("notes.csv", b"a,b\n", "text/csv")})
    assert unknown.status_code == 400 and unknown.json()["code"] == "UNKNOWN_FILE"
    broken = client.post(f"{BASE}/imports", files={"archive": ("x.zip", b"not a zip", "application/zip")})
    assert broken.status_code == 400 and broken.json()["code"] == "ARCHIVE_INVALID"
    empty = client.post(
        f"{BASE}/imports", data={"note": "nothing"}, files={"x": ("x.txt", b"", "text/plain")}
    )
    assert empty.status_code == 400 and empty.json()["code"] == "NO_FILES"
    missing = client.post(
        f"{BASE}/imports/00000000-0000-4000-8000-000000000000/dry-run",
        json={"cutover": CUTOVER.isoformat()},
    )
    assert missing.status_code == 404


def test_permission_is_required(sign_in: Callable[[str], TestClient]) -> None:
    clerk = sign_in("LAW_CLERK")
    for response in (
        clerk.get(f"{BASE}/imports/current"),
        clerk.get(f"{BASE}/sample.zip"),
        clerk.post(f"{BASE}/imports", files=_csv_files()),
    ):
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "PERMISSION_DENIED"
