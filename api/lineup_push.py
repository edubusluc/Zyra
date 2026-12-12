"""
Aviso push de alineación a la app iOS: «Estás alineado» y «Cambio en tu alineación».

Sale en el momento de guardar las parejas (``match.lineup``), sin procesos programados. Se compara la alineación de antes
con la nueva y solo se avisa a quien le cambia algo: entra en una pareja, cambia de compañero o de número, pasa a
suplente o deja la convocatoria. Guardar sin cambios, los enfrentamientos ya pasados y los suplentes que ya lo eran no
envían nada. El envío a Apple va en un hilo aparte para no retrasar la respuesta.
"""
import datetime
import logging
import threading

from django.db import close_old_connections
from django.utils import formats, timezone, translation
from django.utils.translation import gettext as _

from call.models import Call
from match.models import Game, Match
from players.models import Player

from . import apns
from .models import PushDevice

logger = logging.getLogger(__name__)

ALIGNED, NEW_PARTNER, NEW_NUMBER, SUBSTITUTE, REMOVED = "aligned", "partner", "number", "substitute", "removed"


def snapshot(match):
    """``{jugador: (número de pareja o partido, compañero)}`` con las parejas guardadas en ``match``."""
    state = {}
    rows = Game.objects.filter(match=match).values_list(
        "n_game", "player_1_local_id", "player_2_local_id", "player_1_visiting_id", "player_2_visiting_id")
    for number, *slots in rows:
        pair = [p for p in slots if p]
        for player in pair:
            state[player] = (number, next((p for p in pair if p != player), None))
    return state


def changes(before, after, called):
    """``{jugador: (tipo de cambio, número, compañero)}`` de quienes hay que avisar; ``called`` son los convocados."""
    out = {}
    for player, (number, partner) in after.items():
        if player not in before:
            out[player] = (ALIGNED, number, partner)
        elif before[player][1] != partner:
            out[player] = (NEW_PARTNER, number, partner)
        elif before[player][0] != number:
            out[player] = (NEW_NUMBER, number, partner)
    for player in before.keys() - after.keys():
        out[player] = (SUBSTITUTE if player in called else REMOVED, None, None)
    return out


def _when(match):
    """«el sábado 12 de diciembre a las 18:00» (sin hora, solo el día)."""
    day = _("el %(weekday)s %(day)s de %(month)s") % {
        "weekday": formats.date_format(match.start_date, "l").lower() if translation.get_language().startswith("es")
        else formats.date_format(match.start_date, "l"),
        "day": match.start_date.day, "month": formats.date_format(match.start_date, "F")}
    if match.start_time:
        day = _("%(day)s a las %(time)s") % {"day": day, "time": match.start_time.strftime("%H:%M")}
    return day


def _stage(match):
    """«jornada 6» en la liga, o el tipo («amistoso», «play off»…); vacío en liga sin jornada o enfrentamiento corriente."""
    if match.is_league:
        return _("jornada %(n)s") % {"n": match.round_number} if match.round_number else ""
    if match.match_type == Match.ENFRENTAMIENTO:
        return ""
    return str(match.type_label).lower()


def message(match, kind, number, partner, language):
    """Título y cuerpo del aviso en ``language``. ``partner`` es el nombre del compañero (o vacío)."""
    with translation.override(language):
        head = _("Liga %(competition)s") % {"competition": match.club.rules.name}
        stage = _stage(match)
        head = f"{head}, {stage}:" if stage else f"{head}:"
        rival = (match.rival_label or "").strip()
        versus = f" VS {rival}" if rival else ""
        if kind in (SUBSTITUTE, REMOVED):
            text = _("pasas a suplente") if kind == SUBSTITUTE else _("ya no estás alineado")
            return _("Cambio en tu alineación"), f"{head} {text}{versus}, {_when(match)}."
        snp = match.club.competition == "snp"
        if snp:
            play = _("juegas en la pareja %(n)s") % {"n": number}
        else:
            play = _("juegas el partido %(n)s") % {"n": number}
        if partner:
            play = _("%(play)s con %(partner)s") % {"play": play, "partner": partner}
        place = (match.location or "").strip()
        detail = f"{play}{versus}, {_when(match)}" + (_(" en %(place)s") % {"place": place} if place else "") + "."
        if kind == ALIGNED:
            return _("Estás alineado"), f"{head} {detail}"
        if kind == NEW_PARTNER:
            what = _("tu pareja se ha modificado.") if snp else _("tu partido se ha modificado.")
        else:
            what = _("tu pareja ha cambiado de número.") if snp else _("tu partido ha cambiado de número.")
        return _("Cambio en tu alineación"), f"{head} {what} {_('Ahora')} {detail}"


def _is_past(match):
    """Verdadero si el enfrentamiento ya empezó (o es de un día anterior): corregir sus parejas no avisa."""
    now = timezone.localtime()
    if match.start_date != now.date():
        return match.start_date < now.date()
    return bool(match.start_time) and match.start_time <= now.time()


def pending_messages(match_id, before):
    """Avisos por enviar tras guardar las parejas: ``[(dispositivo, título, cuerpo, enfrentamiento)]``."""
    match = Match.objects.filter(pk=match_id).select_related("club", "local", "visiting").first()
    if match is None or not match.draft_mode or _is_past(match):
        return []
    call = Call.objects.filter(match=match).first()
    called = set(call.players.values_list("pk", flat=True)) if call else set()
    changed = changes(before, snapshot(match), called)
    ids = set(changed) | {partner for _kind, _number, partner in changed.values() if partner}
    players = {p.pk: p for p in Player.objects.filter(pk__in=ids)}
    out = []
    for player_id, (kind, number, partner) in changed.items():
        player = players.get(player_id)
        if player is None or player.user_id is None:
            continue
        partner_name = players[partner].short_name if partner in players else ""
        for device in PushDevice.objects.filter(device_token__user_id=player.user_id,
                                                device_token__revoked_at__isnull=True):
            title, body = message(match, kind, number, partner_name, device.language)
            out.append((device, title, body, match))
    return out


def deliver(messages):
    """Envía los avisos a Apple. Un fallo se anota y no se reintenta."""
    try:
        with apns.ApnsClient() as client:
            for device, title, body, match in messages:
                start = None
                if match.start_time:
                    start = timezone.make_aware(datetime.datetime.combine(match.start_date, match.start_time))
                client.send(device, title, body, collapse_id=f"lineup-{match.public_id}", expires_at=start)
    except apns.ApnsError:
        logger.exception("No se pudo enviar el aviso de alineación")
    finally:
        close_old_connections()


def _in_background(messages):
    """Lanza el envío en un hilo aparte."""
    threading.Thread(target=deliver, args=(messages,), daemon=True).start()


def lineup_saved(match_id, before):
    """Tras guardar las parejas: prepara los avisos de lo que ha cambiado respecto a ``before`` y los envía."""
    if not apns.configured():
        return
    messages = pending_messages(match_id, before)
    if messages:
        _in_background(messages)
