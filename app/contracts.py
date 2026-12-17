"""Public HTTP models and the interfaces shared with the player and workers."""

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, computed_field

type NoteStatus = Literal["open", "resolved"]
type RequestStatus = Literal[
    "queued", "running", "canceling", "canceled", "succeeded", "failed"
]


class Timing(BaseModel):
    fps_num: PositiveInt
    fps_den: PositiveInt
    total_frames: PositiveInt

    def frame_at(self, seconds: float | Fraction) -> int:
        """Call once when writing begins. Send the saved integer when submitting."""
        return Fraction(str(seconds)) * self.fps_num // self.fps_den


class Cut(Timing):
    id: int
    title: str
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": 1,
                    "title": "Cut A",
                    "fps_num": 30,
                    "fps_den": 1,
                    "total_frames": 2700,
                    "media_url": "/api/v1/cuts/1/media",
                }
            ]
        }
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def media_url(self) -> str:
        return f"/api/v1/cuts/{self.id}/media"


class NewNote(BaseModel):
    at_frame: Annotated[
        int,
        Field(
            strict=True,
            ge=0,
            description="Frame at writing start, strictly below total_frames",
        ),
    ]
    body: str = Field(pattern=r"\S")
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [{"at_frame": 2190, "body": "Tighten this pause."}]
        },
    )


class Note(NewNote):
    id: int
    cut_id: int
    status: NoteStatus
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": 7,
                    "cut_id": 1,
                    "at_frame": 2190,
                    "body": "Tighten this pause.",
                    "status": "open",
                }
            ]
        }
    )


class RequestInfo(BaseModel):
    id: int
    chain_id: int
    predecessor_id: int | None
    note_ids: list[int]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def status_url(self) -> str:
        return f"/api/v1/revision-requests/{self.id}"


class Submission(RequestInfo):
    status: Literal["queued"] = "queued"
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": 42,
                    "chain_id": 5,
                    "predecessor_id": None,
                    "status": "queued",
                    "note_ids": [7, 8],
                    "status_url": "/api/v1/revision-requests/42",
                }
            ]
        }
    )


class DependencyFailure(BaseModel):
    code: Literal["failed_dependency"] = "failed_dependency"
    failed_request_id: int


class WorkerFailure(BaseModel):
    code: Literal["worker_failure"] = "worker_failure"


class Revision(RequestInfo):
    status: RequestStatus
    result_draft_id: int | None
    error: DependencyFailure | WorkerFailure | None
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": 43,
                    "chain_id": 5,
                    "predecessor_id": 42,
                    "status": "failed",
                    "note_ids": [9],
                    "status_url": "/api/v1/revision-requests/43",
                    "result_draft_id": None,
                    "error": {"code": "failed_dependency", "failed_request_id": 42},
                }
            ]
        }
    )


class Batch(BaseModel):
    request_ids: list[int] = Field(examples=[[42, 43]])


class Snapshot(BaseModel, frozen=True):
    note_id: int
    body: str
    cut_id: int
    media_version: UUID
    at_frame: int
    fps_num: PositiveInt
    fps_den: PositiveInt


@dataclass(frozen=True)
class Work:
    request_id: int
    attempt: int
    input_cut_id: int
    snapshots: tuple[Snapshot, ...]


class Draft(Timing):
    title: str
    media_version: UUID


@dataclass(frozen=True)
class Media:
    path: Path
    mime_type: str


class MediaStore(Protocol):
    def resolve(self, version: UUID) -> Media | None: ...


class Notes(Protocol):
    def create(self, cut_id: int, note: NewNote) -> Note: ...
    def list_for_cut(self, cut_id: int, status: NoteStatus | None) -> list[Note]: ...


class Dispatch(Protocol):
    """A polling worker owns only the private output of its claimed attempt."""

    def claim(self) -> Work | None: ...
    def stopping(self, work: Work) -> bool: ...
    def stopped(self, work: Work, discard: Callable[[int, int], None]) -> bool: ...
    def publish(self, work: Work, draft: Draft) -> bool: ...
    def fail(self, work: Work) -> bool: ...
