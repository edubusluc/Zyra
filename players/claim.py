"""
«¿Quién eres en el equipo?»: con qué jugador de un club puede enlazarse una cuenta, cómo se enlaza y cómo crea el suyo.
Lo usan la web (``players.views``), el enlace de disponibilidad (``call.views``) y la API de la app
(``api.views_profile``), para que las reglas sean las mismas.

La persona es la cuenta: quien ya ha sido un jugador (en este club o en otro) solo elige fichas con su nombre o
uno parecido, y si crea la suya es con sus datos. Si el nombre no se parece, la enlaza el capitán (``assign``).
"""
from django.db import IntegrityError, transaction
from django.db.models import BooleanField, ExpressionWrapper, F, Q
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from core.models import Membership
from core.similarity import is_similar
from players.copy import take_person
from players.models import Player

ALREADY_LINKED = "already_linked"
PLAYER_TAKEN = "player_taken"
OTHER_PERSON = "other_person"


class ClaimError(Exception):
    """No se puede enlazar la cuenta; ``code`` es ``ALREADY_LINKED``, ``PLAYER_TAKEN`` u ``OTHER_PERSON`` y el texto, el motivo."""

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


def own_sheets(user):
    """
    Todas las fichas que son o han sido de la cuenta, en cualquier club: primero las enlazadas ahora y después las
    anteriores, de la más reciente a la más antigua.
    """
    return list(Player.objects.filter(Q(user=user) | Q(past_user=user))
                .order_by(F("user").asc(nulls_last=True), F("left_on").desc(nulls_last=True), "pk"))


def person(user):
    """La ficha que dice quién es la cuenta (nombre, foto, posición y mano), o ``None`` si nunca ha tenido ninguna."""
    sheets = own_sheets(user)
    return sheets[0] if sheets else None


def _is_person(player, sheets):
    """True si ``player`` se llama igual o parecido a alguna de ``sheets``, o si no hay ninguna con la que comparar."""
    return not sheets or any(is_similar(f"{player.name} {player.last_name}", f"{s.name} {s.last_name}", min_subset_tokens=2)
                             for s in sheets)


def previous_sheet(user, club):
    """
    La ficha que la cuenta dejó en el club, si fue exactamente una y sigue libre: a quien vuelve se le pregunta si es
    esa antes de enseñarle la lista. ``None`` en cualquier otro caso.
    """
    sheets = list(Player.objects.filter(club=club, user__isnull=True, past_user=user)[:2])
    return sheets[0] if len(sheets) == 1 else None


def suggested_sheet(user, club):
    """
    La ficha libre de la plantilla que se llama como la persona, si es exactamente una: a quien llega de otro equipo
    se le pregunta si es esa antes de enseñarle la lista. ``None`` si la cuenta nunca ha tenido ficha.
    """
    if not own_sheets(user):
        return None
    free = [p for p in candidates(user, club) if p.available]
    return free[0] if len(free) == 1 and free[0].in_team else None


def candidates(user, club, search=""):
    """
    Lista de los jugadores del club (los que contienen ``search`` en el nombre): primero los que la cuenta puede
    elegir y después los demás. Cada uno lleva ``linked`` (tiene cuenta, o la dejó otra persona), ``previous`` (fue su
    ficha) y ``available`` (la puede elegir: está libre y, si la cuenta ya ha tenido ficha, se llama como ella).
    """
    players = Player.objects.filter(club=club)
    if search:
        players = players.filter(Q(name__icontains=search) | Q(last_name__icontains=search))
    players = list(
        players
        .annotate(linked=ExpressionWrapper(Q(user__isnull=False) | (Q(past_user__isnull=False) & ~Q(past_user=user)),
                                           output_field=BooleanField()),
                  previous=ExpressionWrapper(Q(past_user=user), output_field=BooleanField()))
        .order_by("linked", "-previous", "-in_team", "name", "last_name")
    )
    sheets = own_sheets(user)
    for player in players:
        player.available = not player.linked and (player.previous or _is_person(player, sheets))
    return sorted(players, key=lambda p: not p.available)


def link(user, club, player_id):
    """
    «Soy yo»: enlaza la cuenta con un jugador del club que aún no tiene cuenta y lo devuelve. 404 si no es del club;
    ``ClaimError`` si la cuenta ya tiene jugador, el elegido está ocupado o es otra persona.
    """
    with transaction.atomic():
        player = get_object_or_404(Player.objects.select_for_update(), public_id=player_id, club=club)
        if own_player(user, club):
            raise already_linked()
        if not player.is_claimable_by(user):
            raise ClaimError(PLAYER_TAKEN, _("Ese jugador ya está enlazado a otra cuenta. Si eres tú, habla con tu capitán."))
        if player.past_user_id != user.id and not _is_person(player, own_sheets(user)):
            raise ClaimError(OTHER_PERSON, _("Esa ficha no tiene tu nombre. Si eres tú, tu capitán puede enlazarla con tu cuenta."))
        _attach(player, user)
    return player


def _attach(player, user):
    """Enlaza la ficha, ya comprobada y bloqueada, con la cuenta: mandan los datos de la persona (``take_person``)."""
    # Volver a su ficha anterior (salió o lo dieron de baja) es un alta: vuelve a la plantilla.
    returning = player.past_user_id == user.id and not player.in_team
    take_person(player, user)
    player.user = user
    player.in_team = player.in_team or returning
    player.save(update_fields=["user", "in_team", "name", "last_name", "photo"])
    # Quien se registró con SNP no escribió su nombre: la cuenta toma el del jugador.
    if not (user.first_name or user.last_name):
        user.first_name, user.last_name = player.name, player.last_name
        user.save(update_fields=["first_name", "last_name"])


def assignable_members(player):
    """
    Membresías a las que el capitán puede enlazar ``player``: las del club sin jugador. Si la ficha la dejó una
    cuenta, solo esa; vacío si ya tiene cuenta.
    """
    members = Membership.objects.filter(club=player.club).select_related("user").order_by("user__username")
    if player.user_id:
        return members.none()
    if player.past_user_id:
        members = members.filter(user_id=player.past_user_id)
    return members.exclude(user__in=Player.objects.filter(club=player.club, user__isnull=False).values("user"))


def assign(player_id, club, membership_id):
    """
    El capitán enlaza una ficha libre con un miembro sin jugador, se llame como se llame (apodos, erratas, nombres
    incompletos de SNP). 404 si la ficha o el miembro no son del club o no se pueden enlazar. Devuelve la ficha.
    """
    with transaction.atomic():
        player = get_object_or_404(Player.objects.select_for_update(), public_id=player_id, club=club)
        membership = get_object_or_404(assignable_members(player), public_id=membership_id)
        _attach(player, membership.user)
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
            me = person(user)
            if me and not player.photo and me.photo:
                player.photo = me.photo.name
            player.user = user
            player.save()
    except IntegrityError:
        # Dos altas a la vez: la restricción de un jugador por cuenta y club deja pasar solo una.
        raise already_linked()
    return player
