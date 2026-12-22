"""The mistake notebook, the spaced-review queue and the post-battle gate.

Every route works on the caller's own data only. Grading happens in
`ReviewService`; a question on the caller's open Benchmark Exam paper is
refused with 409, exactly as `POST /challenges/{id}/check` refuses it.
"""

from typing import Annotated, NoReturn

from fastapi import APIRouter, HTTPException, Query, status

from app.api.dependencies import CurrentUser, GrammarServiceDependency, ReviewServiceDependency
from app.api.rate_limit import limit_by_user
from app.api.routes.content._content_errors import raise_content_http_error
from app.core import rate_limit_policies as limits
from app.core.exceptions import (
    ApplicationError,
    ChallengeNotInRemediationError,
    GrammarPointNotLearntError,
    MistakeNotFoundError,
    RemediationNotFoundError,
)
from app.schemas.review.grammar import GrammarOverview
from app.schemas.review.review import (
    MistakeFilter,
    MistakePage,
    RemediationAnswerResult,
    RemediationBrief,
    RemediationRead,
    ReviewAnswerRequest,
    ReviewAnswerResult,
    ReviewSession,
    ReviewSummary,
)

router = APIRouter()

_NOT_FOUND = {
    RemediationNotFoundError: "REMEDIATION_NOT_FOUND",
    ChallengeNotInRemediationError: "CHALLENGE_NOT_IN_REMEDIATION",
    MistakeNotFoundError: "MISTAKE_NOT_FOUND",
    GrammarPointNotLearntError: "GRAMMAR_POINT_NOT_LEARNT",
}


def _raise(exc: ApplicationError) -> NoReturn:
    for error_type, code in _NOT_FOUND.items():
        if isinstance(exc, error_type):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=code) from exc
    raise_content_http_error(exc)


@router.get("/summary", response_model=ReviewSummary)
async def get_summary(current_user: CurrentUser, service: ReviewServiceDependency) -> ReviewSummary:
    return await service.summary(current_user.id)


@router.get("/remediations", response_model=list[RemediationBrief])
async def list_remediations(
    current_user: CurrentUser, service: ReviewServiceDependency
) -> list[RemediationBrief]:
    """Every gate still open, so the learn path can mark those lessons."""
    return await service.list_open_remediations(current_user.id)


@router.get("/remediations/{lesson_id}", response_model=RemediationRead)
async def get_remediation(
    lesson_id: str, current_user: CurrentUser, service: ReviewServiceDependency
) -> RemediationRead:
    try:
        return await service.get_remediation(current_user.id, lesson_id)
    except ApplicationError as exc:
        _raise(exc)


@router.post(
    "/remediations/{lesson_id}/answer",
    response_model=RemediationAnswerResult,
    dependencies=[limit_by_user("check-answer", limits.CHECK_ANSWER_PER_USER)],
)
async def answer_remediation(
    lesson_id: str,
    data: ReviewAnswerRequest,
    current_user: CurrentUser,
    service: ReviewServiceDependency,
) -> RemediationAnswerResult:
    try:
        return await service.answer_remediation(current_user.id, lesson_id, data)
    except ApplicationError as exc:
        _raise(exc)


@router.get("/mistakes", response_model=MistakePage)
async def list_mistakes(
    current_user: CurrentUser,
    service: ReviewServiceDependency,
    status_filter: Annotated[MistakeFilter, Query(alias="status")] = MistakeFilter.ALL,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MistakePage:
    return await service.list_mistakes(current_user.id, status_filter, limit, offset)


@router.get("/grammar", response_model=GrammarOverview)
async def get_grammar_overview(
    current_user: CurrentUser, service: GrammarServiceDependency
) -> GrammarOverview:
    return await service.overview(current_user.id)


@router.get("/grammar/{review_key}/practice", response_model=ReviewSession)
async def get_grammar_practice(
    review_key: str, current_user: CurrentUser, service: GrammarServiceDependency
) -> ReviewSession:
    """Questions on one learnt point. Answers go to `/session/answer`."""
    try:
        return await service.practice(current_user.id, review_key)
    except ApplicationError as exc:
        _raise(exc)


@router.get("/session", response_model=ReviewSession)
async def get_session(
    current_user: CurrentUser,
    service: ReviewServiceDependency,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> ReviewSession:
    return await service.due_session(current_user.id, limit)


@router.post(
    "/session/answer",
    response_model=ReviewAnswerResult,
    dependencies=[limit_by_user("check-answer", limits.CHECK_ANSWER_PER_USER)],
)
async def answer_review(
    data: ReviewAnswerRequest, current_user: CurrentUser, service: ReviewServiceDependency
) -> ReviewAnswerResult:
    try:
        return await service.answer_review(current_user.id, data)
    except ApplicationError as exc:
        _raise(exc)
