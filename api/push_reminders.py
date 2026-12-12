"""
Aviso push «2 horas antes» del enfrentamiento a los jugadores que juegan (proceso ``send_match_reminders``).

Mismas reglas que el aviso local de la app: enfrentamiento abierto y con hora, convocatoria cerrada, jugador convocado con
su pareja o sin parejas todavía (los suplentes no reciben). El aviso sale cuando faltan entre 2 horas y 1 h 30 min
(``GRACE``: aguanta que falle alguna pasada del proceso). Cada cuenta lo recibe una vez por hora de inicio: si cambia la hora
se avisa de nuevo a la nueva. Se calcula al enviar, así que los cambios de hora o de convocatoria ya están reflejados.
"""
import datetime
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from call.models import Call
from match.models import Game, Match
from match.phase import player_status

from . import apns
from .models import MatchPushNotice, PushDevice

LEAD = datetime.timedelta(hours=2)
GRACE = datetime.timedelta(minutes=30)


@dataclass
class Report:
    """Resultado de una pasada."""
    matches: int = 0
    sent: int = 0
    invalid: int = 0
    retry: int = 0
    lines: list = field(default_factory=list)


def _start_at(match):
    """Inicio del enfrentamiento como momento con zona (la hora es la de España)."""
    return datetime.datetime.combine(match.start_date, match.start_time, tzinfo=ZoneInfo(settings.TIME_ZONE))


def due_matches(now):
    """Enfrentamientos abiertos con hora cuyo aviso toca ahora: ``[(match, start_at)]``."""
    local = now.astimezone(ZoneInfo(settings.TIME_ZONE))
    days = {local.date(), (local + LEAD).date()}
    due = []
    for match in (Match.objects.filter(draft_mode=True, start_date__in=days, start_time__isnull=False)
                  .select_related("club", "local", "visiting")):
        start = _start_at(match)
        if start - LEAD <= now < start - LEAD + GRACE:
            due.append((match, start))
    return due


def players_to_notify(match):
    """Pares ``(cuenta, número de pareja o partido o None)`` de los convocados con cuenta que juegan en ``match``."""
    call = Call.objects.filter(match=match, draft_mode=False).first()
    if call is None:
        return []
    games = list(Game.objects.filter(match=match).select_related(
        "player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting"))
    out = []
    for player in call.players.filter(user__isnull=False).select_related("user"):
        status = player_status(player, call, games)
        game = status["game"]
        if status["called"] and (game is not None or not games):  # sin parejas aún, o con la suya; el suplente no
            out.append((player.user, game.n_game if game else None))
    return out


def message(match, start, number, language):
    """Título y cuerpo del aviso en ``language``: «Partido SNP: juegas a las 18:00 en Pistas Norte VS Club Sur · Pareja 2»."""
    with translation.override(language):
        competition = match.club.rules.name
        place = (match.location or "").strip()
        time = start.strftime("%H:%M")
        if place:
            body = _("Partido %(competition)s: juegas a las %(time)s en %(place)s") % {
                "competition": competition, "time": time, "place": place}
        else:
            body = _("Partido %(competition)s: juegas a las %(time)s") % {"competition": competition, "time": time}
        rival = (match.rival_label or "").strip()
        if rival:
            body += f" VS {rival}"
        if number is not None:
            body += " · " + (_("Pareja %(n)s") % {"n": number} if match.club.competition == "snp"
                             else _("Partido %(n)s") % {"n": number})
        return _("¿Estás preparado?"), body


def send_due(client, now=None):
    """
    Envía los avisos que tocan. Devuelve un ``Report``. Un aviso queda registrado al enviarse a algún dispositivo de la
    cuenta; si todos fallan de forma pasajera se deja sin registrar para reintentarlo en la siguiente pasada.
    """
    now = now or timezone.now()
    report = Report()
    for match, start in due_matches(now):
        report.matches += 1
        for user, number in players_to_notify(match):
            if MatchPushNotice.objects.filter(match=match, user=user, start_at=start).exists():
                continue
            devices = list(PushDevice.objects.filter(device_token__user=user, device_token__revoked_at__isnull=True))
            delivered = False
            for device in devices:
                title, body = message(match, start, number, device.language)
                result = client.send(device, title, body, collapse_id=f"match-{match.public_id}", expires_at=start)
                if result == apns.SENT:
                    delivered = True
                    report.sent += 1
                elif result == apns.INVALID:
                    report.invalid += 1
                else:
                    report.retry += 1
            if delivered:
                MatchPushNotice.objects.get_or_create(match=match, user=user, start_at=start)
                report.lines.append(f"Avisado: {user.get_username()} · {match}")
    return report
