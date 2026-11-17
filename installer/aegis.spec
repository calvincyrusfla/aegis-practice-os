# PyInstaller spec (one-folder build). Run through installer/build.ps1, which sets AEGIS_BRANDING.
import json
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

here = Path(SPECPATH)  # noqa: F821 - provided by PyInstaller
root = here.parent
branding = json.loads(Path(os.environ["AEGIS_BRANDING"]).read_text(encoding="utf-8"))
short_name = branding["short_name"]
icon = str(root / branding["icon"])

datas = [
    (str(here / "_build_info.json"), "."),
    (str(root / "aegis" / "web" / "static"), "aegis/web/static"),
    (str(root / "migrations"), "migrations"),
    (str(root / "alembic.ini"), "."),
    (str(here / "branding" / "_bundle"), "branding"),  # firm.json and the logo, written by build.ps1
]
datas += collect_data_files("reportlab")  # includes reportlab/fonts
datas += collect_data_files("tzdata")

hiddenimports = []
for pkg in ("uvicorn", "psycopg", "psycopg_binary", "alembic", "sqlalchemy.dialects.postgresql", "aegis"):
    hiddenimports += collect_submodules(pkg)

a = Analysis(  # noqa: F821
    [str(here / "launch.py")],
    pathex=[str(root)],
    datas=datas,
    hiddenimports=hiddenimports,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=short_name,
    console=False,
    icon=icon,
)
coll = COLLECT(exe, a.binaries, a.datas, name=short_name)  # noqa: F821
