"""``GET /api/v1/matches/<id>``: la ficha nativa de un enfrentamiento (solo lectura)."""
import datetime
import logging

from django.db import transaction
from django.http import HttpResponse
from django.urls import reverse
from django.utils.translation import gettext as _, ngettext

from backoffice.audit import audit
from call import availability as availability_logic
from core import ratelimit
from call.models import Availability, Call, ReportDelivery
from core.competitions import competition_for
from core.templatetags.zyra_format import date_short
from data_analyse import rivals
from django.utils import timezone

from match import league, lineup, no_show_backup, outcomes, pair_no_show
from match.forms import MatchDateForm
from match.models import Game, Match
from match.pairing import store as pairing_store
from match.report import build_report
from match.report_pdf import render_report
from match.notifications import admin_emails, is_past_match, report_filename, send_call_report
from match.phase import (CLOSE_CALL, CLOSE_MATCH, CREATE_CALL, CREATE_GAMES, ENTER_RESULTS, NOTHING, STEPS, phase_for,
                         player_status)
from match.views import no_show_score, OUTCOME_LABELS, validate_call, call_roster, club_score, lineup_rows, match_outcome, stage_countdown, valid_close_match
from players.models import Player

from .errors import ApiError
from .fields import invalid
from .responses import json_ok
from .views_base import ApiView
from .views_home import _kind_label, _me, _memberships, _side

logger = logging.getLogger(__name__)


def _steps(phase):
    """Las cuatro fases con su estado (``done``, ``cur`` o ``todo``), como el indicador de la web."""
    return [{"label": str(label), "state": {"done": "done", "cur": "cur"}.get(step["state"], "todo")}
            for label, step in zip(STEPS, phase.track)]


def _close_confirm(match, phase, call):
    """
    Aviso previo a cerrar la convocatoria, con los mismos textos que el de la web (``ficha_close_call.html``): ``title``,
    ``message``, ``action``, ``allow_short`` (cerrar por debajo del mínimo, ya admitido por la competición) y, si procede,
    ``check`` (``name``, ``label``, ``hint``: la casilla que la app envía como booleano con ese nombre).
    """
    count = call.players.count() if call else phase.called
    parts = []
    short = phase.missing_players and not phase.blocked_by_min
    if short:
        parts.append(ngettext(
            "Se va a cerrar la convocatoria con %(n)s jugador menos del mínimo (%(called)s de %(total)s). Hazlo solo si hay bajas, por ejemplo por lesión.",
            "Se va a cerrar la convocatoria con %(n)s jugadores menos del mínimo (%(called)s de %(total)s). Hazlo solo si hay bajas, por ejemplo por lesión.",
            phase.missing_players) % {"n": phase.missing_players, "called": phase.called, "total": phase.min_call})
    if short:  # el aviso de arriba ya dice cuántos hay: no se repite el recuento
        parts.append(_("Al cerrarla ya no se podrá apuntar ni quitar a nadie."))
    else:
        parts.append(ngettext("Se cierra la convocatoria con %(n)s convocado: ya no se podrá apuntar ni quitar a nadie.",
                              "Se cierra la convocatoria con %(n)s convocados: ya no se podrá apuntar ni quitar a nadie.", count) % {"n": count})
    finals = bool(call) and bool(league.finals_shortfall(match, call.players.all()))
    already = bool(call and call.report_deliveries.filter(status=ReportDelivery.SENT).exists())
    past = is_past_match(match)
    emails = ", ".join(admin_emails(match.club))
    check = None
    if finals:
        check = {"name": "force_finals", "label": _("Convocarlos igualmente (la organización lo ha autorizado)"), "hint": None}
    elif already:
        check = {"name": "resend_report", "label": _("Volver a enviar el informe"),
                 "hint": _("El informe de esta convocatoria ya se envió a los capitanes. Márcalo solo si ha cambiado algo que deban saber.")}
    elif past:
        check = {"name": "resend_report", "label": _("Enviar el informe por email"),
                 "hint": _("La fecha del enfrentamiento ya pasó: por defecto no se envía el informe. Márcalo solo si lo necesitas.")}
    if already and not finals:
        parts.append(_("El informe ya se envió a los capitanes: marca la casilla si quieres enviarlo otra vez."))
    elif past:
        parts.append(_("La fecha del enfrentamiento ya pasó: no se enviará el informe salvo que marques la casilla."))
    elif emails:
        parts.append(_("Se enviará el informe PDF a: %(emails)s") % {"emails": emails})
    else:
        parts.append(_("Ningún capitán tiene email: no se enviará el informe."))
    return {"title": _("Cerrar la convocatoria"), "message": " ".join(parts), "action": _("Cerrar y enviar"),
            "allow_short": bool(short), "check": check}


