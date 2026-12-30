"""
Asistencia a las convocatorias: qué % de la plantilla se apunta (gráfico de la página de equipo) y qué había respondido
quien no está en la lista. «Apuntado» es quien está en la convocatoria cerrada (``Call.players``), lo pusiera su respuesta o
el capitán a mano; «juega», quien además sale en alguna pareja.
"""
from django.utils.translation import gettext_lazy as _

from call.models import Availability, Call
from data_analyse.pairs import match_type_lookup
from match.models import Game
from players.models import Player, joined_by


def _pct(signed, eligible):
    """Porcentaje entero de apuntados sobre los que podían apuntarse; None si no había nadie."""
    return round(signed / eligible * 100) if eligible else None


# Clave que lleva en cada fila quien no está en la convocatoria, según lo que respondió al enlace de disponibilidad.
NO_ANSWER = 'none'
ANSWER_KEYS = (Availability.YES, Availability.MAYBE, Availability.NO, NO_ANSWER)

# Tramos de cada columna de «Asistencia a las convocatorias», de abajo arriba: clave de la fila, clase, nombre y si es de
# los que no están en la convocatoria.
SEGMENTS = (
    ('played', 'is-w', _("Juega"), False),
    ('benched', 'is-w2', _("Se apunta y no juega"), False),
    (Availability.YES, 'is-d', _("Dijo «Sí»"), True),
    (Availability.MAYBE, 'is-p', _("Pendiente"), True),
    (Availability.NO, 'is-no', _("Dijo «No»"), True),
    (NO_ANSWER, 'is-off', _("Sin respuesta"), True),
)

# Parte de la columna por debajo de la cual el tramo no lleva su cifra dentro (la dice el detalle).
MIN_LABEL_SHARE = 0.075

PLAYER_SLOTS = ('player_1_local_id', 'player_2_local_id', 'player_1_visiting_id', 'player_2_visiting_id')


def closed_calls(club, season=None, match_type=None):
    """Convocatorias cerradas de enfrentamientos con el acta cerrada del club, sin los no presentados."""
    calls = Call.objects.filter(match__club=club, match__draft_mode=False, draft_mode=False, match__no_show="",
                                **match_type_lookup(match_type, "match__"))
    return calls.filter(match__season=season) if season else calls


def answers_of(player, season=None, match_type=None):
    """
    Qué había respondido ``player`` en las convocatorias cerradas en las que no está: ``{'yes', 'maybe', 'no', 'none'}``.
    Cuenta las mismas que ``views.calls_by_season``: desde su temporada de incorporación y hasta el día en que dejó el equipo.
    """
    calls = closed_calls(player.club, season, match_type).exclude(players=player)
    if player.left_on:
        calls = calls.filter(match__start_date__lte=player.left_on)
    answers = dict(Availability.objects.filter(player=player, match__club=player.club).values_list('match_id', 'answer'))
    out = dict.fromkeys(ANSWER_KEYS, 0)
    for match_id, match_season in calls.values_list('match_id', 'match__season'):
        if joined_by(player.joined_season, match_season):
            out[answers.get(match_id, NO_ANSWER)] += 1
    return out


def _with_segments(attendance):
    """Añade a cada fila de ``attendance`` sus tramos con casos (``segments``) y a la tarjeta su leyenda (``legend``)."""
    for row in attendance['rows']:
        row['segments'] = [{'css': css, 'n': row[key], 'label': label, 'show': row[key] >= MIN_LABEL_SHARE * row['eligible']}
                           for key, css, label, _out in SEGMENTS if row[key]]
    attendance['legend'] = [{'css': css, 'label': label, 'out': out} for key, css, label, out in SEGMENTS
                            if any(row[key] for row in attendance['rows'])]
    return attendance


def attendance_card(club, season=None, match_type=None, names=False):
    """
    ``signup_attendance`` con el reparto de cada columna: quién juega, quién se apunta y no juega, y los que no están en la
    convocatoria según su respuesta (``ANSWER_KEYS``). Cada fila suma ``played``, ``benched`` y esas claves, que juntas dan
    ``eligible``. Con ``names`` (solo capitán y gestores) cada convocatoria lleva ``left_out``: los nombres de quienes
    dijeron «Sí» y no están en la lista.
    """
    attendance = signup_attendance(club, season, match_type, answers=True)
    keys = ('played', 'benched', *ANSWER_KEYS)
    if attendance['mode'] == 'seasons':
        for row in attendance['rows']:
            row.update({key: sum(c[key] for c in row['by_call']) for key in keys})
            del row['by_call']
    elif names:
        ids = {pid for row in attendance['rows'] for pid in row['left_out_ids']}
        known = {p.id: p.short_name for p in Player.objects.filter(id__in=ids)}
        for row in attendance['rows']:
            row['left_out'] = sorted(known[pid] for pid in row['left_out_ids'])
    return _with_segments(attendance)


