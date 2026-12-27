"""Formularios de la web de Rendimiento."""
from django import forms
from django.utils.translation import gettext_lazy as _

from friends import results

from . import queries


class TrainingForm(forms.Form):
    """Un entrenamiento: con quién, contra qué dos y el resultado, todo opcional. Los sets llegan en ``own_1``, ``rival_1``…"""
    partner = forms.CharField(label=_("Tu pareja"), max_length=100, required=False)
    rival_a = forms.CharField(label=_("Rival 1"), max_length=100, required=False)
    rival_b = forms.CharField(label=_("Rival 2"), max_length=100, required=False)

    def __init__(self, *args, sets=(), **kwargs):
        """Prepara las filas de sets: las recibidas o las guardadas (``sets``)."""
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({"autocomplete": "off", "data-suggest-names": "known-names"})
        numbers = range(1, results.MAX_SETS + 1)
        if self.is_bound:
            pairs = [(self.data.get(f"own_{n}", "").strip(), self.data.get(f"rival_{n}", "").strip()) for n in numbers]
        else:
            pairs = [(str(own), str(rival)) for own, rival in sets][:results.MAX_SETS]
        pairs += [("", "")] * (results.MAX_SETS - len(pairs))
        self.set_rows = [{"n": n, "own": own, "rival": rival} for n, (own, rival) in zip(numbers, pairs)]

    def clean(self):
        """Los sets, con las reglas del pádel, y los rivales en una lista sin huecos."""
        data = super().clean()
        values = [(row["own"], row["rival"]) for row in self.set_rows]
        if any(v and not (v.isascii() and v.isdigit() and len(v) <= 2) for pair in values for v in pair):
            raise forms.ValidationError(_("Escribe los juegos de cada set con números."))
        data["sets"] = results.clean_sets([tuple(int(v) if v else None for v in pair) for pair in values])
        data["rivals"] = [name for name in (data.get("rival_a"), data.get("rival_b")) if name]
        return data


class MaxPulseForm(forms.Form):
    """Pulso máximo de la persona; vacío lo quita."""
    max_pulse = forms.IntegerField(label=_("Pulso máximo"), required=False, min_value=queries.MAX_PULSE_RANGE[0],
                                   max_value=queries.MAX_PULSE_RANGE[1])
