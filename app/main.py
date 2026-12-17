import logging
import os
from pathlib import Path

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.catalog import Catalog, Problem
from app.contracts import MediaStore, Notes
from app.cuts import LocalMediaStore, PostgresNotes
from app.cuts import create_router as cuts_router
from app.http_types import Id
from app.revision_api import create_router as revision_router
from app.revisions import Revisions

ROOT = Path(__file__).parent
templates = Jinja2Templates(directory=ROOT / "templates")


def create_app(notes: Notes | None = None, media: MediaStore | None = None) -> FastAPI:
    app = FastAPI(title="Off Script", version="1.0.0")
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    catalog = Catalog(
        notes or PostgresNotes(),
        media
        or LocalMediaStore(
            Path("/media"), share_source=os.getenv("OFFSCRIPT_DEV_MEDIA") == "1"
        ),
    )
    revisions = Revisions()
    app.include_router(cuts_router(catalog))
    app.include_router(revision_router(revisions))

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

    @app.get("/cuts/{id}", response_class=HTMLResponse, include_in_schema=False)
    def review(id: Id, request: Request) -> HTMLResponse:
        cut = catalog.cut(id)
        return templates.TemplateResponse(
            request=request,
            name="review.html",
            context={
                "cut": cut,
                "jobs": revisions.history(id),
            },
        )

    @app.get("/cuts/{id}/queue", response_class=HTMLResponse, include_in_schema=False)
    def queue(id: Id, request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request, name="queue.html", context={"jobs": revisions.history(id)}
        )

    return app


app = create_app()
