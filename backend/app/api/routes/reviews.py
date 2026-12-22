import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.review import Review
from app.models.user import User
from app.schemas.review import ReviewCreateRequest, ReviewResponse
from app.services.review_service import ReviewService

router = APIRouter(prefix="/api/rides", tags=["reviews"])


@router.get("/{ride_id}/reviews/me", response_model=ReviewResponse | None)
async def get_my_review(
    ride_id: uuid.UUID,
    reviewer: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db),
) -> Review | None:
    return await ReviewService(session).get_my_review(ride_id, reviewer)


@router.post(
    "/{ride_id}/reviews",
    response_model=ReviewResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_review(
    ride_id: uuid.UUID,
    request: ReviewCreateRequest,
    reviewer: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db),
) -> Review:
    return await ReviewService(session).submit_review(ride_id, reviewer, request)
