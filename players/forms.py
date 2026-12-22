"""Formularios de jugadores (alta, edición, perfil propio) y de la cuenta SNP del capitán."""
from django import forms
from django.utils.translation import gettext_lazy as _
from core.images import clean_photo_field
from core.similarity import same_name
from core.validators import player_name
from .models import Player, current_season, season_choices

# Etiquetas en español de los campos del jugador (salen en los avisos de error de los formularios)
PLAYER_LABELS = {
    'name': _("Nombre"), 'last_name': _("Apellidos"), 'position': _("Posición"),
    'skillfull_hand': _("Mano hábil"), 'photo': _("Foto"), 'in_team': _("En el equipo"),
}


def with_placeholder(choices):
    """Las opciones con «NONE» (sin indicar) al principio y rotulada «Elige una opción»."""
    return [("NONE", _("Elige una opción"))] + [c for c in choices if c[0] != "NONE"]


def season_field(form, club, current=None):
    """
    Cambia ``joined_season`` por un desplegable con búsqueda (``static/js/player-picker.js``) cuyas
    únicas opciones válidas son las temporadas de ``season_choices``; ``current`` (valor antiguo
    del jugador) se conserva como opción para no impedir guardar otros cambios.
    """
    extra = [current] if current else []
    form.fields['joined_season'] = forms.ChoiceField(
        label=_("Temporada en la que se unió"),
        choices=[(s, s) for s in season_choices(club, extra)],
        initial=current or current_season(),
        required=False,  # vacío = temporada actual (el valor por defecto del modelo)
        error_messages={"invalid_choice": _("Elige una de las temporadas de la lista.")},
        widget=forms.Select(attrs={
            "data-picker": "", "data-picker-toggle": "", "data-placeholder": _("Busca o elige una temporada"),
        }),
    )
    form.clean_joined_season = lambda: form.cleaned_data.get('joined_season') or current_season()


def _photo_attrs(player):
    """Atributos del campo de foto; con foto guardada, el recorte ofrece «Editar foto actual»."""
    attrs = {"class": "form-control", "accept": "image/*"}
    if player is not None and player.photo:
        attrs["data-current-photo"] = player.photo.url
    return attrs


class PlayerForm (forms.ModelForm):
    """Alta de un jugador por el capitán: nombre, apellidos, posición, mano hábil, temporada de incorporación y foto."""
    class Meta:
        model = Player
        fields = ['name', 'last_name', 'position', 'skillfull_hand', 'joined_season', 'photo']
        labels = PLAYER_LABELS

    def __init__(self, *args, club=None, **kwargs):
        """Pone «Elige una opción» en posición y mano hábil, el selector de temporada y limpia nombre y apellidos."""
        super().__init__(*args, **kwargs)
        self.fields['position'].choices = with_placeholder(Player.POSITIONS)
        self.fields['skillfull_hand'].choices = with_placeholder(Player.HAND)
        season_field(self, club)
        player_name(self, 'name', 'last_name')

    def clean_photo(self):
        """Valida, reduce y pasa a WebP la foto antes de guardarla (core/images.py)."""
        return clean_photo_field(self)


class PlayerEditForm(forms.ModelForm):
    """
    Edición de un jugador. Antes la vista guardaba lo que llegara en el POST sin
    validar (posiciones inventadas, temporadas con cualquier formato, nombres de más
    de 100 caracteres); ahora se aplican las mismas reglas que al crearlo. El capitán
    también puede cambiar la foto (sin subir ninguna se queda la que tenía).
    """
    class Meta:
        model = Player
        fields = ['name', 'last_name', 'position', 'skillfull_hand', 'joined_season', 'in_team', 'photo']
        labels = PLAYER_LABELS

    def __init__(self, *args, **kwargs):
        """Pone «Elige una opción» en posición y mano hábil y limpia el texto de nombre y apellidos."""
        super().__init__(*args, **kwargs)
        self.fields['position'].choices = with_placeholder(Player.POSITIONS)
        self.fields['skillfull_hand'].choices = with_placeholder(Player.HAND)
        self.fields['photo'].widget = forms.FileInput(attrs=_photo_attrs(self.instance))
        season_field(self, self.instance.club, self.instance.joined_season)
        player_name(self, 'name', 'last_name')

    def clean_photo(self):
        """Valida, reduce y pasa a WebP la foto antes de guardarla (core/images.py)."""
        return clean_photo_field(self)