def _primary(match, phase, can_manage, call=None):
    """
    Acción principal de quien gestiona: ``{"key", "label", "web_path", "enabled", "reason"}``. En esta fase la app
    abre el paso en la web; ``enabled`` es falso (con ``reason``) si todavía no se puede dar el paso.
    """
    ficha = reverse("call_for_match", args=[match.public_id])
    if not can_manage:
        return None
    if phase.action == CREATE_CALL:
        return {"key": "create_call", "label": _("Crear convocatoria"), "web_path": reverse("create_call", args=[match.public_id]),
                "enabled": True, "reason": None}
    if phase.action == CLOSE_CALL:
        blocked = phase.blocked_by_min
        reason = (ngettext("Falta %(n)s apuntado", "Faltan %(n)s apuntados", phase.missing_players)
                  % {"n": phase.missing_players}) if blocked else None
        return {"key": "close_call", "label": _("Cerrar convocatoria"), "web_path": ficha, "enabled": not blocked,
                "reason": reason, "confirm": None if blocked else _close_confirm(match, phase, call)}
    if phase.action == CREATE_GAMES:
        return {"key": "create_games", "label": _("Alinear parejas"), "web_path": reverse("create_game", args=[match.public_id]),
                "enabled": True, "reason": None}
    if phase.waiting:  # parejas listas y por jugar: nada que hacer; «Poner resultados» sigue en «Acciones»
        return None
    if phase.action == ENTER_RESULTS:
        return {"key": "enter_results", "label": _("Poner resultados"),
                "web_path": reverse("enter_results", args=[match.public_id]), "enabled": True, "reason": None}
    if phase.action == CLOSE_MATCH:
        return {"key": "close_match", "label": _("Cerrar acta"), "web_path": ficha, "enabled": True, "reason": None}
    if phase.action == NOTHING:
        return {"key": "share_result", "label": _("Compartir resultado"), "web_path": ficha, "enabled": True,
                "reason": None}
    return None


def _sets(result, own_is_local):
    """Sets del partido desde el punto de vista del equipo propio: «6-3 4-6 7-5»."""
    pairs = [(result.set1_local, result.set1_visiting), (result.set2_local, result.set2_visiting),
             (result.set3_local, result.set3_visiting)]
    return " ".join(f"{a}-{b}" if own_is_local else f"{b}-{a}" for a, b in pairs if a is not None and b is not None)


def _games(match, games, me_id):
    """Parejas propias de cada partido. Con el acta cerrada también con el resultado de cada uno."""
    own_is_local = match.own_is_local
    own_win = outcomes.WINNER_LOCAL if own_is_local else outcomes.WINNER_VISITING
    rows = []
    for game in games:
        label = game.local_pair_label if own_is_local else game.visiting_pair_label
        if not label or game.no_show:
            continue
        own_ids = ((game.player_1_local_id, game.player_2_local_id) if own_is_local
                   else (game.player_1_visiting_id, game.player_2_visiting_id))
        state = "" if not game.winner else ("win" if game.winner == own_win else "loss")
        result = getattr(game, "result", None)
        own_players = ((game.player_1_local, game.player_2_local) if own_is_local
                       else (game.player_1_visiting, game.player_2_visiting))
        people = [{"name": p.short_name, "me": bool(me_id) and p.id == me_id} for p in own_players if p is not None]
        sets = []
        if result is not None:
            own_key, rival_key = ("local", "visiting") if own_is_local else ("visiting", "local")
            for k in (1, 2, 3):
                a, b = getattr(result, f"set{k}_{own_key}"), getattr(result, f"set{k}_{rival_key}")
                if a is not None and b is not None:
                    sets.append([a, b])
        rows.append({"id": str(game.public_id), "n": game.n_game, "pair": label, "state": state,
                     "me": bool(me_id) and me_id in own_ids, "points": game.score, "sets": sets,
                     "has_result": result is not None, "players": people,
                     "score": _sets(result, own_is_local) if result is not None and state else None})
    return rows


def _action(key, label, group, web_path, *, locked=False, reason=None, danger=False):
    """Una acción de la hoja «Acciones»: abre ``web_path`` (o muestra ``reason`` si está bloqueada)."""
    return {"key": key, "label": str(label), "group": group, "web_path": web_path, "locked": locked,
            "reason": str(reason) if reason else None, "danger": danger}


