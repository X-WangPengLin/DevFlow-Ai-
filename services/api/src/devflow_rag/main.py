import logging

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from devflow_rag.api.routes import router
from devflow_rag import access
from devflow_rag.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()
app = FastAPI(title="DevFlow RAG API", version="0.1.0",
              docs_url=None if settings.auth_mode == "session" else "/docs",
              redoc_url=None if settings.auth_mode == "session" else "/redoc",
              openapi_url=None if settings.auth_mode == "session" else "/openapi.json")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def deployment_headers(request: Request, call_next):
    if request.method == "POST" and request.url.path.endswith("/documents"):
        size = request.headers.get("content-length")
        if size and size.isdecimal() and int(size) > settings.max_upload_bytes + 65536:
            return JSONResponse(status_code=413, content={"detail": "Upload exceeds request limit"})
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    detail = [{"field": list(error["loc"]), "type": error["type"]} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"error": "validation_error", "detail": detail})


@app.exception_handler(Exception)
async def unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
    logger.error("Unhandled request error (%s)", type(exc).__name__)
    return JSONResponse(status_code=500, content={"error": "internal_server_error"})


app.include_router(access.router)
app.include_router(router, dependencies=[Depends(access.authorize)])
