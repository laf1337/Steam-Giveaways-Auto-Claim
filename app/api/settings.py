"""Настройки, которые меняются из панели."""

from fastapi import APIRouter

from app.api.deps import Protected, ServicesDep
from app.models import PanelSettings

router = APIRouter(prefix="/settings", tags=["settings"], dependencies=[Protected])


@router.get("")
def get_settings(services: ServicesDep) -> PanelSettings:
    return PanelSettings(language=services.db.get_language())


@router.patch("")
def update_settings(body: PanelSettings, services: ServicesDep) -> PanelSettings:
    services.db.set_language(body.language)
    return body
