"""
Main FastAPI application entry point.

Initializes the FastAPI app with CORS middleware, custom exception handlers,
and registers all API route endpoints under /api.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.core.config import settings
from app.core.exceptions import CycloneAPIError

# Configure structured logging
logging.basicConfig(
    level=logging.INFO if not settings.app_debug else logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("cyclone_api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan event handler: preload ML models on server start."""
    try:
        from app.ml.prediction_service import prediction_service
        logger.info("FastAPI Lifespan: Preloading Cyclosence ML multi-horizon track models...")
        loaded = prediction_service.load_models()
        if loaded:
            logger.info("FastAPI Lifespan: All 5 ML track models (6h to 72h) successfully loaded.")
        else:
            logger.warning("FastAPI Lifespan: ML models not loaded: %s", prediction_service._load_error)
    except Exception as exc:
        logger.error("FastAPI Lifespan: Unexpected error preloading ML models: %s", exc)
    yield


app = FastAPI(
    title="Cyclone AI Monitoring & Prediction API",
    description=(
        "Backend API for India Meteorological Department (IMD) Cyclone AI platform. "
        "Provides weather tracking, active storm telemetry, early warnings, and ML prediction architecture."
    ),
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# ── CORS Middleware ──
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Global Exception Handlers ──
@app.exception_handler(CycloneAPIError)
async def handle_cyclone_api_error(request: Request, exc: CycloneAPIError) -> JSONResponse:
    """Handle custom application-level exceptions cleanly."""
    logger.warning("Application error on %s: %s", request.url.path, exc.message)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "status": "error",
            "message": exc.message,
            "path": request.url.path,
        },
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Handle Pydantic request validation errors."""
    logger.info("Validation error on %s: %s", request.url.path, exc.errors())
    formatted_errors = [
        {"field": " -> ".join(str(loc) for loc in err["loc"]), "message": err["msg"]}
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "status": "error",
            "message": "Input validation failed",
            "errors": formatted_errors,
            "path": request.url.path,
        },
    )


@app.exception_handler(Exception)
async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all for unhandled server exceptions."""
    logger.exception("Unhandled server exception on %s: %s", request.url.path, exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "status": "error",
            "message": "An internal server error occurred",
            "path": request.url.path,
        },
    )


# ── Register Routers ──
app.include_router(api_router)


@app.get("/", tags=["Root"])
async def root_redirect():
    """Welcome endpoint pointing to interactive API documentation."""
    return {
        "service": "Cyclone AI Backend API",
        "version": "1.0.0",
        "documentation": "/docs",
        "health_check": "/api/health",
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=settings.app_debug,
    )
