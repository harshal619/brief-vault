from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.routers import auth, clients, matters


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Fails fast on development defaults rather than serving with them.
    get_settings().validate_for_production()
    yield


app = FastAPI(
    lifespan=lifespan,
    title="Law-IT",
    description="Document & matter management for Indian solo/small-firm lawyers",
    version="0.1.0",
)

app.include_router(auth.router)
app.include_router(clients.router)
app.include_router(matters.router)


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    return {"status": "ok"}
