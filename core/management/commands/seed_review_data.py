"""Comando seed_review_data: añade partidos cerrados con resultados a la cuenta de demostración del revisor de Apple."""
import datetime
from unittest import mock

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.models import Club, Membership
from match.models import Game, Match, Result
from match.views import close_match_now
from players.models import Player
from team.models import Team

# (partido, pareja local por índice de jugador, sets «local-visitante»): ganan las parejas 1, 2 y 4 en el primero.
FIRST = [((0, 1), [(6, 3), (6, 4)]), ((2, 3), [(4, 6), (6, 3), (6, 2)]), ((4, 5), [(3, 6), (4, 6)]),
         ((6, 7), [(6, 2), (6, 1)]), ((0, 2), [(6, 4), (3, 6), (6, 4)])]
SECOND = [((0, 3), [(6, 4), (6, 4)]), ((1, 2), [(3, 6), (6, 4), (4, 6)]), ((4, 6), [(6, 1), (6, 2)]),
          ((5, 7), [(2, 6), (3, 6)]), ((0, 1), [(7, 5), (6, 4)])]
POINTS = [3, 3, 2, 2, 2]


def create_closed_match(club, own, rival, rival_name, days, plan, players, location):
    """Crea un enfrentamiento ``days`` días respecto a hoy con sus cinco partidos y resultados, y cierra el acta sin enviar correo."""
    match = Match.objects.create(club=club, local=own, visiting=rival, location=location, rival_name=rival_name,
                                 start_date=timezone.localdate() + datetime.timedelta(days=days),
                                 start_time=datetime.time(18, 0))
    for number, ((first, second), sets) in enumerate(plan, start=1):
        sets = sets + [(None, None)] * (3 - len(sets))
        game = Game.objects.create(match=match, n_game=number, score=POINTS[number - 1], draft_mode=False,
                                   player_1_local=players[first], player_2_local=players[second])
        result = Result(game=game, draft_mode=False, set1_local=sets[0][0], set1_visiting=sets[0][1],
                        set2_local=sets[1][0], set2_visiting=sets[1][1],
                        set3_local=sets[2][0], set3_visiting=sets[2][1])
        result.save()
        game.winner = result.determine_winner().split()[-1]
        game.save(update_fields=["winner"])
    # Sin correo de resultado: los datos son ficticios y no deben avisar a nadie.
    with mock.patch("match.views.notify_match_closed"):
        code, message = close_match_now(match)
    if code != "closed":
        raise CommandError(f"No se pudo cerrar el acta: {message}")
    return match


class Command(BaseCommand):
    """Crea dos enfrentamientos pasados, con sus cinco partidos y resultados, y los cierra."""
    help = ("Añade a la cuenta de demostración del revisor (club «ZYRA PADEL») dos enfrentamientos ya jugados y con el acta "
            "cerrada para que las estadísticas y los resultados no estén vacíos. No hace nada si ya hay enfrentamientos cerrados.")

    def add_arguments(self, parser):
        """Opción --usuario (la cuenta creada con create_review_account)."""
        parser.add_argument("--usuario", default="revisor.apple", help="Nombre de usuario (por defecto revisor.apple).")

    @transaction.atomic
    def handle(self, *args, usuario="revisor.apple", **options):
        """Busca el club de la cuenta, crea los dos enfrentamientos y cierra sus actas."""
        membership = Membership.objects.filter(user__username__iexact=usuario).select_related("club").first()
        if membership is None:
            raise CommandError("No existe esa cuenta o no tiene club. Ejecuta antes create_review_account.")
        club = membership.club
        own = Team.objects.get(club=club, is_own=True)
        players = list(Player.objects.filter(club=club, team=own).order_by("-snp_score")[:8])
        if len(players) < 8:
            raise CommandError("El club necesita los ocho jugadores de create_review_account.")
        if Match.objects.filter(club=club, draft_mode=False).exists():
            self.stdout.write("Ya hay enfrentamientos cerrados; no se toca nada.")
            return
        for days, rival_name, plan in ((-14, "Rival Prueba", FIRST), (-7, "Club Sur Prueba", SECOND)):
            rival = Team.objects.filter(club=club, name=rival_name).first() or Team.objects.create(
                club=club, name=rival_name, location="Club Sur", is_own=False)
            create_closed_match(club, own, rival, rival_name, days, plan, players, "Pistas Norte")
        self.stdout.write(self.style.SUCCESS("Añadidos dos enfrentamientos cerrados con resultados."))
