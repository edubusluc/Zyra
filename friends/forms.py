"""Formularios de la web de Amigos y las casillas de los sets, que comparte con los entrenamientos de Rendimiento."""
from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.images import clean_photo_field

from . import results
from .models import OTHER_SLOTS, FriendProfile


class SetsMixin:
    """Las casillas de los sets (``own_1``, ``rival_1``…, sin campo propio) de un formulario: se escriben y se validan igual en todos."""

    def prepare_sets(self, sets):
        """Deja en ``set_rows`` las filas que pinta ``includes/set_boxes.html``: lo recibido o, si no se ha enviado, ``sets``."""
        numbers = range(1, results.MAX_SETS + 1)
        if self.is_bound:
            pairs = [(self.data.get(f"own_{n}", "").strip(), self.data.get(f"rival_{n}", "").strip()) for n in numbers]
        else:
            pairs = [(str(own), str(rival)) for own, rival in sets][:results.MAX_SETS]
        pairs += [("", "")] * (results.MAX_SETS - len(pairs))
        self.set_rows = [{"n": n, "own": own, "rival": rival} for n, (own, rival) in zip(numbers, pairs)]

    def clean_set_rows(self):
        """Los sets escritos, con las reglas del pádel."""
        values = [(row["own"], row["rival"]) for row in self.set_rows]
        if any(v and not (v.isascii() and v.isdigit() and len(v) <= 2) for pair in values for v in pair):
            raise forms.ValidationError(_("Escribe los juegos de cada set con números."))
        return results.clean_sets([tuple(int(v) if v else None for v in pair) for pair in values])


class ResultForm(SetsMixin, forms.Form):
    """Solo el resultado: para proponer otro."""

    def __init__(self, *args, sets=(), **kwargs):
        """Prepara las casillas."""
        super().__init__(*args, **kwargs)
        self.prepare_sets(sets)

    def clean(self):
        """El resultado es obligatorio."""
        data = super().clean()
        data["sets"] = self.clean_set_rows()
        if not data["sets"]:
            raise forms.ValidationError(_("Escribe el resultado."))
        return data


class MatchForm(SetsMixin, forms.Form):
    """
    Un partido amistoso: día, hora y lugar, los otros tres puestos y el resultado. En cada puesto llega el identificador de una persona
    (``person_2``) o un nombre escrito (``name_2``); quién es cada uno lo resuelve la vista.
    """
    played_on = forms.DateField(label=_("Día"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "data-datepicker": ""}),
                                input_formats=["%Y-%m-%d"], error_messages={"required": _("Elige una fecha.")})
    start_time = forms.TimeField(label=_("Hora"), required=False, input_formats=["%H:%M"],
                                 widget=forms.TimeInput(format="%H:%M", attrs={
                                     "inputmode": "numeric", "maxlength": 5, "placeholder": "20:00", "autocomplete": "off", "data-time-24h": ""}),
                                 error_messages={"invalid": _("Hora no válida. Usa el formato HH:MM.")})
    place = forms.CharField(label=_("Lugar"), required=False, max_length=100, widget=forms.TextInput(attrs={"autocomplete": "off"}))
    name_2 = forms.CharField(label=_("Tu pareja"), required=False, max_length=100)
    name_3 = forms.CharField(label=_("Rival 1"), required=False, max_length=100)
    name_4 = forms.CharField(label=_("Rival 2"), required=False, max_length=100)

    def __init__(self, *args, sets=(), people=None, **kwargs):
        """
        ``people``: ``{puesto: identificador}`` de las personas ya puestas. La vista completa ``locked`` (puestos que ya no se pueden
        cambiar) y ``same`` (otro partido igual ese día).
        """
        super().__init__(*args, **kwargs)
        self.locked, self.same = (), None
        self.prepare_sets(sets)
        self.fields["played_on"].widget.attrs["max"] = timezone.localdate().isoformat()
        chosen = {slot: self.data.get(f"person_{slot}", "")[:40] for slot in OTHER_SLOTS} if self.is_bound else people or {}
        self.seats = []
        for slot in OTHER_SLOTS:
            self.fields[f"name_{slot}"].widget.attrs["autocomplete"] = "off"
            self.seats.append({"slot": slot, "field": self[f"name_{slot}"], "person": chosen.get(slot, "")})

    def clean(self):
        """Añade ``sets`` y ``people`` (``{puesto: identificador}``)."""
        data = super().clean()
        data["sets"] = self.clean_set_rows()
        data["people"] = {seat["slot"]: seat["person"] for seat in self.seats if seat["person"]}
        return data


class PhotoForm(forms.ModelForm):
    """La foto del perfil, con la misma validación que las de los jugadores."""

    class Meta:
        model = FriendProfile
        fields = ["photo"]

    def clean_photo(self):
        """Valida, reduce y pasa a WebP la foto antes de guardarla."""
        return clean_photo_field(self)
