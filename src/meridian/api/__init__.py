from fastapi import APIRouter

from meridian.api.cases import router as cases_router
from meridian.api.copilot import router as copilot_router
from meridian.api.me import router as me_router

api_router = APIRouter()
api_router.include_router(me_router, tags=["identity"])
api_router.include_router(cases_router, prefix="/cases", tags=["cases"])
api_router.include_router(copilot_router, prefix="/cases", tags=["copilot"])
