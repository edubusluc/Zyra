"""Formulario de alta y edición de equipos."""
from django import forms
from django.utils.translation import gettext as _
from core.images import clean_photo_field
from core.similarity import same_name
from core.validators import plain_text
from .models import Team, divisions_for

GROUP_FIELDS = ('gender', 'country', 'division')


def default_time_field():
    """
    Campo opcional «Hora habitual de juego» (24 h, HH:MM) del equipo propio. Lo comparten el alta del
    club y la edición del equipo; el JS ``static/js/time-24h.js`` da formato a lo que se escribe.
    """
    return forms.TimeField(
        label=_("Hora habitual de juego (opcional)"), required=False, input_formats=['%H:%M'],
        error_messages={"invalid": _("Hora no válida. Usa el formato HH:MM.")},
        help_text=_("Se propondrá al crear tus enfrentamientos como local; podrás cambiarla en cada uno."),
        widget=forms.TimeInput(format='%H:%M', attrs={
            'type': 'text', 'inputmode': 'numeric', 'placeholder': '20:30', 'maxlength': 5, 'autocomplete': 'off',
            'class': 'form-control', 'pattern': '([01][0-9]|2[0-3]):[0-5][0-9]', 'data-time-24h': '',
            'title': _('Hora en formato 24 h, por ejemplo 20:30')}))


class Teamform (forms.ModelForm):
    """
    Alta y edición de un equipo. Categoría, nacionalidad y división son obligatorias, y el
    nombre no puede repetirse en la misma división del club. Un equipo nuevo del grupo
    las copia del equipo propio (no se piden en el formulario).
    """
    class Meta:
        model = Team
        fields = ['name', 'gender', 'country', 'division', 'location', 'photo', 'in_group', 'default_time']

    def __init__(self, *args, club=None, **kwargs):
        """
        ``club`` es el club activo. Un equipo nuevo se propone en el grupo y con la categoría,
        nacionalidad y división del equipo propio. ``group_fields`` son las que se copian del
        equipo propio si el equipo nuevo es del grupo (las que este tiene rellenas).
        """
        self.club = club
        self.exact_matches = []  # homónimos fuera del grupo (se rellena en clean)
        super().__init__(*args, **kwargs)
        own = club.own_team if club else None
        self.own_team = own
        self.group_fields = [f for f in GROUP_FIELDS if own and getattr(own, f)] if self.instance.pk is None else []
        if self.instance.pk is None and not self.is_bound:
            # Un equipo nuevo suele ser un rival del grupo del club: se propone en el grupo y
            # con la categoría, nacionalidad y división del equipo propio (se pueden cambiar).
            self.initial.setdefault('in_group', True)
            if own:
                for name in ('gender', 'country', 'division'):
                    if getattr(own, name):
                        self.initial.setdefault(name, getattr(own, name))
        plain_text(self, 'name', 'location')
        self.fields['name'].widget.attrs['placeholder'] = _("Ej.: Pádel Norte")
        self.fields['location'].widget.attrs['placeholder'] = _("Dirección del club")
        # La sede de un rival puede quedar vacía (los traídos de SNP llegan sin ella); la del equipo propio, no.
        if not self.instance.is_own:
            self.fields['location'].required = False
        # La hora habitual solo tiene sentido en el equipo propio (juega en casa); los rivales no la llevan.
        if self.instance.is_own:
            self.fields['default_time'] = default_time_field()
            self.fields['default_time'].widget.attrs['placeholder'] = '--:--'  # en grande, un ejemplo parecería la hora ya puesta
        else:
            del self.fields['default_time']
        # Obligatorios en el formulario aunque los equipos antiguos los tengan vacíos.
        for name in ('gender', 'country', 'division'):
            self.fields[name].required = True
            self.fields[name].choices = [("", _("Elige una opción"))] + list(Team._meta.get_field(name).choices)
        # Solo las divisiones de la competición del club (Future…Grand Slam en la SNP, 1.ª a 5.ª en LAPI).
        if club is not None:
            self.fields['division'].choices = [("", _("Elige una opción"))] + divisions_for(club.rules)
        # Ayuda con valores típicos (los tres se piden sin ejemplo en el alta del club y en el de rivales).
        self.fields['gender'].help_text = _("Masculino o Femenino, según la competición del equipo.")
        self.fields['country'].help_text = _("País del circuito en el que juega, por ejemplo España. Decide dónde se buscan sus jugadores en SNP.")
        self.fields['division'].help_text = _("Nivel en el que juega el equipo, por ejemplo Future o 500 en la SNP o 2.ª división en LAPI.")
        if self.is_bound and self._copies_from_own_team():
            for name in self.group_fields:
                self.fields[name].required = False

    def _copies_from_own_team(self):
        """True si es un equipo nuevo marcado «en tu grupo»: se copian los datos del equipo propio."""
        return bool(self.group_fields) and self.fields['in_group'].widget.value_from_datadict(self.data, self.files, self.add_prefix('in_group'))

    def clean_photo(self):
        """Valida, reduce y pasa a WebP la foto antes de guardarla (core/images.py)."""
        return clean_photo_field(self)

    def clean(self):
        """
        No puede haber dos equipos del club con el mismo nombre (sin distinguir mayúsculas,
        tildes ni signos) en la misma división. Los equipos antiguos sin división cuentan
        para todas. Los nombres solo parecidos se avisan (ver core/similarity.py). En un equipo
        nuevo del grupo, categoría, nacionalidad y división se toman del equipo propio.
        """
        cleaned = super().clean()
        if self._copies_from_own_team():
            # Los equipos del grupo juegan en la misma categoría, país y división que el propio.
            for field in self.group_fields:
                cleaned[field] = getattr(self.own_team, field)
                setattr(self.instance, field, cleaned[field])
                self.errors.pop(field, None)
        if self.instance.is_own:
            cleaned['in_group'] = True  # el equipo propio nunca sale del grupo
        name, division = cleaned.get('name'), cleaned.get('division')
        if name and division:
            others = Team.objects.filter(club=self.club, division__in=[division, ""]).exclude(pk=self.instance.pk)
            same = [t for t in others if same_name(name, t.name)]
            # En un alta, un homónimo dado de baja del grupo no es error: el formulario avisa y ofrece
            # darlo de alta de nuevo (``exact_matches``). Cualquier otro homónimo sí bloquea.
            self.exact_matches = [t for t in same if not t.in_group] if self.instance.pk is None else []
            if len(self.exact_matches) != len(same):
                self.add_error('name', _("Ya existe un equipo con ese nombre en esa división en tu club."))
        return cleaned
