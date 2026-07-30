import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.routes.sessions import router as sessions_router
from .config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

app = FastAPI(title="AI Session Reviewer", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(sessions_router)


@app.on_event("startup")
def on_startup():
    # Fail fast and loudly at boot rather than 20 minutes into a Celery job
    # when the analysis stage discovers there's no API key.
    settings.validate()

    if not settings.AUTH_ENABLED:
        logging.getLogger(__name__).warning(
            "AUTH_ENABLED=false — /api/sessions is unauthenticated. "
            "Never run this way anywhere reachable beyond localhost."
        )

    # Tables are Alembic's job (`alembic upgrade head`), not the app's.


@app.get("/health")
def health():
    return {"status": "ok"}
