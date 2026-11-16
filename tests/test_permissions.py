"""Permission matrix, walls and errors. All data here is synthetic."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from aegis.auth.permissions import (
    ROLE_PERMISSIONS,
    Permission,
    has_permission,
    is_walled,
    permissions_for,
    require_matter_access,
    require_permission,
    user_role_keys,
    visible_matters_clause,
)
from aegis.errors import AegisError, PeriodLocked, PermissionDenied, from_db_message
from aegis.models.matters import Matter
from aegis.models.platform import ROLE_KEY
from aegis.tenancy import firm_session


def test_every_role_key_has_a_permission_set() -> None:
    assert set(ROLE_PERMISSIONS) == set(ROLE_KEY)


def test_managing_partner_has_everything_in_demo() -> None:
    assert permissions_for(["MANAGING_PARTNER"], True) == frozenset(Permission)


def test_only_managing_partner_locks_periods() -> None:
    for key in ROLE_KEY:
        has = Permission.lock_periods in permissions_for([key], True)
        assert has == (key == "MANAGING_PARTNER")


def test_reset_demo_only_in_demo() -> None:
    for key in ROLE_KEY:
        assert Permission.reset_demo in permissions_for([key], True)
        assert Permission.reset_demo not in permissions_for([key], False)
    assert Permission.reset_demo not in permissions_for([], True)


def test_partner_lacks_admin_permissions() -> None:
    partner = ROLE_PERMISSIONS["PARTNER"]
    assert Permission.manage_users not in partner
    assert Permission.manage_firm_settings not in partner
    assert Permission.trust_approve_disbursement in partner


def test_associate_cannot_see_firm_financials() -> None:
    assert Permission.view_firm_financials not in ROLE_PERMISSIONS["ASSOCIATE"]


def test_manage_deadlines_per_role() -> None:
    allowed = {"MANAGING_PARTNER", "PARTNER", "OF_COUNSEL", "ASSOCIATE", "PARALEGAL"}
    for key in ROLE_KEY:
        assert (Permission.manage_deadlines in ROLE_PERMISSIONS[key]) == (key in allowed)


def test_verify_deadlines_per_role() -> None:
    allowed = {"MANAGING_PARTNER", "PARTNER", "OF_COUNSEL", "ASSOCIATE"}
    for key in ROLE_KEY:
        assert (Permission.verify_deadlines in ROLE_PERMISSIONS[key]) == (key in allowed)


def test_roles_combine() -> None:
    combined = permissions_for(["LAW_CLERK", "BOOKKEEPER"], False)
    assert Permission.record_time in combined
    assert Permission.trust_reconcile in combined


def test_from_db_message() -> None:
    error = from_db_message("PERIOD_LOCKED: The period is locked. Unlock it.")
    assert isinstance(error, PeriodLocked)
    assert error.code == "PERIOD_LOCKED"
    assert error.message == "The period is locked. Unlock it."
    other = from_db_message("TRUST_OVERDRAFT: Too much.")
    assert type(other) is AegisError
    assert other.code == "TRUST_OVERDRAFT"
    assert from_db_message("something else") is None


# ---- database tests -------------------------------------------------------------------------


@dataclass(frozen=True)
class World:
    firm: uuid.UUID
    users: dict[str, uuid.UUID]
    matter: uuid.UUID
    other_matter: uuid.UUID
    client: uuid.UUID
    bank: uuid.UUID


def _one(engine: Engine, sql: str, **params: Any) -> uuid.UUID:
    with engine.begin() as connection:
        value = connection.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def make_world(engine: Engine) -> World:
    firm = _one(engine, "INSERT INTO firms (name) VALUES ('Synthetic Firm') RETURNING firm_id")
    users: dict[str, uuid.UUID] = {}
    for key in ("MANAGING_PARTNER", "ASSOCIATE", "BOOKKEEPER"):
        user = _one(
            engine,
            "INSERT INTO users (firm_id, email, full_name) VALUES (:f, :e, :n) RETURNING user_id",
            f=firm,
            e=f"{key.lower()}@example.com",
            n=f"Test {key.title()}",
        )
        role = _one(
            engine,
            "INSERT INTO roles (firm_id, role_key, name) VALUES (:f, :k, :k) RETURNING role_id",
            f=firm,
            k=key,
        )
        with engine.begin() as connection:
            connection.execute(
                text("INSERT INTO user_roles (user_id, role_id, firm_id) VALUES (:u, :r, :f)"),
                {"u": user, "r": role, "f": firm},
            )
        users[key] = user
    client = _one(
        engine,
        "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status) "
        "VALUES (:f, 'CL-2026-0001', 'CORPORATE', 'Synthetic Client', 'ACTIVE') RETURNING client_id",
        f=firm,
    )
    matters: list[uuid.UUID] = []
    for number in ("2026-0001-001", "2026-0001-002"):
        matters.append(
            _one(
                engine,
                "INSERT INTO matters (firm_id, client_id, matter_number, title, practice_area, "
                "billing_arrangement, status, responsible_attorney_id) "
                "VALUES (:f, :c, :n, 'Synthetic matter', 'Civil litigation', 'HOURLY', 'OPEN', :u) "
                "RETURNING matter_id",
                f=firm,
                c=client,
                n=number,
                u=users["MANAGING_PARTNER"],
            )
        )
    bank = _one(
        engine,
        "INSERT INTO bank_accounts (firm_id, kind, trust_type, bank_name, account_last4, display_name) "
        "VALUES (:f, 'TRUST', 'IOLTA', 'Bayview Harbor Bank', '0001', 'Synthetic IOLTA') "
        "RETURNING bank_account_id",
        f=firm,
    )
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                "VALUES (:f, :m, :u, 'Synthetic screen', :c)"
            ),
            {"f": firm, "m": matters[0], "u": users["ASSOCIATE"], "c": users["MANAGING_PARTNER"]},
        )
    return World(firm, users, matters[0], matters[1], client, bank)


@pytest.fixture()
def world(db_engine: Engine) -> World:
    return make_world(db_engine)


@contextmanager
def acting(engine: Engine, world: World, role: str) -> Iterator[Session]:
    with firm_session(engine, world.firm, world.users[role]) as session:
        yield session


@pytest.mark.db
def test_role_keys_and_has_permission(db_engine: Engine, world: World) -> None:
    with acting(db_engine, world, "BOOKKEEPER") as session:
        user = world.users["BOOKKEEPER"]
        assert user_role_keys(session, user) == {"BOOKKEEPER"}
        assert has_permission(session, user, Permission.trust_reconcile, False)
        assert not has_permission(session, user, Permission.lock_periods, False)
        assert not has_permission(session, user, Permission.reset_demo, False)
        assert has_permission(session, user, Permission.reset_demo, True)


@pytest.mark.db
def test_require_permission_denied_names_the_action(db_engine: Engine, world: World) -> None:
    with acting(db_engine, world, "ASSOCIATE") as session:
        with pytest.raises(PermissionDenied) as caught:
            require_permission(
                session, world.users["ASSOCIATE"], Permission.lock_periods, False, "lock an accounting period"
            )
        assert caught.value.code == "PERMISSION_DENIED"
        assert "lock an accounting period" in caught.value.message
        require_permission(session, world.users["ASSOCIATE"], Permission.record_time, False, "record time")


@pytest.mark.db
def test_ethical_wall_denies_access(db_engine: Engine, world: World) -> None:
    associate = world.users["ASSOCIATE"]
    with acting(db_engine, world, "ASSOCIATE") as session:
        assert is_walled(session, associate, world.matter)
        assert not is_walled(session, associate, world.other_matter)
        with pytest.raises(PermissionDenied, match="ethical wall"):
            require_matter_access(session, associate, world.matter)
        require_matter_access(session, associate, world.other_matter)
        visible = session.query(Matter.matter_id).filter(visible_matters_clause(associate)).all()
        assert [row[0] for row in visible] == [world.other_matter]
    with acting(db_engine, world, "MANAGING_PARTNER") as session:
        assert not is_walled(session, world.users["MANAGING_PARTNER"], world.matter)
