from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from app.api.routes import router
from app.database import DATABASE_URL, create_database_engine
from app.models import Base


def create_app(database_url: str = DATABASE_URL) -> FastAPI:
    engine = create_database_engine(database_url)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        Base.metadata.create_all(bind=engine)
        yield
        engine.dispose()

    application = FastAPI(
        title="Cognify Support API",
        description="Local-first customer, payment, ticket, and conversation APIs.",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.session_factory = session_factory
    application.include_router(router, prefix="/api/v1")
    return application


app = create_app()
