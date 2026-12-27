"""Formato de las cifras de Rendimiento: duraciones, diferencias con signo y datos que faltan."""
from django import template
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

register = template.Library()

MISSING = "–"
MINUS = "−"


@register.filter
def duration(seconds):
    """Duración corta: «58 min» o «1 h 05»; un guion si no hay dato."""
    if seconds is None:
        return MISSING
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60:02d}"


@register.filter
def figure(value):
    """La cifra redondeada, o un guion si no hay dato."""
    return MISSING if value is None else str(round(value))


@register.filter
def percent(value):
    """Porcentaje («19 %», o «19%» en inglés), o un guion si no hay dato."""
    space = " " if translation.get_language() == "es" else ""
    return MISSING if value is None else f"{round(value)}{space}%"


def signed(value, unit=""):
    """Diferencia con su signo («+18», «−2 min»); vacío si no hay dato."""
    if value is None:
        return ""
    value = round(value)
    if value < 0:
        return f"{MINUS}{-value}{unit}"
    return f"{'+' if value else ''}{value}{unit}"


@register.filter
def day_long(moment):
    """Día y hora de una grabación: «Sábado 19 de diciembre, 10:30»."""
    local = timezone.localtime(moment)
    text = date_format(local, _("l j \\d\\e F"))
    return f"{text[:1].upper()}{text[1:]}, {local:%H:%M}"


@register.filter
def local_day(moment):
    """Día de una grabación como lo escribe un campo de fecha: «2026-12-19»."""
    return timezone.localtime(moment).date().isoformat()


@register.filter
def hour(moment):
    """Hora a la que empezó: «10:30»."""
    return f"{timezone.localtime(moment):%H:%M}"


@register.filter
def day_short(moment):
    """Día y mes: «19 dic»; con el año si no es el actual («19 dic 2025»)."""
    local = timezone.localtime(moment)
    text = date_format(local, "j M" if local.year == timezone.localdate().year else "j M Y")
    return text.lower() if translation.get_language() == "es" else text