def _actions(match, call, games, membership):
    """
    Acciones de la hoja de quien gestiona, agrupadas (``call``, ``pairs``, ``report``, ``match``). Las que no se pueden
    hacer salen con ``locked`` y el motivo en ``reason``. Por ahora todas abren una página de la web: las que en la web
    son un envío (reabrir, reenviar, no presentado) abren la ficha, donde está el botón.
    """
    ficha = reverse("call_for_match", args=[match.public_id])
    has_results = any(g.result is not None for g in games)
    all_results = bool(games) and all(g.result is not None for g in games)
    # Con el acta cerrada no se cambia nada de la convocatoria, las parejas ni los resultados: el guardado daría 409.
    closed = not match.draft_mode
    out = []
    if call is not None:
        reason = None
        if closed:
            reason = _("El acta está cerrada: reábrela para cambiar la convocatoria.")
        elif has_results:
            reason = _("Hay resultados guardados: no se puede cambiar la convocatoria. "
                       "Borra el resultado del partido para poder hacerlo.")
        out.append(_action("edit_call", _("Editar convocatoria"), "call", reverse("edit_call", args=[call.public_id]),
                           locked=reason is not None, reason=reason))
        if not call.draft_mode:
            blocked = bool(games)
            out.append(_action("reopen_call", _("Reabrir convocatoria"), "call", ficha, locked=blocked,
                               reason=_("Hay parejas alineadas: no se puede reabrir la convocatoria.") if blocked else None))
        out.append(_action("call_log", _("Advertencias"), "call", reverse("view_call_log", args=[call.public_id])))
    if games:
        reason = None
        if closed:
            reason = _("El acta está cerrada: reábrela para cambiar las parejas.")
        elif all_results:
            reason = _("Todos los partidos tienen resultado: no se pueden cambiar las parejas. "
                       "Borra el resultado del partido para poder hacerlo.")
        out.append(_action("edit_games", _("Editar parejas"), "pairs", reverse("edit_games_match", args=[match.public_id]),
                           locked=reason is not None, reason=reason))
        out.append(_action("enter_results", _("Poner resultados"), "pairs", reverse("enter_results", args=[match.public_id]),
                           locked=closed, reason=_("El acta está cerrada: reábrela para cambiar los resultados.") if closed else None))
        if match.draft_mode:
            can_close, close_reason = valid_close_match(games, match)
            out.append(_action("close_match", _("Cerrar acta"), "pairs", ficha, locked=not can_close,
                               reason=close_reason if not can_close else None))
    if call is not None:
        out.append(_action("report_pdf", _("Informe PDF"), "report", reverse("call_report", args=[match.public_id])))
        if not call.draft_mode:
            out.append(_action("resend_report", _("Reenviar informe"), "report", ficha))
    if not match.draft_mode and not match.no_show:
        out.append(_action("reopen_match", _("Reabrir acta"), "match", ficha))
    if match.no_show:
        out.append(_action("undo_no_show", _("Quitar «No presentado»"), "match", ficha))
    if match.draft_mode:
        out.append(_action("edit_date", _("Cambiar fecha y hora"), "match", reverse("edit_match_date", args=[match.public_id])))
        if match.club.rules.no_show and not match.is_friendly:
            out.append(_action("no_show_rival", _("No se presentó el rival"), "match", ficha))
            out.append(_action("no_show_own", _("No nos presentamos"), "match", ficha, danger=True))
        if not match.was_closed or membership.is_admin:
            out.append(_action("delete", _("Eliminar enfrentamiento"), "match",
                               reverse("delete_match", args=[match.public_id]) + "?desde=ficha", danger=True))
    return out


def _availability(match, membership, open_for_answers):
    """
    Respuestas del enlace de disponibilidad para quien gestiona, con o sin convocatoria creada: ``open``, ``counts``
    (``yes``, ``no``, ``maybe`` y ``none``: sin respuesta o apuntados por el capitán), ``groups[]`` (``key``,
    ``label`` y ``players[]`` con ``name``, ``comment`` y ``called``), ``pending`` (jugadores con correo a quienes
    se puede recordar) y ``can_remind`` (solo el capitán, como la web).
    """
    board = availability_logic.board(match)
    counts = {key: board["counts"].get(key, 0) for key in ("yes", "no", "maybe")}
    counts["none"] = board["counts"].get(availability_logic.NO_ANSWER, 0) + board["counts"].get(availability_logic.BY_CAPTAIN, 0)
    groups = [{"key": g["key"], "label": str(g["label"]),
               "players": [{"name": r["player"].short_name, "comment": r["comment"], "called": r["called"]}
                           for r in g["rows"]]} for g in board["groups"]]
    return {"open": open_for_answers, "counts": counts, "groups": groups,
            "pending": len(availability_logic.pending_players(match)), "can_remind": membership.is_admin}


def _preview(match):
    """
    «Previa» del enfrentamiento (como la de la web, ``data_analyse.rivals.rival_preview``): balance contra ese rival en
    los enfrentamientos cerrados anteriores, forma, puntos, mejor pareja y los tres últimos. None si el acta está
    cerrada (la web solo la enseña con el acta abierta) o si nunca se jugó contra él.
    """
    if not match.draft_mode:
        return None
    preview = rivals.rival_preview(match)
    if preview is None:
        return None
    best = preview["best_pair"]
    return {
        "won": preview["won"], "drawn": preview["drawn"], "lost": preview["lost"], "played": preview["played"],
        "points_for": preview["points_for"], "points_against": preview["points_against"],
        "league_points": preview["league_points"] if match.club.rules.league_type else None,
        "form": list(preview["form"]),
        "best_pair": None if best is None else {
            "name": f"{best['p1'].short_name} + {best['p2'].short_name}", "wins": best["wins"], "played": best["played"]},
        "recent": [{"match_id": str(e["match"].public_id), "date": e["date"].isoformat(), "date_label": date_short(e["date"]),
                    "own": e["own"], "other": e["other"], "outcome": e["outcome"]} for e in preview["recent"]],
    }


