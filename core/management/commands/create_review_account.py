"""Comando create_review_account: crea la cuenta de demostración para el revisor de Apple."""
import datetime
import getpass

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.models import Club
from core.services import create_club
from match.models import Match
from players.models import Player
from team.models import Team

User = get_user_model()

PLAYERS = [
    ("Jugador", "Prueba 1", "Derecha", 62.0), ("Jugador", "Prueba 2", "Revés", 58.5),
    ("Jugador", "Prueba 3", "Derecha", 55.0), ("Jugador", "Prueba 4", "Revés", 51.5),
    ("Jugador", "Prueba 5", "Derecha", 47.0), ("Jugador", "Prueba 6", "Revés", 44.0),
    ("Jugador", "Prueba 7", "Derecha", 40.5), ("Jugador", "Prueba 8", "Revés", 37.0),
]


class Command(BaseCommand):
    """Crea una cuenta de capitán con un club «ZYRA PADEL» ficticio para que Apple revise la app."""
    help = (
        "Crea la cuenta de demostración del revisor de Apple: capitán con el club y equipo «ZYRA PADEL», "
        "un rival, ocho jugadores «Jugador Prueba N» y un partido próximo, todo ficticio. La contraseña "
        "se pide por teclado (nunca como argumento) y el comando se niega si el usuario ya existe."
    )

    def add_arguments(self, parser):
        """Opciones --usuario y --email."""
        parser.add_argument("--usuario", default="revisor.apple", help="Nombre de usuario (por defecto revisor.apple).")
        parser.add_argument("--email", default="revisor.apple@zyrapadel.com",
                            help="Correo de la cuenta (no recibe mensajes; se marca verificado).")

    @transaction.atomic
    def handle(self, *args, usuario="revisor.apple", email="revisor.apple@zyrapadel.com", **options):
        """Pide la contraseña, crea la cuenta y los datos de ejemplo y escribe un resumen."""
        if User.objects.filter(username__iexact=usuario).exists() or User.objects.filter(email__iexact=email).exists():
            raise CommandError("Ya existe una cuenta con ese usuario o correo; no se toca nada.")
        password = getpass.getpass("Contraseña de la cuenta de demostración: ")
        if password != getpass.getpass("Repite la contraseña: "):
            raise CommandError("Las contraseñas no coinciden.")
        try:
            validate_password(password)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error

        user = User.objects.create_user(username=usuario, email=email, password=password)
        EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
        club = create_club("ZYRA PADEL", "Pistas Norte", user, country="ES")
        own = Team.objects.get(club=club, is_own=True)
        rival = Team.objects.create(club=club, name="Rival Prueba", location="Club Sur", is_own=False)
        for name, last_name, position, score in PLAYERS:
            Player.objects.create(club=club, team=own, name=name, last_name=last_name, position=position,
                                  snp_score=score)
        Match.objects.create(club=club, local=own, visiting=rival, location="Pistas Norte", rival_name="Rival Prueba",
                             start_date=timezone.localdate() + datetime.timedelta(days=7),
                             start_time=datetime.time(18, 0))
        self.stdout.write(self.style.SUCCESS(f"Cuenta «{usuario}» creada con el club «{club.name}»."))
