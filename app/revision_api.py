"""HTTP adapter for the shared transactional revision service."""

from typing import Annotated

from fastapi import APIRouter, Header, Request, Response
from fastapi.concurrency import run_in_threadpool

from app.catalog import Problem
from app.contracts import Batch, Revision, Submission
from app.http_types import Error, Id
from app.revisions import Revisions


def create_router(revisions: Revisions) -> APIRouter:
    api = APIRouter(
        prefix="/api/v1",
        responses={404: {"model": Error}, 422: {"model": Error}, 503: {"model": Error}},
    )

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

    return api