class MatchView(ApiView):
    """``GET /api/v1/matches/<id>``: ficha de un enfrentamiento de un equipo activo de la cuenta."""

    def get(self, request, match_id):
        """
        Devuelve ``{"match", "outcome", "steps", "me", "can_manage", "primary", "call", "games", "no_show_games",
        "no_show_note", "no_show_rule", "availability", "preview"}``. Los partidos con una pareja no presentada no van en ``games``
        sino en ``no_show_games`` (``n`` y ``side``), ``no_show_note`` explica la regla que cambia el marcador y ``no_show_rule`` dice cuál es (``pair_no_show.rule_kind``). ``preview`` es la «Previa» contra ese rival (solo con el acta abierta y si ya se jugó contra él).
        ``outcome`` solo con el acta cerrada; ``call`` solo si hay convocatoria; ``availability`` es el resumen para
        quien gestiona. 404 si el enfrentamiento no es de un equipo activo de la cuenta.
        """
        active, _suspended = _memberships(request.user)
        members = {m.club_id: m for m in active}
        match = Match.objects.select_related("club", "local", "visiting").filter(
            public_id=match_id, club_id__in=list(members)).first()
        if match is None:
            raise ApiError("not_found", _("No encontrado."), 404)
        membership = members[match.club_id]
        can_manage = membership.can_manage
        call = Call.objects.filter(match=match).first()
        games = list(Game.objects.filter(match=match).order_by("n_game").select_related(
            "player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting").prefetch_related("results"))
        for game in games:
            game.result = next(iter(game.results.all()), None)
        phase = phase_for(match)
        today = datetime.date.today()
        player = Player.objects.filter(club=match.club, user=request.user).first()
        status = player_status(player, call, games) if player else None
        convocados = call_roster(call, games) if call else []
        availability = Availability.objects.filter(match=match, player=player).first() if player else None
        open_for_answers = bool(match.draft_mode and availability_logic.is_open(match))
        code = match_outcome(match)
        own, rival = club_score(match)
        # La lista de apuntados o convocados solo la ve quien gestiona; los jugadores, con la convocatoria cerrada y el
        # ajuste del equipo ``call_list_public`` encendido (como la web: ``Club.call_list_public``).
        show_call = call is not None and (
            can_manage or (not call.draft_mode and getattr(match.club, "call_list_public", False)))
        data = {
            "match": {
                "id": str(match.public_id), "team_id": str(match.club.public_id),
                "competition": match.club.competition, "competition_name": match.club.rules.name,
                "kind_label": _kind_label(match), "date": match.start_date.isoformat(),
                "date_label": date_short(match.start_date),
                "time": match.start_time.strftime("%H:%M") if match.start_time else None,
                "location": match.location or None, "maps_url": match.maps_url or None,
                "neutral_venue": bool(match.neutral_venue), "local": _side(match.local, match.local_name),
                "visiting": _side(match.visiting, match.visiting_name),
                "open": bool(match.draft_mode), "no_show": bool(match.no_show),
                "status_label": str(phase.label_for(can_manage, match.draft_mode and match.start_date < today)),
                "countdown": stage_countdown(match, today),
                "web_path": reverse("call_for_match", args=[match.public_id]),
            },
            "outcome": None if code is None else {
                "code": code, "label": str(OUTCOME_LABELS[code]), "own": own, "rival": rival,
                "league_points": match.league_points},
            "steps": _steps(phase),
            "me": _me(status, player is not None, can_manage, bool(games)),
            "can_manage": can_manage,
            "primary": _primary(match, phase, can_manage, call),
            "call": None if not show_call else {
                "count": len(convocados), "min": competition_for(match).min_call_players, "closed": not call.draft_mode,
                "players": [{"name": p.short_name, "sub": p.is_sub, "me": bool(player) and p.id == player.id}
                            for p in convocados]},
            "games": _games(match, games, player.id if player else None),
            # Aparte de ``games`` para no cambiar lo que cuentan las apps ya instaladas.
            "no_show_games": [{"n": g.n_game, "side": g.no_show} for g in games if g.no_show],
            "no_show_note": pair_no_show.explain(match, games) if competition_for(match).pair_no_show else "",
            "no_show_rule": pair_no_show.rule_kind(games) if competition_for(match).pair_no_show else "",
            "preview": _preview(match),
            "actions": _actions(match, call, games, membership) if can_manage else [],
            "answer": None if player is None else {
                "can_answer": open_for_answers, "value": availability.answer if availability else None,
                "comment": availability.comment if availability else ""},
        }
        if can_manage:
            data["availability"] = _availability(match, membership, open_for_answers)
        return json_ok(data)

    def patch(self, request, match_id):
        """
        Cuerpo ``{"date"?: "AAAA-MM-DD", "time"?: "HH:MM" | null, "location"?: texto}``: cambia la fecha, la hora y el
        lugar con ``MatchDateForm`` (mismas reglas que la web: lo que no llega se conserva, ``time`` nulo borra la
        hora, un lugar vacío usa el del equipo local salvo en sede neutral, donde es obligatorio). Solo quien gestiona
        (404 si no). 409 ``locked`` con el acta cerrada; 400 ``validation_error`` con ``fields``. Devuelve
        ``{"date", "time", "location", "maps_url"}``.
        """
        body = self.json_body(request)
        for name in ("date", "time", "location"):
            value = body.get(name)
            if name in body and not (isinstance(value, str) or (name == "time" and value is None)):
                raise invalid(name)
        match, _membership = _managed_match(request.user, match_id)
        if not match.draft_mode:
            raise ApiError("locked", _("Reabre el acta para cambiar la fecha y la hora del enfrentamiento."), 409)
        current_time = match.start_time.strftime("%H:%M") if match.start_time else ""
        data = {"start_date": body.get("date", match.start_date.isoformat()),
                "start_time": (body.get("time") or "") if "time" in body else current_time}
        if "location" in body:
            data["location"] = body["location"]
        form = MatchDateForm(data, instance=match)
        if not form.is_valid():
            names = {"start_date": "date", "start_time": "time"}
            raise ApiError("validation_error", _("Revisa los datos del formulario."), 400, extra={"fields": {
                names.get(field, field): [str(e) for e in errors] for field, errors in form.errors.items()}})
        match = form.save()
        return json_ok({"date": match.start_date.isoformat(),
                        "time": match.start_time.strftime("%H:%M") if match.start_time else None,
                        "location": match.location or None, "maps_url": match.maps_url or None})


