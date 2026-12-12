"""
Aviso push de la alineación: «Ya estás alineado» al crear las parejas y «Tu alineación ha cambiado» a quien se vea afectado
al modificarlas (otro compañero, otro número de pareja o partido, o pasa a suplente).

Se envía en el momento de guardar las parejas (``match.lineup``), una vez confirmada la transacción, sin proceso programado.
Solo recibe aviso la cuenta cuyo jugador cambia; guardar sin cambios no envía nada. Un fallo de Apple nunca estropea el guardado.
"""
import logging

from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from match.models import Game, Match

from . import apns
from .models import PushDevice

logger = logging.getLogger(__name__)


def lineup_snapshot(match):
    """Quién juega y con quién: ``{id del jugador: (número de partido, id del compañero)}`` de las parejas del club."""
    side = "local" if match.own_is_local else "visiting"
    snapshot = {}
    for game in Game.objects.filter(match=match, n_game__isnull=False):
        first, second = getattr(game, f"player_1_{side}_id"), getattr(game, f"player_2_{side}_id")
        if first and second:
            snapshot[first] = (game.n_game, second)
            snapshot[second] = (game.n_game, first)
    return snapshot


def changes(before, after):
    """
    Avisos que toca enviar: ``[(id del jugador, tipo, número, id del compañero)]``. Tipo ``new`` (no había alineación),
    ``changed`` (otro compañero o número, o entra en la alineación) o ``bench`` (sale de ella: pasa a suplente).
    """
    out = []
    for player_id, (number, partner_id) in after.items():
        if not before:
            out.append((player_id, "new", number, partner_id))
        elif before.get(player_id) != (number, partner_id):
            out.append((player_id, "changed", number, partner_id))
    out.extend((player_id, "bench", None, None) for player_id in before if player_id not in after)
    return out


def _when(match, language):
    """«Sábado 20 de diciembre a las 18:00 en Pistas Norte VS Club Sur»; sin hora, sede o rival, esa parte no se escribe."""
    with translation.override(language):
        day = _("%(weekday)s %(day)s de %(month)s") % {
            "weekday": date_format(match.start_date, "l").capitalize(), "day": match.start_date.day,
            "month": date_format(match.start_date, "F")}
        if match.start_time:
            day += " " + _("a las %(time)s") % {"time": match.start_time.strftime("%H:%M")}
        place = (match.location or "").strip()
        if place:
            day += " " + _("en %(place)s") % {"place": place}
        rival = (match.rival_label or "").strip()
        if rival:
            day += f" VS {rival}"
        return day


def message(match, kind, number, partner, language):
    """
    Título y cuerpo en ``language``. SNP habla de pareja y LAPI de partido:
    «Partido SNP: juegas la Pareja 2 con Marta López. Sábado 20 de diciembre a las 18:00 en Pistas Norte VS Club Sur».
    """
    snp = match.club.competition == "snp"
    with translation.override(language):
        competition = match.club.rules.name
        name = partner.short_name if partner else ""
        if kind == "bench":
            who = _("ya no juegas, pasas a suplente")
        elif kind == "new":
            who = (_("juegas la Pareja %(n)s con %(partner)s") if snp else _("juegas el Partido %(n)s con %(partner)s")) % {
                "n": number, "partner": name}
        else:
            who = (_("ahora juegas la Pareja %(n)s con %(partner)s") if snp
                   else _("ahora juegas el Partido %(n)s con %(partner)s")) % {"n": number, "partner": name}
        title = _("Ya estás alineado") if kind == "new" else _("Tu alineación ha cambiado")
        body = _("Partido %(competition)s: %(who)s. %(when)s") % {
            "competition": competition, "who": who, "when": _when(match, language)}
        return title, body


def notify(match_id, before):
    """Compara la alineación guardada con ``before`` y avisa por push a quien corresponda. No lanza errores."""
    try:
        if not apns.configured():
            return
        match = Match.objects.select_related("club", "local", "visiting").filter(pk=match_id, draft_mode=True).first()
        if match is None or match.start_date is None:
            return
        todo = changes(before, lineup_snapshot(match))
        if not todo:
            return
        from players.models import Player
        players = {p.id: p for p in Player.objects.filter(id__in={pid for pid, *_rest in todo} | {t[3] for t in todo if t[3]})
                   .select_related("user")}
        with apns.ApnsClient() as client:
            for player_id, kind, number, partner_id in todo:
                user = getattr(players.get(player_id), "user", None)
                if user is None:
                    continue
                for device in PushDevice.objects.filter(device_token__user=user, device_token__revoked_at__isnull=True):
                    title, body = message(match, kind, number, players.get(partner_id), device.language)
                    client.send(device, title, body, collapse_id=f"lineup-{match.public_id}")
    except Exception:  # un fallo de Apple o de datos no debe romper el guardado de las parejas
        logger.exception("No se pudo avisar de la alineación del enfrentamiento %s", match_id)
