from typing import Annotated

from fastapi import APIRouter, Header, Path, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, BeforeValidator, ConfigDict

from app.catalog import Catalog
from app.contracts import Cut, NewNote, Note, NoteStatus


def integer_path(value: str) -> str:
    # Pydantic's default integer coercion also accepts strings like "1.0".
    if not value.isascii() or not value.isdecimal():
        raise ValueError("Expected a decimal integer ID")
    return value


Id = Annotated[int, Path(gt=0, le=2**63 - 1), BeforeValidator(integer_path)]


class Error(BaseModel):
    detail: str


class NoteFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: NoteStatus | None = None


def create_router(catalog: Catalog) -> APIRouter:
    """Mount this router on an app with the standard Off Script error handlers."""
    api = APIRouter(
        prefix="/api/v1",
        responses={404: {"model": Error}, 422: {"model": Error}, 503: {"model": Error}},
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

    @api.post("/cuts/{id}/notes", status_code=201)
    def create_note(id: Id, note: NewNote) -> Note:
        """Capture floor(seconds × fps_num / fps_den) once when writing starts."""
        return catalog.create_note(id, note)

    @api.get("/cuts/{id}/notes")
    def list_notes(id: Id, filters: Annotated[NoteFilter, Query()]) -> list[Note]:
        return catalog.list_notes(id, filters.status)

    return api
