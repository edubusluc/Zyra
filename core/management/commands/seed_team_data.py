"""Comando seed_team_data: genera datos de prueba (rivales, actas cerradas y un enfrentamiento futuro) para un equipo propio."""
import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.management.commands.seed_review_data import FIRST, SECOND, create_closed_match
from core.models import Membership
from match.models import Match
from players.models import Player
from team.models import Team

# (días respecto a hoy, rival, partidos con sets); el último no tiene partidos: queda abierto, por convocar.
CLOSED = ((-21, "Rival Test 1", FIRST), (-14, "Rival Test 2", SECOND), (-7, "Rival Test 1", FIRST))
UPCOMING = (5, "Rival Test 3")
RIVALS = ("Rival Test 1", "Rival Test 2", "Rival Test 3")
PLAYERS_NEEDED = 8


class Command(BaseCommand):
    """Rellena con datos ficticios un equipo propio de un club de pruebas."""
    help = ("Para el equipo propio TEAM_ID: completa hasta ocho jugadores «Jugador Test N», crea tres rivales «Rival Test N», "
            "tres enfrentamientos pasados con cinco partidos, resultados y acta cerrada, y uno futuro por convocar. "
            "No envía correos. Se niega si el equipo no es propio o el club tiene más usuarios que el capitán (salvo con --con-otros-usuarios), y no repite "
            "si ya hay enfrentamientos contra los rivales «Rival Test».")

    def add_arguments(self, parser):
        """Opción --team (identificador público del equipo, p. ej. TEAXXXXXXXXXXXX)."""
        parser.add_argument("--team", required=True, help="Identificador público del equipo propio.")
        parser.add_argument("--con-otros-usuarios", action="store_true",
                            help="Permite rellenar un club que tiene más usuarios que el capitán (confirma que es de pruebas).")

    @transaction.atomic
    def handle(self, *args, team=None, con_otros_usuarios=False, **options):
        """Valida el equipo y el club, y crea los jugadores, los rivales y los enfrentamientos."""
        # Sin distinguir mayúsculas: el identificador se copia a menudo en mayúsculas desde pantallas y chats.
        found = list(Team.objects.select_related("club").filter(public_id__iexact=team.strip())[:2])
        if len(found) != 1:
            raise CommandError("No existe ningún equipo con ese identificador." if not found
                               else "Ese identificador coincide con varios equipos; escríbelo con las mayúsculas exactas.")
        own = found[0]
        if not own.is_own:
            raise CommandError("Ese equipo es un rival, no el equipo propio de un club; no se toca nada.")
        club = own.club
        members = list(club.memberships.all())
        if not con_otros_usuarios and (len(members) != 1 or members[0].role != Membership.ADMIN):
            raise CommandError("El club tiene más usuarios que el capitán. Si es un club de pruebas, repite el comando con --con-otros-usuarios.")
        if Match.objects.filter(club=club, rival_name__in=RIVALS).exists():
            self.stdout.write("Ya hay enfrentamientos de prueba; no se toca nada.")
            return

        players = list(Player.objects.filter(club=club, team=own).order_by("-snp_score", "pk")[:PLAYERS_NEEDED])
        lowest = min((p.snp_score or 0 for p in players), default=60.0)
        while len(players) < PLAYERS_NEEDED:
            number = len(players) + 1
            lowest = max(lowest - 3.5, 1.0)
            players.append(Player.objects.create(
                club=club, team=own, name="Jugador", last_name=f"Test {number}",
                position="Derecha" if number % 2 else "Revés", snp_score=lowest))

        teams = {name: Team.objects.filter(club=club, name=name, is_own=False).first() or Team.objects.create(
            club=club, name=name, location="Club Test", is_own=False) for name in RIVALS}

        today = timezone.localdate()
        for days, rival_name, plan in CLOSED:
            create_closed_match(club, own, teams[rival_name], rival_name, days, plan, players, "Pistas Test")

        days, rival_name = UPCOMING
        Match.objects.create(club=club, local=own, visiting=teams[rival_name], location="Pistas Test", rival_name=rival_name,
                             start_date=today + datetime.timedelta(days=days), start_time=datetime.time(18, 0))
        self.stdout.write(self.style.SUCCESS(
            f"Añadidos {len(CLOSED)} enfrentamientos cerrados y 1 futuro al equipo «{own.name}»."))
