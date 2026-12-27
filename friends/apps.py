"""Configuración de la app ``friends``."""
from django.apps import AppConfig


class FriendsConfig(AppConfig):
    """Partidos que las personas apuntan por su cuenta, sin club."""
    default_auto_field = "django.db.models.BigAutoField"
    name = "friends"
