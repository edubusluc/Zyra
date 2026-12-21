"""
Carga de datos y análisis guardado de las convocatorias (``call.models.PairingAnalysis``).

El análisis se calcula al cerrar la convocatoria (web y app llaman a ``refresh``) y se vuelve a calcular si
cambian los convocados de una convocatoria ya cerrada; ``invalidate`` lo borra al reabrirla. El cálculo nunca
impide cerrar la convocatoria: si falla, queda anotado en el log y se intentará de nuevo al pedirlo.
"""
import logging

from django.db.models import Max
from django.utils import timezone

from call.models import PairingAnalysis
from core.competitions import competition_for
from data_analyse.pairs import COMPETITIVE, club_game_log
from players.models import SnpScoreHistory

from . import engine

logger = logging.getLogger(__name__)


def build_inputs(call):
    """Datos de entrada del motor para ``call``: historial anterior al enfrentamiento y convocados."""
    match = call.match
    log = [g for g in club_game_log(match.club, match_type=COMPETITIVE if match.report_competitive_only else None)
           if g["date"] < match.start_date]
    players = tuple(engine.Player(p.id, p.short_name, p.snp_score, p.position)
                    for p in call.players.order_by("id"))
    updated = SnpScoreHistory.objects.filter(player__in=[p.id for p in players]).aggregate(day=Max("date"))["day"]
    return engine.Inputs(
        comp=competition_for(match.club), match_type=match.match_type,
        own_local=None if match.neutral_venue else match.own_is_local, season=match.season,
        players=players, log=tuple(log), snp_updated=updated, today=timezone.localdate(), seed=call.pk)


def refresh(call):
    """
    Calcula y guarda el análisis de ``call`` (una convocatoria cerrada). Devuelve la fila o None si el cálculo
    falla (queda en el log: nunca debe impedir cerrar la convocatoria ni cambiar a los convocados).
    """
    try:
        inputs = build_inputs(call)
        payload = engine.analyse(inputs)
        row, _created = PairingAnalysis.objects.update_or_create(call=call, defaults={
            "engine_version": engine.ENGINE_VERSION, "rules_version": inputs.comp.rules_version,
            "inputs_hash": engine.inputs_hash(inputs), "payload": payload})
        return row
    except Exception:
        logger.exception("No se pudo calcular el análisis de parejas de la convocatoria %s", call.pk)
        return None


def refresh_if_closed(call):
    """Recalcula el análisis si la convocatoria está cerrada (tras cambiar a los convocados); si no, no hace nada."""
    if not call.draft_mode:
        return refresh(call)
    return None


def invalidate(call):
    """Borra el análisis de ``call`` (al reabrir la convocatoria)."""
    PairingAnalysis.objects.filter(call=call).delete()


def get(call):
    """
    Análisis guardado de una convocatoria cerrada (``payload``), calculándolo si aún no existe o si lo guardó
    otra versión del motor. None si la convocatoria está abierta o el cálculo falla.
    """
    if call.draft_mode:
        return None
    row = PairingAnalysis.objects.filter(call=call).first()
    if row is None or row.engine_version != engine.ENGINE_VERSION:
        row = refresh(call)
    return row.payload if row else None


def analysis_for(call):
    """
    Análisis para mostrar el informe o las sugerencias: el guardado si la convocatoria está cerrada y, si está
    abierta, uno calculado al momento (sin guardarlo). None si el cálculo falla (queda en el log).
    """
    if not call.draft_mode:
        return get(call)
    try:
        return engine.analyse(build_inputs(call))
    except Exception:
        logger.exception("No se pudo calcular el análisis de parejas de la convocatoria %s", call.pk)
        return None
