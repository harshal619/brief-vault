import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import get_settings
from app.db import engine
from app.exceptions import DomainError, RequestTooLarge
from app.routers import auth, documents, invitations, matters, users

logger = logging.getLogger("lawit")
settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Fails fast on development defaults rather than serving with them.
    settings.validate_for_production()
    logging.basicConfig(
        level=logging.DEBUG if settings.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    yield


app = FastAPI(
    lifespan=lifespan,
    title="Law-IT",
    description="Document & matter management for Indian solo/small-firm lawyers",
    version="0.1.0",
)

# Everything the frontend talks to is versioned. /health and /ready are
# deliberately NOT — they are ops endpoints for a load balancer, and a
# probe URL that moves with an API version is a probe that breaks.
API_PREFIX = "/v1"

app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(matters.router, prefix=API_PREFIX)
app.include_router(documents.router, prefix=API_PREFIX)
app.include_router(invitations.router, prefix=API_PREFIX)
app.include_router(users.router, prefix=API_PREFIX)

# Browsers block cross-origin XHR unless the server opts in, so without
# this the React app fails on its first request. Origins are explicit:
# allow_origins=["*"] cannot be combined with credentials, and a wildcard
# on an app holding privileged client material is wrong regardless.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    expose_headers=["X-Request-ID"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Attach a request id and refuse oversized bodies.

    The id goes into every log line for this request and into the response
    header, so a user reporting a failure can be traced to the exact log
    entry without searching by timestamp.
    """
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id

    # Upload routes carry files; everything else gets the tight cap.
    is_upload = request.method == "POST" and request.url.path.endswith("/documents")
    ceiling = settings.max_upload_bytes if is_upload else settings.max_request_bytes

    declared = request.headers.get("content-length")
    if declared and int(declared) > ceiling:
        logger.warning("request_too_large id=%s bytes=%s", request_id, declared)
        return JSONResponse(
            {"detail": RequestTooLarge.message}, status_code=RequestTooLarge.status_code
        )

    response = await call_next(request)
    response.headers["x-request-id"] = request_id
    return response


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    """Domain exceptions carry a safe, client-visible message."""
    logger.info(
        "domain_error id=%s status=%s type=%s",
        getattr(request.state, "request_id", "-"),
        exc.status_code,
        type(exc).__name__,
    )
    return JSONResponse({"detail": exc.message}, status_code=exc.status_code)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Never let an unhandled error reach the client verbatim.

    Driver errors embed row values, and our rows are privileged client
    material — a psycopg message can contain a matter title or a client
    name. The real exception goes to the log (and GlitchTip); the client
    gets a request id to quote.
    """
    request_id = getattr(request.state, "request_id", "-")
    logger.exception("unhandled_error id=%s", request_id)
    return JSONResponse(
        {"detail": "Internal error", "request_id": request_id}, status_code=500
    )


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    """Liveness: is this process up? Deliberately does not touch the DB."""
    return {"status": "ok"}


@app.get("/ready", tags=["ops"])
def ready():
    """Readiness: can this process actually serve?

    Separate from /health because a process with a dead connection pool is
    alive but useless, and a load balancer needs to stop routing to it.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        logger.exception("readiness_check_failed")
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ready"}