def _split_calls(rows):
    """Reparte a los que podían apuntarse a cada convocatoria de ``rows`` (``signed_ids``, ``eligible_ids`` y ``match_pk``)."""
    ids = [row['match_pk'] for row in rows]
    played, answers = {}, {}
    for match_id, *slots in Game.objects.filter(match_id__in=ids).values_list('match_id', *PLAYER_SLOTS):
        played.setdefault(match_id, set()).update(pid for pid in slots if pid)
    for match_id, pid, answer in Availability.objects.filter(match_id__in=ids).values_list('match_id', 'player_id', 'answer'):
        answers.setdefault(match_id, {})[pid] = answer
    for row in rows:
        match_id, signed, given = row.pop('match_pk'), row.pop('signed_ids'), {}
        for pid in row.pop('eligible_ids') - signed:
            given.setdefault(answers.get(match_id, {}).get(pid, NO_ANSWER), []).append(pid)
        in_games = len(signed & played.get(match_id, set()))
        row.update({'played': in_games, 'benched': len(signed) - in_games, 'left_out_ids': given.get(Availability.YES, []),
                    **{key: len(given.get(key, [])) for key in ANSWER_KEYS}})


def signup_attendance(club, season=None, match_type=None, answers=False):
    """
    % de jugadores que se apuntan a las convocatorias cerradas del club.

    En cada convocatoria, apuntados / jugadores que podían apuntarse: los de la plantilla actual
    (``in_team``) que ya estaban en el equipo esa temporada (``joined_by``) y todavía no se habían ido (``left_on``) más los que se apuntaron
    aunque hoy ya no estén. No se guarda quién estaba en la plantilla en cada fecha, así que las bajas
    que no se apuntaron no cuentan.

    Sin ``season`` devuelve ``{'mode': 'seasons', 'rows': [...], 'average': pct}`` con una fila por
    temporada (media de sus convocatorias). Con ``season`` devuelve ``{'mode': 'calls', ...}`` con una
    fila por convocatoria, por fecha (``day``: AAAA-MM-DD, ``date``, ``rival`` y ``match``, su id público). Cada fila: ``label``, ``signed``, ``eligible``, ``pct`` (y
    ``calls`` en el modo por temporadas). ``average`` es None si no hay convocatorias.
    Con ``answers`` cada fila lleva además lo que necesita ``attendance_card``.
    """
    calls = closed_calls(club, season, match_type).select_related('match', 'match__local', 'match__visiting').prefetch_related('players') \
        .order_by('match__start_date', 'match_id')
    squad = list(Player.objects.filter(club=club, in_team=True).values_list('id', 'joined_season', 'left_on'))

    per_call = []
    for call in calls:
        signed = {p.id for p in call.players.all()}
        eligible = {pid for pid, joined, left in squad
                    if joined_by(joined, call.match.season) and (left is None or call.match.start_date <= left)} | signed
        per_call.append({
            'season': call.match.season,
            'label': f"{call.match.start_date:%d/%m} · {call.match.rival_label}",
            'day': f"{call.match.start_date:%Y-%m-%d}",
            'date': call.match.start_date,
            'rival': call.match.rival_label,
            'match': str(call.match.public_id),
            'signed': len(signed),
            'eligible': len(eligible),
            'pct': _pct(len(signed), len(eligible)),
            'ratio': len(signed) / len(eligible) * 100 if eligible else None,
            **({'match_pk': call.match_id, 'signed_ids': signed, 'eligible_ids': eligible} if answers else {}),
        })
    if answers:
        _split_calls(per_call)
    average = round(sum(c['ratio'] or 0 for c in per_call) / len(per_call)) if per_call else None
    totals = {'calls': len(per_call), 'signed': sum(c['signed'] for c in per_call),
              'eligible': sum(c['eligible'] for c in per_call)}
    if season:
        return {'mode': 'calls', 'rows': per_call, 'average': average, **totals}

    by_season = {}
    for c in per_call:
        by_season.setdefault(c['season'], []).append(c)
    rows = [{
        'label': s,
        'calls': len(cs),
        'signed': sum(c['signed'] for c in cs),
        'eligible': sum(c['eligible'] for c in cs),
        'pct': round(sum(c['ratio'] for c in cs) / len(cs)),
        **({'by_call': cs} if answers else {}),
    } for s, cs in sorted(by_season.items()) if all(c['ratio'] is not None for c in cs)]
    return {'mode': 'seasons', 'rows': rows, 'average': average, **totals}
