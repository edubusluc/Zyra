"""
«¿Quién eres en el equipo?»: con qué jugador de un club puede enlazarse una cuenta, cómo se enlaza y cómo crea el suyo.
Lo usan la web (``players.views``) y la API de la app (``api.views_profile``), para que las reglas sean las mismas.
"""
from django.db import IntegrityError, transaction
from django.db.models import BooleanField, ExpressionWrapper, Q
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from players.models import Player

ALREADY_LINKED = "already_linked"
PLAYER_TAKEN = "player_taken"


class ClaimError(Exception):
    """No se puede enlazar la cuenta; ``code`` es ``ALREADY_LINKED`` o ``PLAYER_TAKEN`` y el texto, el motivo."""

    def __init__(self, code, message):
        """Guarda el código además del mensaje que se enseña."""
        super().__init__(message)
        self.code = code


def already_linked():
    """La cuenta ya es un jugador de ese club."""
    return ClaimError(ALREADY_LINKED, _("Tu cuenta ya está enlazada a un jugador."))


def own_player(user, club):
    """Jugador de ``club`` enlazado a la cuenta, o ``None``."""
    return Player.objects.filter(club=club, user=user).first()


def previous_sheet(user, club):
    """
    La ficha que la cuenta dejó en el club, si fue exactamente una y sigue libre: a quien vuelve se le pregunta si es
    esa antes de enseñarle la lista. ``None`` en cualquier otro caso.
    """
    sheets = list(Player.objects.filter(club=club, user__isnull=True, past_user=user)[:2])
    return sheets[0] if len(sheets) == 1 else None


def candidates(user, club):
    """
    Todos los jugadores del club: primero los que la cuenta puede elegir y después los ocupados. Cada uno lleva
    ``linked`` (tiene cuenta, o la dejó otra persona) y ``previous`` (fue su ficha).
    """
    return (
        Player.objects.filter(club=club)
        .annotate(linked=ExpressionWrapper(Q(user__isnull=False) | (Q(past_user__isnull=False) & ~Q(past_user=user)),
                                           output_field=BooleanField()),
                  previous=ExpressionWrapper(Q(past_user=user), output_field=BooleanField()))
        .order_by("linked", "-previous", "-in_team", "name", "last_name")
    )


def link(user, club, player_id):
    """
    «Soy yo»: enlaza la cuenta con un jugador del club que aún no tiene cuenta y lo devuelve. 404 si no es del club;
    ``ClaimError`` si la cuenta ya tiene jugador o el elegido está ocupado.
    """
    with transaction.atomic():
        player = get_object_or_404(Player.objects.select_for_update(), public_id=player_id, club=club)
        if own_player(user, club):
            raise already_linked()
        if not player.is_claimable_by(user):
            raise ClaimError(PLAYER_TAKEN, _("Ese jugador ya está enlazado a otra cuenta. Si eres tú, habla con tu capitán."))
        # Volver a su ficha anterior (salió o lo dieron de baja) es un alta: vuelve a la plantilla.
        returning = player.past_user_id == user.id and not player.in_team
        player.user = user
        player.in_team = player.in_team or returning
        player.save(update_fields=["user", "in_team"])
        # Quien se registró con SNP no escribió su nombre: la cuenta toma el del jugador.
        if not (user.first_name or user.last_name):
            user.first_name, user.last_name = player.name, player.last_name
            user.save(update_fields=["first_name", "last_name"])
    return player


def create(user, club, form):
    """
    Crea el jugador de quien no está en la lista, ya enlazado a su cuenta. ``form`` es un ``NewOwnPlayerForm`` válido.
    ``ClaimError`` si la cuenta ya tiene jugador (por ejemplo, lo enlazó en otra pestaña mientras tanto).
    """
    try:
        with transaction.atomic():
            if own_player(user, club):
                raise already_linked()
            player = form.save(commit=False)
            player.club = club
            player.team = club.own_team
            player.user = user
            player.save()
    except IntegrityError:
        # Dos altas a la vez: la restricción de un jugador por cuenta y club deja pasar solo una.
        raise already_linked()
    return player
