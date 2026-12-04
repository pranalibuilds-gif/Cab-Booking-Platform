from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from sqlalchemy import text

from app.api.routes.auth import router as auth_router
from app.api.routes.drivers import router as drivers_router
from app.api.routes.rides import router as rides_router
from app.api.routes.reviews import router as reviews_router
from app.api.routes.webhooks import router as webhooks_router
from app.api.ws.routes import router as websocket_router
from app.core.config import get_settings
from app.core.database import engine


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.redis_client = Redis.from_url(
        get_settings().redis_url,
        decode_responses=True,
    )
    try:
        yield
    finally:
        await application.state.redis_client.aclose()
        await engine.dispose()


app = FastAPI(title="Cab Booking Platform API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in get_settings().cors_origins.split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router)
app.include_router(drivers_router)
app.include_router(rides_router)
app.include_router(reviews_router)
app.include_router(webhooks_router)
app.include_router(websocket_router)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    redis_client = app.state.redis_client
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        await redis_client.ping()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database or Redis is unavailable") from exc
    return {"status": "ok"}
