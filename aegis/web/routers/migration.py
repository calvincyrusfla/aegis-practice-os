"""JSON API for the Timeslips import under /api/migration (see docs/api-migration.md).

A thin layer over ``aegis.migration.service.TimeslipsImportService``: the service checks the
``manage_firm_settings`` permission and raises ``AegisError`` for refusals, which the app's error
handlers turn into ``{"code", "message"}`` JSON. In the demo edition the dry run writes into a
sandbox firm and commit is refused (``DEMO_DRY_RUN_ONLY``).
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from aegis.auth.permissions import Permission
from aegis.core.money import to_money
from aegis.errors import NotFound, PermissionDenied
from aegis.migration.samples import FILENAMES, build_sample
from aegis.migration.service import ImportOutcome, TimeslipsImportService, tieout_from_json
from aegis.migration.tieout import Figure, TieOut, TieOutRow, to_report_result
from aegis.reports.export import to_csv, to_pdf
from aegis.web.session import ApiError, CurrentUser, DbSession, SessionUser, app_settings

router = APIRouter(prefix="/api/migration")

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
# A zip may hold more than it weighs; refuse archives that unpack to more than this.
MAX_UNZIPPED_BYTES = 4 * MAX_UPLOAD_BYTES
ARCHIVE_FIELD = "archive"
PARSER_CODES = frozenset({"FILE_ERROR", "FILE_WARNING"})
DEMO_ONLY_MESSAGE = "This page is only available in the demo edition."

_BOUNDARY = re.compile(r'boundary=(?:"([^"]+)"|([^;\s]+))', re.IGNORECASE)
_PARAM = re.compile(r'(?:^|;)\s*(name|filename)="([^"]*)"', re.IGNORECASE)

# API figure key, TieOutRow attribute, whole minutes?
_FIGURES: tuple[tuple[str, str, bool], ...] = (
    ("unbilled_time", "unbilled_time", False),
    ("unbilled_expenses", "unbilled_expenses", False),
    ("ar_balance", "ar_balance", False),
    ("trust_balance", "trust_balance", False),
    ("hours", "total_minutes", True),
    ("billed_fees", "billed_fees", False),
)


class DryRunRequest(BaseModel):
    cutover: date
    operating_bank_account_id: UUID | None = None
    trust_bank_account_id: UUID | None = None


def _need(user: SessionUser) -> None:
    if Permission.manage_firm_settings not in user.permissions:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            "You don't have permission to import from Timeslips. Ask a managing partner to "
            "change your role.",
        )


def _service(request: Request, session: DbSession, user: CurrentUser) -> TimeslipsImportService:
    return TimeslipsImportService(session, user, demo=app_settings(request).is_demo)


Service = Annotated[TimeslipsImportService, Depends(_service)]


# --- upload parsing ---


def _too_large() -> ApiError:
    return ApiError(
        413,
        "UPLOAD_TOO_LARGE",
        "The upload is larger than 50 MB. Upload the nine CSV files, or a .zip holding them, "
        "under 50 MB.",
    )


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
        raise _too_large()
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_UPLOAD_BYTES:
            raise _too_large()
    return bytes(body)


def _bad_upload(code: str, message: str) -> ApiError:
    return ApiError(400, code, message)


def _parts(content_type: str, body: bytes) -> list[tuple[str, str, bytes]]:
    """The (field name, file name, content) of each part of a multipart/form-data body."""
    match = _BOUNDARY.search(content_type)
    if not content_type.lower().startswith("multipart/form-data") or match is None:
        raise _bad_upload(
            "UPLOAD_NOT_MULTIPART",
            "Send the Timeslips files as a multipart form: one field per CSV file, or one field "
            "\"archive\" with a .zip.",
        )
    delimiter = b"--" + (match.group(1) or match.group(2)).encode("latin-1")
    parts: list[tuple[str, str, bytes]] = []
    for chunk in body.split(delimiter)[1:]:
        if chunk.startswith(b"--"):
            break
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        head, separator, data = chunk.partition(b"\r\n\r\n")
        if not separator:
            continue
        if data.endswith(b"\r\n"):
            data = data[:-2]
        params: dict[str, str] = {}
        for line in head.decode("utf-8", errors="replace").split("\r\n"):
            key, _, value = line.partition(":")
            if key.strip().lower() == "content-disposition":
                params = {m.group(1).lower(): m.group(2) for m in _PARAM.finditer(value)}
        if "name" in params:
            parts.append((params["name"], params.get("filename", ""), data))
    return parts


def _base_name(name: str) -> str:
    return name.replace("\\", "/").rsplit("/", 1)[-1].strip().casefold()


def _from_zip(data: bytes) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            unpacked = 0
            for info in archive.infolist():
                name = _base_name(info.filename)
                if info.is_dir() or info.filename.startswith("__MACOSX/") or name not in FILENAMES:
                    continue
                if name in files:
                    raise _bad_upload("DUPLICATE_FILE", f"The .zip holds {name} twice. Keep one copy.")
                unpacked += info.file_size
                if unpacked > MAX_UNZIPPED_BYTES:
                    raise _too_large()
                files[name] = archive.read(info)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, EOFError, OSError):
        raise _bad_upload(
            "ARCHIVE_INVALID",
            "The .zip file could not be opened. Export the files from Timeslips again and zip them "
            "without a password.",
        ) from None
    if not files:
        raise _bad_upload(
            "ARCHIVE_EMPTY",
            "The .zip holds none of the Timeslips export files (" + ", ".join(FILENAMES) + ").",
        )
    return files


def _files_of(parts: list[tuple[str, str, bytes]]) -> dict[str, bytes]:
    archives = [data for field, _filename, data in parts if field == ARCHIVE_FIELD]
    csvs = [(field, filename, data) for field, filename, data in parts if field != ARCHIVE_FIELD]
    csvs = [p for p in csvs if _base_name(p[0]).endswith(".csv") or _base_name(p[1]).endswith(".csv")]
    if archives and csvs:
        raise _bad_upload(
            "UPLOAD_MIXED", "Upload one .zip on its own, or the CSV files without a .zip, not both."
        )
    if len(archives) > 1:
        raise _bad_upload("UPLOAD_MIXED", "Upload one .zip file at a time.")
    if archives:
        return _from_zip(archives[0])
    files: dict[str, bytes] = {}
    for field, filename, data in csvs:
        name = _base_name(field) if _base_name(field).endswith(".csv") else _base_name(filename)
        if name not in FILENAMES:
            raise _bad_upload(
                "UNKNOWN_FILE",
                f"{name} is not part of a Timeslips export. Expected " + ", ".join(FILENAMES) + ".",
            )
        if name in files:
            raise _bad_upload("DUPLICATE_FILE", f"{name} was uploaded twice. Upload it once.")
        files[name] = data
    if not files:
        raise _bad_upload("NO_FILES", "Choose the nine Timeslips CSV files or one .zip holding them.")
    return files


async def _uploaded(request: Request, user: CurrentUser) -> dict[str, bytes]:
    _need(user)
    body = await _read_body(request)
    return _files_of(_parts(request.headers.get("content-type", ""), body))


Uploaded = Annotated[dict[str, bytes], Depends(_uploaded)]


# --- responses ---


def _figure(figure: Figure, minutes: bool) -> dict[str, Any]:
    if minutes:
        return {
            "timeslips": int(figure.timeslips),
            "aegis": int(figure.aegis),
            "difference": int(figure.difference),
        }
    return {
        "timeslips": f"{to_money(figure.timeslips):f}",
        "aegis": f"{to_money(figure.aegis):f}",
        "difference": f"{to_money(figure.difference):f}",
    }


def _row(row: TieOutRow) -> dict[str, Any]:
    return {
        "matter": row.matter,
        "matter_number": row.matter_number,
        "found": row.found,
        "figures": {key: _figure(getattr(row, attr), minutes) for key, attr, minutes in _FIGURES},
    }


def tieout_payload(tieout: TieOut) -> dict[str, Any]:
    """The tie-out report as the import screen reads it (money as strings, hours in minutes)."""
    return {
        "cutover": tieout.cutover.isoformat(),
        "accepted": tieout.accepted,
        "differing": tieout.differing,
        "rows": [_row(r) for r in tieout.rows],
        "totals": _row(tieout.totals),
        "counts": [
            {
                "file": c.file,
                "in_file": c.in_file,
                "imported": c.imported,
                "difference": c.difference,
                "detail": c.detail,
            }
            for c in tieout.counts
        ],
    }


def _tieout_of(outcome: ImportOutcome) -> dict[str, Any] | None:
    if outcome.report is not None:
        return tieout_payload(outcome.report)
    if outcome.tieout is not None:
        return tieout_payload(tieout_from_json(outcome.tieout))
    return None


def _payload(outcome: ImportOutcome) -> dict[str, Any]:
    return {
        "import_id": str(outcome.import_id),
        "status": outcome.status,
        "cutover": outcome.cutover.isoformat(),
        "balances_as_of": None if outcome.balances_as_of is None else outcome.balances_as_of.isoformat(),
        "issues": [i.to_json() for i in outcome.issues],
        "error_count": len(outcome.errors),
        "warning_count": len(outcome.warnings),
        "tieout": _tieout_of(outcome),
    }


def _files_payload(service: TimeslipsImportService, import_id: UUID) -> list[dict[str, Any]]:
    return [
        {"name": f.name, "rows": f.rows, "sha256": f.sha256, "size_bytes": f.size_bytes}
        for f in service.files(import_id)
    ]


def _with_files(service: TimeslipsImportService, outcome: ImportOutcome) -> dict[str, Any]:
    """Upload issues (the parser's) in ``issues``; everything from the last run in ``dry_run_issues``."""
    out = _payload(outcome)
    files = _files_payload(service, outcome.import_id)
    out["files"] = files
    out["counts"] = {f["name"]: f["rows"] for f in files}
    if outcome.status != "STAGED":
        upload = [i for i in outcome.issues if i.code in PARSER_CODES]
        out["issues"] = [i.to_json() for i in upload]
        out["error_count"] = sum(1 for i in upload if i.severity == "error")
        out["warning_count"] = sum(1 for i in upload if i.severity == "warning")
        out["dry_run_issues"] = [i.to_json() for i in outcome.issues]
    else:
        out["dry_run_issues"] = []
    return out


def _download(content: bytes, media_type: str, filename: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _report(service: TimeslipsImportService, import_id: UUID) -> TieOut:
    report = service.report(import_id)
    if report is None:
        raise NotFound(
            "TIEOUT_NOT_FOUND",
            "This Timeslips import has no tie-out report yet. Run the dry run first.",
        )
    return report


# --- routes ---


@router.post("/imports")
def upload_import(files: Uploaded, service: Service) -> dict[str, Any]:
    outcome = service.stage(files)
    return _with_files(service, outcome)


@router.get("/imports/current")
def current_import(service: Service) -> dict[str, Any] | None:
    outcome = service.current()
    return None if outcome is None else _with_files(service, outcome)


@router.get("/imports/{import_id}")
def get_import(import_id: UUID, service: Service) -> dict[str, Any]:
    return _with_files(service, service.get(import_id))


@router.post("/imports/{import_id}/dry-run")
def dry_run_import(import_id: UUID, body: DryRunRequest, service: Service) -> dict[str, Any]:
    outcome = service.dry_run(
        import_id, body.cutover, body.operating_bank_account_id, body.trust_bank_account_id
    )
    return _payload(outcome)


@router.post("/imports/{import_id}/commit")
def commit_import(import_id: UUID, service: Service) -> dict[str, Any]:
    return _payload(service.commit(import_id))


@router.get("/imports/{import_id}/tieout.csv")
def tieout_csv(import_id: UUID, service: Service) -> Response:
    report = _report(service, import_id)
    content = to_csv(to_report_result(report)).encode("utf-8")
    return _download(content, "text/csv; charset=utf-8", f"timeslips-tieout-{report.cutover}.csv")


@router.get("/imports/{import_id}/tieout.pdf")
def tieout_pdf(import_id: UUID, service: Service, user: CurrentUser) -> Response:
    report = _report(service, import_id)
    content = to_pdf(to_report_result(report), user.firm_name)
    return _download(content, "application/pdf", f"timeslips-tieout-{report.cutover}.pdf")


@router.get("/sample.zip")
def sample_zip(request: Request, user: CurrentUser, with_errors: bool = False) -> Response:
    """The synthetic Marlow & Pierce export (demo edition only)."""
    if not app_settings(request).is_demo:
        raise ApiError(404, "NOT_FOUND", DEMO_ONLY_MESSAGE)
    _need(user)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in build_sample(with_errors=with_errors).items():
            archive.writestr(name, body.encode("utf-8"))
    filename = "timeslips-sample-with-mistakes.zip" if with_errors else "timeslips-sample.zip"
    return _download(buffer.getvalue(), "application/zip", filename)


__all__ = ["router", "tieout_payload"]
