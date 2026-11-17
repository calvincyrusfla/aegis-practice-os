"""Reset the demo database: drop everything, migrate, regenerate (docs/demo-edition.md section 11)."""

from __future__ import annotations

from datetime import date

from sqlalchemy import Connection, text

from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.demo.dates import default_anchor
from aegis.demo.generate import DEFAULT_SEED, GENERATOR_VERSION, GenerationSummary, generate

DEMO_ONLY_MESSAGE = "This command only runs in the demo edition. Set AEGIS_EDITION=demo."


class DemoOnlyError(Exception):
    """A demo-only command was run outside the demo edition."""

    code = "DEMO_ONLY"

    def __init__(self) -> None:
        super().__init__(DEMO_ONLY_MESSAGE)


class ResetError(Exception):
    """A reset step failed; ``step`` says which one."""

    def __init__(self, step: str, cause: Exception) -> None:
        super().__init__(f"Demo reset failed while trying to {step}: {cause}")
        self.step = step


_STATE_DDL = (
    "CREATE TABLE IF NOT EXISTS public.demo_state ("
    "singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton), "
    "seed INTEGER NOT NULL, anchor_date DATE NOT NULL, generator_version INTEGER NOT NULL, "
    "generated_at TIMESTAMPTZ NOT NULL, scenario TEXT)"
)


def _record_state(connection: Connection, seed: int, anchor: date) -> None:
    connection.execute(text(_STATE_DDL))
    connection.execute(text("GRANT SELECT ON public.demo_state TO PUBLIC"))
    connection.execute(text("DELETE FROM public.demo_state"))
    connection.execute(
        text(
            "INSERT INTO public.demo_state (seed, anchor_date, generator_version, generated_at) "
            "VALUES (:seed, :anchor, :version, now())"
        ),
        {"seed": seed, "anchor": anchor, "version": GENERATOR_VERSION},
    )


def reset(settings: Settings, seed: int = DEFAULT_SEED, anchor: date | None = None) -> GenerationSummary:
    """Reset the demo data and print a one-line summary (the command line)."""
    summary = reset_quietly(settings, seed, anchor)
    print(
        f"Demo data ready: seed {summary.seed}, anchor {summary.anchor.isoformat()}, "
        f"{summary.counts['clients']} clients, {summary.counts['matters']} matters"
    )
    return summary


def reset_quietly(
    settings: Settings, seed: int = DEFAULT_SEED, anchor: date | None = None
) -> GenerationSummary:
    """Reset the demo data without printing anything (used by the web route)."""
    if not settings.is_demo:
        raise DemoOnlyError()
    url = settings.require_database_url()
    anchor = anchor or default_anchor()

    step = "drop the existing data"
    try:
        engine = make_engine(url)
        try:
            with engine.begin() as connection:
                connection.execute(text("DROP SCHEMA public CASCADE"))
                connection.execute(text("CREATE SCHEMA public"))
                connection.execute(text("GRANT USAGE ON SCHEMA public TO PUBLIC"))
            step = "rebuild the database"
            upgrade_head(url)
            step = "generate the demo data"
            summary = generate(engine, seed, anchor)
            step = "record the demo state"
            with engine.begin() as connection:
                _record_state(connection, seed, anchor)
        finally:
            engine.dispose()
    except Exception as exc:
        raise ResetError(step, exc) from exc

    return summary
