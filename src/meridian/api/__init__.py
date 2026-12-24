from fastapi import APIRouter

from meridian.api.auth import router as auth_router
from meridian.api.cases import router as cases_router
from meridian.api.copilot import router as copilot_router
from meridian.api.corrections import router as corrections_router
from meridian.api.imports import router as imports_router
from meridian.api.integrations import external
from meridian.api.integrations import router as integration_router
from meridian.api.jobs import router as jobs_router
from meridian.api.me import router as me_router
from meridian.api.settings import router as settings_router

api_router = APIRouter()
api_router.include_router(jobs_router, tags=["investigation jobs"])
api_router.include_router(settings_router, tags=["investigation settings"])
api_router.include_router(auth_router, tags=["identity"])
api_router.include_router(me_router, tags=["identity"])
api_router.include_router(cases_router, prefix="/cases", tags=["cases"])
api_router.include_router(copilot_router, prefix="/cases", tags=["copilot"])

api_router.include_router(imports_router, tags=["intake"])
api_router.include_router(corrections_router, tags=["corrections"])


api_router.include_router(integration_router, tags=["integration settings"])
api_router.include_router(external, tags=["bank API v1"])
