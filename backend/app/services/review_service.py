from fastapi import HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ride import RideStatus
from app.models.user import User
from app.repositories.review_repo import DuplicateReviewError, ReviewRepository
from app.repositories.ride_repo import RideRepository
from app.schemas.review import ReviewCreateRequest


class ReviewService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.reviews = ReviewRepository(session)
        self.rides = RideRepository(session)

    async def get_my_review(self, ride_id, reviewer: User):
        ride = await self.rides.get_by_id(ride_id)
        if ride is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ride not found")
        if reviewer.id not in (ride.rider_id, ride.driver_id):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Ride participant required")
        if ride.status != RideStatus.COMPLETED:
            raise HTTPException(status.HTTP_409_CONFLICT, "Reviews require a completed ride")
        return await self.reviews.get_by_ride_and_reviewer(ride_id, reviewer.id)

    async def submit_review(
        self,
        ride_id,
        reviewer: User,
        payload: ReviewCreateRequest,
    ):
        ride = await self.rides.get_by_id(ride_id)
        if ride is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ride not found")
        if ride.status != RideStatus.COMPLETED:
            raise HTTPException(status.HTTP_409_CONFLICT, "Reviews require a completed ride")
        if reviewer.id not in (ride.rider_id, ride.driver_id):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Ride participant required")

        if reviewer.id == ride.rider_id:
            reviewee_id = ride.driver_id
        else:
            reviewee_id = ride.rider_id
        if reviewee_id is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Ride has no assigned reviewee")

        try:
            review = await self.reviews.create_review_and_update_rating(
                ride_id=ride_id,
                reviewer_id=reviewer.id,
                reviewee_id=reviewee_id,
                rating=payload.rating,
                comment=payload.comment,
            )
            await self.session.commit()
            await self.session.refresh(review)
            return review
        except DuplicateReviewError as exc:
            await self.session.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        except SQLAlchemyError:
            await self.session.rollback()
            raise
