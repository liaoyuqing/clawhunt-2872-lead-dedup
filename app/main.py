"""FastAPI application factory."""
from __future__ import annotations

from fastapi import FastAPI

from app.api.leads import router as leads_router


def create_app() -> FastAPI:
    app = FastAPI(
        title="CRM lead dedup and merge",
        version="1.0.0",
        description="S2-CRM-037: duplicate detection, member hint and merge retention rules.",
    )
    app.include_router(leads_router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()