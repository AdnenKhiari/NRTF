from fastapi import APIRouter

from app.api.v1 import readings, devices, health, stream, alerts, ai

api_router = APIRouter()

api_router.include_router(readings.router)
api_router.include_router(devices.router)
api_router.include_router(health.router)
api_router.include_router(stream.router)
api_router.include_router(alerts.router)
api_router.include_router(ai.router)
