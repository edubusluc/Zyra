"""Interruptor «SNP en la app móvil»: con él apagado, la app no conecta con SNP y se hace desde la web."""
from django.utils.translation import gettext as _

from players import snp_service

from .errors import ApiError


def ensure_available():
    """Lanza 403 ``snp_web_only`` si el personal ha apagado SNP en la app móvil (la web sigue funcionando)."""
    if not snp_service.app_enabled():
        raise ApiError("snp_web_only", _("Esta opción está disponible en la web de Zyra."), 403)
