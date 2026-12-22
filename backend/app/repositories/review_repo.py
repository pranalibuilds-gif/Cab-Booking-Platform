import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.review import Review
from app.models.user import User


class DuplicateReviewError(ValueError):
    pass


class ReviewRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_ride_and_reviewer(
        self,
        ride_id: uuid.UUID,
        reviewer_id: uuid.UUID,
    ) -> Review | None:
        return await self.session.scalar(
            select(Review).where(
                Review.ride_id == ride_id,
                Review.reviewer_id == reviewer_id,
            )
        )

    async def create_review_and_update_rating(
        self,
        *,
        ride_id: uuid.UUID,
        reviewer_id: uuid.UUID,
        reviewee_id: uuid.UUID,
        rating: int,
        comment: str | None,
    ) -> Review:
        reviewee = await self.session.scalar(
            select(User)
            .where(User.id == reviewee_id)
            .with_for_update()
        )
        if reviewee is None:
            raise ValueError("Reviewee not found")

        review = Review(
            ride_id=ride_id,
            reviewer_id=reviewer_id,
            reviewee_id=reviewee_id,
            rating=rating,
            comment=comment,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(review)
                await self.session.flush()
                old_count = reviewee.rating_count
                old_avg = reviewee.rating_avg
                new_count = old_count + 1
                reviewee.rating_avg = ((old_avg * old_count) + rating) / new_count
                reviewee.rating_count = new_count
                await self.session.flush()
        except IntegrityError as exc:
            raise DuplicateReviewError("A review has already been submitted for this ride") from exc
        return review