class OwnPlayerForm(forms.ModelForm):
    """El propio jugador edita su perfil: posición, mano hábil y foto (el nombre y la temporada, no)."""
    class Meta:
        model = Player
        fields = ['position', 'skillfull_hand', 'photo']
        labels = PLAYER_LABELS

    def __init__(self, *args, **kwargs):
        """Pone «Elige una opción» en posición y mano hábil y las clases de Bootstrap en los campos."""
        super().__init__(*args, **kwargs)
        self.fields['position'].choices = with_placeholder(Player.POSITIONS)
        self.fields['skillfull_hand'].choices = with_placeholder(Player.HAND)
        for name, f in self.fields.items():
            f.widget.attrs["class"] = "form-control" if name == "photo" else "form-select"
        self.fields['photo'].widget = forms.FileInput(attrs=_photo_attrs(self.instance))

    def clean_photo(self):
        """Valida, reduce y pasa a WebP la foto antes de guardarla (core/images.py)."""
        return clean_photo_field(self)


class NewOwnPlayerForm(OwnPlayerForm):
    """Quien entra con una invitación y no está en la lista crea su jugador."""
    class Meta(OwnPlayerForm.Meta):
        fields = ['name', 'last_name', 'position', 'skillfull_hand', 'photo']

    def __init__(self, *args, club=None, person=None, **kwargs):
        """
        ``club`` es el club en el que se crea el jugador (para comprobar que no exista ya). ``person`` es la ficha que
        dice quién es la cuenta (``players.claim.person``): su nombre queda fijo y su posición y su mano, ya puestas.
        """
        self.club = club
        if person is not None:
            kwargs["initial"] = {**{f: getattr(person, f) for f in ("name", "last_name", "position", "skillfull_hand")},
                                 **(kwargs.get("initial") or {})}
        super().__init__(*args, **kwargs)
        for name in ('name', 'last_name'):
            self.fields[name].widget.attrs["class"] = "form-control"
            self.fields[name].disabled = person is not None
        player_name(self, 'name', 'last_name')

    def clean(self):
        """
        No se puede crear un jugador que ya existe en el club (mismo nombre y apellidos, sin
        distinguir mayúsculas, tildes ni signos): hay que elegirlo en la lista.
        """
        cleaned = super().clean()
        name, last_name = cleaned.get('name'), cleaned.get('last_name')
        if name and last_name:
            full = f"{name} {last_name}"
            if any(same_name(full, f"{p.name} {p.last_name}") for p in Player.objects.filter(club=self.club)):
                raise forms.ValidationError(
                    _("Ya existe un jugador con ese nombre en el club. Búscalo en la lista y pulsa «Soy yo».")
                )
        return cleaned


class SnpAccountForm(forms.Form):
    """
    Cuenta SNP del capitán. La contraseña solo es obligatoria si todavía no hay una guardada.
    No se pide el equipo: si la cuenta tiene varios, se lee el que se llama como el del club.
    """
    username = forms.CharField(label=_("Usuario o correo de SNP"), max_length=150)
    password = forms.CharField(
        label=_("Contraseña de SNP"), required=False, widget=forms.PasswordInput(render_value=False),
        help_text=_("Se guarda cifrada. Déjala vacía para mantener la actual."),
    )

    def __init__(self, *args, has_password=False, **kwargs):
        """``has_password`` indica si ya hay una contraseña guardada (entonces puede dejarse vacía)."""
        super().__init__(*args, **kwargs)
        self.has_password = has_password
        for f in self.fields.values():
            f.widget.attrs["class"] = "form-control"
        self.fields["username"].widget.attrs["autocomplete"] = "off"
        self.fields["password"].widget.attrs["autocomplete"] = "new-password"
        if not has_password:
            self.fields["password"].help_text = _("Se guarda cifrada.")

    def clean_password(self):
        """Obligatoria solo si no hay una guardada; vacía significa mantener la actual."""
        password = self.cleaned_data["password"]
        if not password and not self.has_password:
            raise forms.ValidationError(_("Escribe la contraseña de SNP."))
        return password