def _report_state(call, match, user, resend):
    """
    Envía el informe del cierre como la web (``match.views.close_call``) y devuelve cómo quedó: ``skipped`` (partido
    pasado o ya enviado y sin pedir reenvío), ``sent``, ``pending`` (se reintenta solo), ``no_email`` o ``failed``.
    """
    already_sent = call.report_deliveries.filter(status=ReportDelivery.SENT).exists()
    if (is_past_match(match) or already_sent) and not resend:
        return "skipped"
    try:
        deliveries = send_call_report(call, sender=user)
    except Exception:
        logger.exception("No se pudo enviar el informe de la convocatoria %s", call.pk)
        return "failed"
    if not deliveries:
        return "no_email"
    return "sent" if all(d.status == ReportDelivery.SENT for d in deliveries) else "pending"


class CloseCallView(ApiView):
    """``POST /api/v1/matches/<id>/close-call``: cierra la convocatoria (mismas reglas que ``match.views.close_call``)."""

    def post(self, request, match_id):
        """
        Cuerpo opcional ``{"allow_short"?, "force_finals"?, "resend_report"?}`` (booleanos). Solo quien gestiona el
        equipo (404 si no). 409 ``cannot_close`` con el motivo de la web si no se puede cerrar (sin apuntados, por
        debajo del mínimo, ya cerrada); 409 ``short_call`` si falta gente pero la competición deja cerrar con
        ``allow_short``; 409 ``finals_rule`` si la regla de fases finales pide ``force_finals``. Devuelve
        ``{"closed": true, "report": "sent" | "pending" | "no_email" | "failed" | "skipped"}``.
        """
        body = self.json_body(request)
        flags = {}
        for name in ("allow_short", "force_finals", "resend_report"):
            value = body.get(name, False)
            if not isinstance(value, bool):
                raise invalid(name)
            flags[name] = value
        active, _suspended = _memberships(request.user)
        members = {m.club_id: m for m in active if m.can_manage}
        call = Call.objects.select_related("match__club").filter(
            match__public_id=match_id, match__club_id__in=list(members)).first()
        if call is None:
            raise ApiError("not_found", _("No encontrado."), 404)
        match = call.match
        is_valid, message = validate_call(call, allow_short=flags["allow_short"])
        if not is_valid:
            # Falta gente pero la competición deja cerrar si se confirma: la app pregunta y vuelve a enviar.
            count = call.players.count()
            can_confirm = (call.draft_mode and 0 < count < competition_for(match).min_call_players
                           and lineup.short_call_allowed(match.club.rules, count) and not flags["allow_short"])
            code = "short_call" if can_confirm else "cannot_close"
            raise ApiError(code, str(message), 409)
        short = league.finals_shortfall(match, call.players.all())
        if short and not flags["force_finals"]:
            names = ", ".join(p.full_name for p, _n in short)
            raise ApiError("finals_rule", _("Según el reglamento, en esta fase solo pueden jugar quienes han jugado al "
                                            "menos %(n)s enfrentamientos de liga esta temporada. No lo cumplen: "
                                            "%(names)s.") % {"n": match.club.rules.finals_min_regular, "names": names}, 409)
        with transaction.atomic():
            # Cierre atómico: si otra petición la cerró en el mismo instante, esta no repite el informe.
            if not Call.objects.filter(pk=call.pk, draft_mode=True).update(draft_mode=False):
                raise ApiError("cannot_close", _("La convocatoria ya estaba cerrada."), 409)
        call.draft_mode = False
        pairing_store.refresh(call)
        return json_ok({"closed": True, "report": _report_state(call, match, request.user, flags["resend_report"])})


