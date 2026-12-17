import logging
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import APIRouter, FastAPI, Header, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, BeforeValidator, ConfigDict

from app.catalog import Catalog, Problem
from app.contracts import (
    Batch,
    Cut,
    MediaStore,
    NewNote,
    Note,
    Notes,
    NoteStatus,
    Revision,
    Submission,
)
from app.revisions import Revisions

ROOT = Path(__file__).parent
templates = Jinja2Templates(directory=ROOT / "templates")


def integer_path(value: str) -> str:
    # Pydantic's default integer coercion also accepts strings like "1.0".
    if not value.isascii() or not value.isdecimal():
        raise ValueError("Expected a decimal integer ID")
    return value


Id = Annotated[int, PathParam(gt=0, le=2**63 - 1), BeforeValidator(integer_path)]


class NoteFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: NoteStatus | None = None


class Error(BaseModel):
    detail: str


def create_app(notes: Notes | None = None, media: MediaStore | None = None) -> FastAPI:
    app = FastAPI(title="Off Script", version="1.0.0")
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    catalog = Catalog(notes, media)
    revisions = Revisions()
    api = APIRouter(
        prefix="/api/v1",
        responses={404: {"model": Error}, 422: {"model": Error}, 503: {"model": Error}},
    )

    @app.exception_handler(psycopg.Error)
    async def database_error(request: Request, exc: psycopg.Error) -> JSONResponse:
        logging.getLogger(__name__).exception("Database operation failed")
        return JSONResponse({"detail": "Database operation failed"}, status_code=503)

    @app.exception_handler(Problem)
    async def problem(request: Request, exc: Problem) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        error = exc.errors()[0]
        field = ".".join(map(str, error["loc"]))
        return JSONResponse({"detail": f"{field}: {error['msg']}"}, status_code=422)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def home(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request, name="index.html", context={"cuts": catalog.cuts()}
        )

    @api.get("/cuts/{id}")
    def cut(id: Id) -> Cut:
        return catalog.cut(id)

    @api.get(
        "/cuts/{id}/media",
        response_class=FileResponse,
        responses={
            200: {
                "description": "Full media in its native MIME type",
                "content": {"video/mp4": {}},
            },
            206: {"description": "Requested byte range", "content": {"video/mp4": {}}},
            416: {"description": "Range outside the media"},
        },
    )
    def stream(
        id: Id,
        range_header: Annotated[
            str | None, Header(alias="Range", examples=["bytes=0-1023"])
        ] = None,
    ) -> FileResponse:
        """Stream the selected media. FileResponse handles byte ranges and If-Range."""
        asset = catalog.asset(id)
        return FileResponse(asset.path, media_type=asset.mime_type)

    @api.post("/cuts/{id}/notes", status_code=201, responses={501: {"model": Error}})
    def create_note(id: Id, note: NewNote) -> Note:
        """Capture floor(seconds × fps_num / fps_den) once when writing starts."""
        return catalog.create_note(id, note)

    @api.get("/cuts/{id}/notes", responses={501: {"model": Error}})
    def list_notes(id: Id, filters: Annotated[NoteFilter, Query()]) -> list[Note]:
        return catalog.list_notes(id, filters.status)

    @api.post(
        "/cuts/{id}/revision-requests",
        status_code=202,
        responses={409: {"model": Error}},
    )
    async def submit(
        id: Id,
        request: Request,
        key: Annotated[
            str, Header(alias="Idempotency-Key", pattern=r"\S", max_length=256)
        ],
    ) -> Submission:
        """Submit all eligible notes. Reuse the key only to replay this receipt."""
        if await request.body() or request.query_params:
            raise Problem(422, "Submit without a body or selection")
        return await run_in_threadpool(revisions.submit, id, key)

    @api.get("/revision-requests/{id}")
    def poll(id: Id) -> Revision:
        return revisions.get(id)

    @api.get("/cuts/{id}/revision-requests")
    def history(id: Id) -> list[Revision]:
        return revisions.history(id)

    @api.post(
        "/revision-requests/{id}/cancel",
        responses={202: {"model": Revision}, 409: {"model": Error}},
    )
    def cancel(id: Id, response: Response) -> Revision:
        result = revisions.cancel(id)
        if result.status == "canceling":
            response.status_code = 202
        return result

    @api.post("/cuts/{id}/revision-requests/cancel-all", status_code=202)
    def cancel_all(id: Id) -> Batch:
        return revisions.cancel_all(id)

    @api.post(
        "/revision-requests/{id}/retry",
        status_code=202,
        responses={409: {"model": Error}},
    )
    def retry(id: Id) -> Batch:
        """Retry the original failure and its failed dependents in order."""
        return revisions.retry(id)

    app.include_router(api)
    return app


app = create_app()
