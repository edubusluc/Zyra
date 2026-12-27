"""Formularios de la web de Rendimiento."""
from django import forms
from django.utils.translation import gettext_lazy as _

from friends.forms import SetsMixin

from . import queries


class TrainingForm(SetsMixin, forms.Form):
    """Un entrenamiento: con quién, contra qué dos y el resultado, todo opcional. Los sets llegan en ``own_1``, ``rival_1``…"""
    partner = forms.CharField(label=_("Tu pareja"), max_length=100, required=False)
    rival_a = forms.CharField(label=_("Rival 1"), max_length=100, required=False)
    rival_b = forms.CharField(label=_("Rival 2"), max_length=100, required=False)

    def __init__(self, *args, sets=(), **kwargs):
        """Prepara las filas de sets: las recibidas o las guardadas (``sets``)."""
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({"autocomplete": "off", "data-suggest-names": "known-names"})
        self.prepare_sets(sets)

    def clean(self):
        """Los sets, con las reglas del pádel, y los rivales en una lista sin huecos."""
        data = super().clean()
        data["sets"] = self.clean_set_rows()
        data["rivals"] = [name for name in (data.get("rival_a"), data.get("rival_b")) if name]
        return data


class MaxPulseForm(forms.Form):
    """Pulso máximo de la persona; vacío lo quita."""
    max_pulse = forms.IntegerField(label=_("Pulso máximo"), required=False, min_value=queries.MAX_PULSE_RANGE[0],
                                   max_value=queries.MAX_PULSE_RANGE[1])
