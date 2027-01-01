import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import settings
from app.routers import audit, ce_features, decision_records, health
from app.security import audit as _audit_log  # noqa: F401 - hooks every write
from app.security.http import Hardening

if settings.auth_mode == "disabled":
    logging.getLogger("uvicorn.error").warning(
        "AUTH_MODE=disabled: anyone who can reach this API can change records"
    )

app = FastAPI(
    title="DevOpsLedger API",
    version="1.3.2",
    docs_url="/docs" if settings.enable_docs else None,
    redoc_url="/redoc" if settings.enable_docs else None,
)

app.add_middleware(Hardening)


@app.exception_handler(LookupError)
async def _deleted_meanwhile(_: Request, exc: LookupError) -> JSONResponse:
    if type(exc) is not LookupError:  # KeyError and IndexError are bugs, not a missing record
        raise exc
    return JSONResponse({"detail": "Decision record not found"}, status_code=404)
app.include_router(health.router, tags=["system"])
app.include_router(decision_records.router, tags=["decision-records"])
app.include_router(ce_features.router, tags=["community-edition"])
app.include_router(audit.router, tags=["audit"])
