"""Cómo se escriben en la web de Amigos los días, los marcadores y la relación con cada persona."""
import datetime

from django import template
from django.utils import timezone, translation
from django.utils.dateparse import parse_datetime
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

register = template.Library()

WON, LOST = "won", "lost"


@register.filter
def day_inline(day):
    """«jueves 17 de diciembre», dentro de una frase, con el año si no es el actual. Admite una fecha o su texto (``2026-12-17``)."""
    if not day:
        return ""
    if isinstance(day, str):
        day = datetime.date.fromisoformat(day)
    return date_format(day, _("l j \\d\\e F") if day.year == timezone.localdate().year else _("l j \\d\\e F \\d\\e Y"))


@register.filter
def day_name(day):
    """El mismo día solo o al principio de una línea: «Jueves 17 de diciembre»."""
    text = day_inline(day)
    return f"{text[:1].upper()}{text[1:]}"


@register.filter
def when(moment):
    """Cuándo ha pasado algo: «Hoy, 12:40», «Ayer, 9:05» o «Jueves 17 de diciembre»."""
    local = timezone.localtime(parse_datetime(moment))
    days = (timezone.localdate() - local.date()).days
    if days > 1:
        return day_name(local.date())
    return f"{_('Ayer') if days else _('Hoy')}, {local:%H:%M}"


@register.filter
def sets_score(sets):
    """Sets de cada pareja: «2-1»; vacío sin resultado."""
    return f"{sum(a > b for a, b in sets)}-{sum(b > a for a, b in sets)}" if sets else ""


@register.filter
def outcome(won):
    """``won``, ``lost`` o ``even``, para el color."""
    return {True: WON, False: LOST}.get(won, "even")


@register.filter
def first_name(name):
    """La primera palabra de un nombre."""
    return name.split(" ")[0]


@register.filter
def joined(names):
    """Nombres seguidos: «Pablo Vidal e Iván Soto»."""
    names = list(names)
    if len(names) < 2:
        return "".join(names)
    link = _("y")
    if translation.get_language() == "es" and names[-1].lower().startswith(("i", "í", "hi", "hí")) and not names[-1].lower().startswith("hie"):
        link = "e"
    return f"{', '.join(names[:-1])} {link} {names[-1]}"


@register.filter
def relation(person):
    """Qué relación hay con una persona: «Amigos · 7 partidos», «Los Gladiadores · te sigue»…"""
    if person["me"]:
        return _("Tú")
    if person["friend"]:
        parts = [_("Amigos")]
    elif person["following"] == "yes":
        parts = [_("Le sigues")]
    elif person["following"] == "requested":
        parts = [_("Solicitud enviada")]
    else:
        parts = [person["team"]] if person["team"] else []
        if person["follows_you"]:
            parts.append(_("te sigue") if parts else _("Te sigue"))
        elif not person["has_profile"]:
            parts.append(_("aún no está en Amigos"))
    if person["matches"]:
        parts.append(ngettext("%(n)s partido", "%(n)s partidos", person["matches"]) % {"n": person["matches"]})
    return " · ".join(parts)


@register.filter
def match_state(card):
    """
    Qué falta en un partido de la lista: ``{"text", "tone"}`` (``done``, lima, o ``waiting``, ámbar). None si solo es un apunte propio,
    sin más cuentas.
    """
    seats = [seat for pair in card["pairs"] for seat in pair if not seat["me"]]
    if card["proposals"]:
        return {"text": _("%(name)s propone otro resultado") % {"name": first_name(card["proposals"][0]["name"])}, "tone": "waiting"}
    if card["state"] == "disputed":
        return {"text": _("Has propuesto otro resultado"), "tone": "waiting"}
    if card["state"] == "pending":
        return {"text": _("Por aceptar"), "tone": "waiting"}
    waiting = [first_name(seat["name"]) for seat in seats if seat["state"] == "pending"]
    if len(waiting) == 1:
        return {"text": _("Falta %(name)s") % {"name": waiting[0]}, "tone": "waiting"}
    if waiting:
        return {"text": _("Faltan %(n)s por aceptar") % {"n": len(waiting)}, "tone": "waiting"}
    return {"text": _("Aceptado"), "tone": "done"} if any(seat["state"] in ("accepted", "author") for seat in seats) else None


@register.filter
def partner_name(card):
    """Nombre de la pareja en un partido propio."""
    return next(seat["name"] for seat in card["pairs"][0] if not seat["me"])


@register.filter
def rival_names(card):
    """Los dos rivales de un partido propio."""
    return joined(seat["name"] for seat in card["pairs"][1])


@register.filter
def side_sets(card, side):
    """
    Los juegos de una pareja (0, la propia; 1, la otra) en cada set: ``[{"games", "won"}]``, para pintar el marcador por filas.
    """
    return [{"games": pair[side], "won": pair[side] > pair[1 - side]} for pair in card["result"]]