def _managed_match(user, match_id):
    """Enfrentamiento de un equipo que la cuenta gestiona, con su pertenencia; 404 si no."""
    active, _suspended = _memberships(user)
    members = {m.club_id: m for m in active if m.can_manage}
    match = Match.objects.select_related("club", "local", "visiting").filter(
        public_id=match_id, club_id__in=list(members)).first()
    if match is None:
        raise ApiError("not_found", _("No encontrado."), 404)
    return match, members[match.club_id]


class AvailabilityLinkView(ApiView):
    """``GET /api/v1/matches/<id>/availability-link``: enlace de disponibilidad y su texto listo para compartir."""

    def get(self, request, match_id):
        """
        Solo capitán y gestores (404 si no). Devuelve ``{"url", "text", "whatsapp_url", "open"}`` con el texto prefabricado
        de la web (``call.availability.share_text``); la app no compone nada.
        """
        match, _membership = _managed_match(request.user, match_id)
        url = availability_logic.link_url(request, match)
        text = availability_logic.share_text(match, url)
        return json_ok({"url": url, "text": text, "whatsapp_url": availability_logic.whatsapp_url(text),
                        "open": availability_logic.is_open(match)})


class AvailabilityTokenView(ApiView):
    """``GET /api/v1/availability/<token>``: a qué enfrentamiento lleva un enlace de disponibilidad (enlaces universales)."""

    def get(self, request, token):
        """
        ``{"match", "team", "open"}`` con los identificadores públicos del enfrentamiento y su equipo (la app abre la ficha) y
        si aún se puede responder. Mismas reglas que la página web ``/match/disponibilidad/<token>/``: 404 ``not_found`` si el
        enlace no existe o el capitán lo sustituyó, 403 ``suspended`` si el equipo está suspendido y 403 ``not_member`` si la
        cuenta no es del equipo (no se devuelve ningún dato del enfrentamiento).
        """
        match = Match.objects.select_related("club").filter(availability_token=token).first()
        if match is None:
            raise ApiError("not_found", _("Este enlace de disponibilidad no es válido."), 404)
        active, suspended = _memberships(request.user)
        if not any(m.club_id == match.club_id for m in active):
            if any(club.id == match.club_id for club in suspended):
                raise ApiError("suspended", _("Este equipo está suspendido."), 403)
            raise ApiError("not_member", _("Este enlace es de un equipo al que no perteneces."), 403)
        return json_ok({"match": str(match.public_id), "team": str(match.club.public_id),
                        "open": availability_logic.is_open(match)})


class AvailabilityRemindView(ApiView):
    """``POST /api/v1/matches/<id>/availability/remind``: recordatorio por correo a quienes no han respondido."""

    def post(self, request, match_id):
        """
        Solo el capitán (404 si no gestiona; 403 ``forbidden`` si es gestor), con las mismas reglas que la web: 409 ``closed``
        si ya no se puede responder, ``nobody_pending`` si nadie tiene pendiente, ``cooldown`` (con ``minutes`` en la
        respuesta) si hubo otro hace menos de una hora, ``daily_limit`` si el equipo pasó de 10 al día; 502
        ``email_failed`` si no salió ningún correo. Devuelve ``{"sent": n}``.
        """
        match, membership = _managed_match(request.user, match_id)
        if not membership.is_admin:
            raise ApiError("forbidden", _("Solo el capitán puede enviar recordatorios."), 403)
        if not availability_logic.is_open(match):
            raise ApiError("closed", _("La convocatoria está cerrada."), 409)
        if not availability_logic.pending_players(match):
            raise ApiError("nobody_pending", _("Nadie tiene pendiente responder."), 409)
        if not availability_logic.claim_reminder(match):
            minutes = availability_logic.reminder_minutes_left(match) or 1
            raise ApiError("cooldown", ngettext(
                "Ya enviaste un recordatorio hace poco. Podrás enviar otro en %(n)s minuto.",
                "Ya enviaste un recordatorio hace poco. Podrás enviar otro en %(n)s minutos.", minutes) % {"n": minutes},
                409, extra={"minutes": minutes})
        if availability_logic.club_over_daily_limit(match.club):
            availability_logic.release_reminder(match)
            raise ApiError("daily_limit", _("Has enviado muchos recordatorios hoy. Prueba de nuevo mañana."), 409)
        sent = availability_logic.send_reminder(request, match)
        if not sent:
            availability_logic.release_reminder(match)
            raise ApiError("email_failed", _("No se pudo enviar ningún correo. Inténtalo de nuevo en unos minutos."), 502)
        return json_ok({"sent": sent})


