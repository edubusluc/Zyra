"""Señales del back-office: limpieza de la actividad al cerrar sesión y alta de cada cuenta nueva."""
from django.conf import settings
from django.contrib.auth.signals import user_logged_out
from django.db.models.signals import post_save
from django.dispatch import receiver

from allauth.account.signals import user_logged_in

from . import logins, signup

from .middleware import activity_cache, activity_cache_key
from .models import LoginStat, SignupInfo, UserActivity


@receiver(user_logged_out)
def forget_activity(sender, user, **kwargs):
    """Quien cierra sesión deja de contar como conectado."""
    if user is not None:
        UserActivity.objects.filter(user=user).delete()
        activity_cache().delete(activity_cache_key(user.pk))


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def record_signup(sender, instance, created, raw=False, **kwargs):
    """Al crearse una cuenta, anota cómo (contraseña, Google, Apple) y desde dónde (web, app) se dio de alta."""
    if created and not raw:
        method, platform = signup.current()
        SignupInfo.objects.get_or_create(user=instance, defaults={"method": method, "platform": platform})


@receiver(user_logged_in)
def record_social_login(sender, request=None, user=None, sociallogin=None, **kwargs):
    """Una entrada correcta con Google o Apple desde la web (allauth) suma al contador de inicios de sesión."""
    provider = getattr(getattr(sociallogin, "account", None), "provider", "")
    if provider in (signup.GOOGLE, signup.APPLE):
        logins.record(provider, LoginStat.OK)
