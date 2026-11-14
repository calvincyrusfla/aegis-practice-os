"""Reset the demo database: drop everything, migrate, regenerate (docs/demo-edition.md section 11)."""

from __future__ import annotations

from datetime import date

from sqlalchemy import text

from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.demo.dates import default_anchor
from aegis.demo.generate import DEFAULT_SEED, GenerationSummary, generate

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


def reset(settings: Settings, seed: int = DEFAULT_SEED, anchor: date | None = None) -> GenerationSummary:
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
        finally:
            engine.dispose()
    except Exception as exc:
        raise ResetError(step, exc) from exc

    print(
        f"Demo data ready: seed {seed}, anchor {anchor.isoformat()}, "
        f"{summary.counts['clients']} clients, {summary.counts['matters']} matters"
    )
    return summary