class MatchReportView(ApiView):
    """``GET /api/v1/matches/<id>/report.pdf``: el informe de la convocatoria en PDF para verlo o compartirlo."""

    def get(self, request, match_id):
        """
        Solo capitán y gestores (404 si no, o si aún no hay convocatoria). Devuelve el PDF (``application/pdf``) con el
        nombre del informe en ``Content-Disposition``; 429 si se pide más de 30 veces por minuto, como la web.
        """
        match, _membership = _managed_match(request.user, match_id)
        call = Call.objects.filter(match=match).first()
        if call is None:
            raise ApiError("not_found", _("No encontrado."), 404)
        if ratelimit.too_many_user(request, "report-pdf", 30, 60):
            raise ApiError("rate_limited", _("Demasiadas peticiones. Espera un momento."), 429)
        response = HttpResponse(render_report(build_report(call)), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{report_filename(match)}"'
        return response


class MatchResultImageView(ApiView):
    """``GET /api/v1/matches/<id>/result.jpg``: la imagen del resultado (la misma de la web) para compartirla desde la app."""

    def get(self, request, match_id):
        """
        Solo capitán y gestores (404 si no, o si el acta sigue abierta). Devuelve el JPEG de ``build_result_jpeg``
        (``image/jpeg``); 429 si se pide más de 30 veces por minuto.
        """
        from match.models import Game
        from match.result_image import build_result_jpeg
        from match.views import match_outcome

        match, _membership = _managed_match(request.user, match_id)
        if match.draft_mode:
            raise ApiError("not_found", _("No encontrado."), 404)
        if ratelimit.too_many_user(request, "result-image", 30, 60):
            raise ApiError("rate_limited", _("Demasiadas peticiones. Espera un momento."), 429)
        games = list(
            Game.objects.filter(match=match).order_by("n_game")
            .select_related("player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting")
            .prefetch_related("results")
        )
        response = HttpResponse(build_result_jpeg(match, games, match_outcome(match)), content_type="image/jpeg")
        response["Content-Disposition"] = 'inline; filename="resultado-zyra.jpg"'
        response["Cache-Control"] = "private, no-store"
        return response


class MatchLineupImageView(ApiView):
    """``GET /api/v1/matches/<id>/lineup.jpg``: la imagen de la alineación (la misma de la web) para compartirla desde la app."""

    def get(self, request, match_id):
        """
        Solo capitán y gestores. 404 si el acta está cerrada o aún no hay parejas alineadas; 429 si se pide más de 30
        veces por minuto. Devuelve el JPEG de ``build_lineup_jpeg`` (``image/jpeg``).
        """
        from match.lineup_image import build_lineup_jpeg
        from match.models import Game

        match, _membership = _managed_match(request.user, match_id)
        games = list(
            Game.objects.filter(match=match).order_by("n_game")
            .select_related("player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting")
        )
        if not match.draft_mode or not lineup_rows(match, games):
            raise ApiError("not_found", _("No encontrado."), 404)
        if ratelimit.too_many_user(request, "lineup-image", 30, 60):
            raise ApiError("rate_limited", _("Demasiadas peticiones. Espera un momento."), 429)
        response = HttpResponse(build_lineup_jpeg(match, games), content_type="image/jpeg")
        response["Content-Disposition"] = 'inline; filename="alineacion-zyra.jpg"'
        response["Cache-Control"] = "private, no-store"
        return response


class ReopenCallView(ApiView):
    """``POST /api/v1/matches/<id>/reopen-call``: reabre la convocatoria cerrada (como ``match.views.reopen_call``)."""

    def post(self, request, match_id):
        """
        Solo quien gestiona (404 si no). 409 ``cannot_reopen`` con el motivo de la web: acta cerrada, convocatoria ya
        abierta o con parejas alineadas. Devuelve ``{"reopened": true}``.
        """
        match, _membership = _managed_match(request.user, match_id)
        call = Call.objects.filter(match=match).first()
        if call is None:
            raise ApiError("not_found", _("No encontrado."), 404)
        if not match.draft_mode:
            raise ApiError("cannot_reopen", _("El acta está cerrada: reábrela primero."), 409)
        if call.draft_mode:
            raise ApiError("cannot_reopen", _("La convocatoria ya estaba abierta."), 409)
        if match.games.exists():
            raise ApiError("cannot_reopen", _("Ya hay parejas alineadas: elimínalas antes de reabrir la convocatoria."), 409)
        call.draft_mode = True
        call.save()
        pairing_store.invalidate(call)
        return json_ok({"reopened": True})


class ReopenMatchView(ApiView):
    """``POST /api/v1/matches/<id>/reopen``: reabre el acta cerrada (como ``match.views.reopen_match``)."""

    def post(self, request, match_id):
        """Solo quien gestiona (404 si no). 409 ``cannot_reopen`` si el acta ya estaba abierta. Devuelve ``{"reopened": true}``."""
        match, _membership = _managed_match(request.user, match_id)
        if match.draft_mode:
            raise ApiError("cannot_reopen", _("El acta ya estaba abierta."), 409)
        with transaction.atomic():
            match.games.update(draft_mode=True)
            match.result, match.result_points, match.draft_mode = outcomes.NONE, outcomes.NONE, True
            match.no_show = ""
            match.reopened_at, match.reopened_by, match.was_closed = timezone.now(), request.user, True
            match.save()
        return json_ok({"reopened": True})


class ResendReportView(ApiView):
    """``POST /api/v1/matches/<id>/resend-report``: vuelve a enviar el informe de la convocatoria cerrada."""

    def post(self, request, match_id):
        """
        Solo quien gestiona (404 si no; también si no hay convocatoria). 409 ``cannot_resend`` si la convocatoria sigue
        abierta; 429 a partir de 10 reenvíos por hora. Devuelve ``{"report": "sent" | "pending" | "no_email" | "failed"}``.
        """
        match, _membership = _managed_match(request.user, match_id)
        call = Call.objects.filter(match=match).first()
        if call is None:
            raise ApiError("not_found", _("No encontrado."), 404)
        if ratelimit.too_many_user(request, "resend-report", 10, 60 * 60):
            raise ApiError("rate_limited", _("Demasiadas peticiones. Espera un momento."), 429)
        if call.draft_mode:
            raise ApiError("cannot_resend", _("Cierra la convocatoria antes de enviar el informe."), 409)
        return json_ok({"report": _report_state(call, match, request.user, True)})


class NoShowView(ApiView):
    """``POST /api/v1/matches/<id>/no-show``: marca el enfrentamiento como «No presentado» (``match.views.mark_no_show``)."""

    def post(self, request, match_id):
        """
        Cuerpo ``{"side": "own" | "rival"}``. Solo quien gestiona (404 si no). 409 ``cannot_no_show`` si la competición no
        lo permite, es amistoso o el acta está cerrada. Devuelve ``{"no_show": side}``.
        """
        side = self.json_body(request).get("side")
        if side not in (Match.NO_SHOW_OWN, Match.NO_SHOW_RIVAL):
            raise invalid("side")
        match, _membership = _managed_match(request.user, match_id)
        if not competition_for(match).no_show or match.is_friendly:
            raise ApiError("cannot_no_show", _("Este enfrentamiento no se puede marcar como no presentado."), 409)
        if not match.draft_mode:
            raise ApiError("cannot_no_show", _("El acta ya está cerrada: reábrela antes de marcarlo como no presentado."), 409)
        with transaction.atomic():
            no_show_backup.snapshot(match)
            match.games.all().delete()
            match.result, match.result_points = no_show_score(match, side)
            match.no_show, match.draft_mode = side, False
            match.save()
        return json_ok({"no_show": side})


class UndoNoShowView(ApiView):
    """``POST /api/v1/matches/<id>/undo-no-show``: quita el «No presentado» y reabre el acta."""

    def post(self, request, match_id):
        """Solo quien gestiona (404 si no). 409 ``cannot_undo`` si no estaba marcado. Devuelve ``{"undone": true, "recovered": bool}``."""
        match, _membership = _managed_match(request.user, match_id)
        if not match.no_show:
            raise ApiError("cannot_undo", _("Este enfrentamiento no está marcado como no presentado."), 409)
        with transaction.atomic():
            match.no_show = ""
            match.result, match.result_points, match.draft_mode = outcomes.NONE, outcomes.NONE, True
            match.was_closed = True
            recovered = no_show_backup.restore(match)
            match.save()
        return json_ok({"undone": True, "recovered": bool(recovered)})


class DeleteMatchView(ApiView):
    """``POST /api/v1/matches/<id>/delete``: elimina un enfrentamiento abierto (``match.views.delete_match``)."""

    def post(self, request, match_id):
        """
        Solo quien gestiona (404 si no). 403 ``forbidden`` si ya tuvo el acta cerrada y quien pide no es el capitán; 409
        ``cannot_delete`` si el acta está cerrada. Queda en el registro de auditoría. Devuelve ``{"deleted": true}``.
        """
        match, membership = _managed_match(request.user, match_id)
        if match.was_closed and not membership.is_admin:
            raise ApiError("forbidden", _("Este enfrentamiento ya tuvo el acta cerrada: solo el capitán puede eliminarlo. "
                                          "Puedes corregir el acta y volver a cerrarla."), 403)
        if not match.draft_mode:
            raise ApiError("cannot_delete", _("No se puede eliminar un enfrentamiento ya confirmado"), 409)
        audit(request, "match.delete", match, label=str(match)[:200], club=match.club.name,
              date=match.start_date.isoformat() if match.start_date else None, season=match.season,
              games=match.games.count(), was_closed=match.was_closed or None)
        match.delete()
        return json_ok({"deleted": True})
