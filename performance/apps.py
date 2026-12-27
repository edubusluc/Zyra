"""Configuración de la app ``performance``."""
from django.apps import AppConfig


class PerformanceConfig(AppConfig):
    """Grabaciones del reloj de cada cuenta y su comparativa."""
    default_auto_field = "django.db.models.BigAutoField"
    name = "performance"
