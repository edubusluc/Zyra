"""Comando ``demo_friends``: cuentas y partidos inventados para probar Amigos en una copia local."""
import datetime

from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import get_random_string

from core.email_verification import is_verified
from core.models import Membership
from friends import people, services, switch
from friends.models import OTHER_SLOTS, Follow, FriendMatch

# Dominio reservado: a estas cuentas no puede llegar ningún correo. También sirve para encontrarlas y borrarlas.
DOMAIN = "@demo.invalid"
PEOPLE = (("Marta", "Gil"), ("Pablo", "Vidal"), ("Leo", "Ruiz"), ("Dani", "Mora"), ("Sergio", "Costa"), ("Sara", "Peña"))
MARTA, PABLO, LEO, DANI, SERGIO, SARA = range(6)


class Command(BaseCommand):
    """Crea (o borra con ``--borrar``) seis cuentas que conocen a la del usuario. Solo con DEBUG: nunca en producción."""
    help = "Inventa amigos y partidos para una cuenta y enciende Amigos. Solo en local (DEBUG)."

    def add_arguments(self, parser):
        """Usuario y ``--borrar``."""
        parser.add_argument("usuario", help="nombre de usuario de la cuenta")
        parser.add_argument("--borrar", action="store_true", help="quita las cuentas inventadas y sus partidos")

    @transaction.atomic
    def handle(self, *args, usuario, borrar, **options):
        """Borra lo inventado que hubiera y, si no se pidió solo eso, lo crea otra vez."""
        if not settings.DEBUG:
            raise CommandError("Solo se puede usar en local, con DEBUG activado.")
        user = get_user_model().objects.filter(username=usuario).first()
        if user is None:
            raise CommandError(f"No existe el usuario «{usuario}».")
        self._clear()
        if borrar:
            self.stdout.write("Cuentas y partidos inventados borrados.")
            return
        if not is_verified(user):
            # Sin el correo confirmado Zyra no deja apuntar partidos con otras personas; en local no hay correo que abrir.
            if not user.email:
                raise CommandError(f"«{usuario}» no tiene email: pónselo antes en «Mi perfil».")
            EmailAddress.objects.update_or_create(user=user, email=user.email, defaults={"verified": True, "primary": True})
            self.stdout.write(f"Email de «{usuario}» dado por confirmado.")
        switch.set_enabled(True)
        password = get_random_string(12)
        accounts = [self._account(first, last, password) for first, last in PEOPLE]
        self._relations(user, accounts)
        self._matches(user, accounts)
        self.stdout.write(f"Amigos encendido. Ábrelo en /amigos/ con «{usuario}» o entra con una de estas cuentas (clave {password}):")
        for account in accounts:
            self.stdout.write(f"  {account.username} · {account.get_full_name()}")

    @staticmethod
    def _clear():
        """Quita las cuentas inventadas y los partidos en los que estén."""
        accounts = get_user_model().objects.filter(email__endswith=DOMAIN)
        FriendMatch.objects.filter(pk__in=FriendMatch.objects.filter(players__user__in=accounts).values("pk")).delete()
        accounts.delete()

    @staticmethod
    def _account(first, last, password):
        """Una cuenta con el correo verificado y su perfil; el de Sara es privado y nadie enseña sus partidos menos Marta."""
        username = f"demo-{first.lower()}"
        account = get_user_model().objects.create_user(username, username + DOMAIN, password, first_name=first, last_name=last)
        EmailAddress.objects.create(user=account, email=account.email, verified=True, primary=True)
        people.save_profile(account, public=first != "Sara", show_matches=first == "Marta", show_balance=first == "Marta")
        return account

    @staticmethod
    def _relations(user, accounts):
        """
        Marta, Pablo y Leo son amigos; Sergio y Sara le siguen o se lo piden; Dani es de su equipo, si tiene. Quien no ha entrado aún en
        Amigos no se puede seguir, así que entonces se anota directamente, para que pueda probar la primera vez.
        """
        entered = people.profile_of(user) is not None
        for n in (MARTA, PABLO, LEO, SERGIO, SARA):
            if n in (MARTA, PABLO, LEO):
                people.follow(user, accounts[n])
            if entered:
                people.follow(accounts[n], user, by_link=n in (MARTA, PABLO, LEO))
            else:
                Follow.objects.create(follower=accounts[n], followed=user, accepted=True)
        membership = Membership.objects.filter(user=user).first()
        if membership:
            for account in (accounts[MARTA], accounts[DANI]):
                Membership.objects.create(user=account, club=membership.club)

    @staticmethod
    def _matches(user, accounts):
        """
        Partidos del último mes: aceptados, uno por aceptar, uno que falta por aceptar a otra persona, uno con otro resultado propuesto y
        uno que Leo apuntó por su cuenta aunque ya estaba.
        """
        today = timezone.localdate()

        def note(author, days, sets, *players, accepted=()):
            """Apunta un partido de hace ``days`` días y lo aceptan las cuentas de ``accepted``, sin preguntar si ya hay uno parecido."""
            match = services.note(people.Circle(author), {
                "played_on": today - datetime.timedelta(days=days), "start_time": datetime.time(20), "place": "Club Los Olivos",
                "sets": sets, "players": dict(zip(OTHER_SLOTS, players))}, confirm=True)
            for account in accepted:
                services.accept(people.Circle(account), match.public_id, match.version, confirm=True)
            return match

        marta, pablo, leo = accounts[MARTA], accounts[PABLO], accounts[LEO]
        note(pablo, 1, [[4, 6], [6, 3], [7, 5]], user, "Nuria Cano", "Iván Soto")
        note(user, 7, [[6, 3], [6, 4]], marta, leo, "Dani Mora", accepted=[marta])
        note(leo, 7, [[3, 6], [4, 6]], "Dani", user, "Marta")
        for days, sets in ((9, [[6, 2], [6, 4]]), (16, [[3, 6], [6, 4], [4, 6]]), (23, [[6, 1], [7, 6]])):
            note(user, days, sets, marta, pablo, "Sara Peña", accepted=[marta, pablo])
        disputed = note(user, 12, [[6, 4], [6, 4]], leo, "Iván Soto", "Rival", accepted=[])
        services.propose(people.Circle(leo), disputed.public_id, disputed.version, [[6, 4], [4, 6], [6, 3]])
