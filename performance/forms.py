"""Formularios de la web de Rendimiento."""
from django import forms
from django.utils.translation import gettext_lazy as _

from . import queries


class TrainingForm(forms.Form):
    """Un entrenamiento: con quién, contra quién y el resultado, todo opcional. Los sets llegan en ``own_1``, ``rival_1``…"""
    partner = forms.CharField(label=_("Con quién"), max_length=100, required=False)
    rivals = forms.CharField(label=_("Contra quién"), max_length=200, required=False)

    def __init__(self, *args, sets=(), **kwargs):
        """Prepara las filas de sets: las recibidas, las guardadas (``sets``) o una vacía."""
        super().__init__(*args, **kwargs)
        self.fields["partner"].widget.attrs["autocomplete"] = self.fields["rivals"].widget.attrs["autocomplete"] = "off"
        if self.is_bound:
            pairs = [(self.data.get(f"own_{n}", "").strip(), self.data.get(f"rival_{n}", "").strip())
                     for n in range(1, queries.MAX_SETS + 1)]
        else:
            pairs = [(str(own), str(rival)) for own, rival in sets]
        used = max((n for n, pair in enumerate(pairs, 1) if any(pair)), default=0)
        pairs = pairs + [("", "")] * (queries.MAX_SETS - len(pairs))
        # Sin JavaScript se ven todas las filas; con él, las que se usan y «Añadir set».
        self.set_rows = [{"n": n, "own": own, "rival": rival, "shown": n <= max(1, used)} for n, (own, rival) in enumerate(pairs, 1)]

    def clean(self):
        """Los sets escritos, en orden; un set a medias o fuera de rango es un error."""
        data, sets = super().clean(), []
        for row in self.set_rows:
            values = (row["own"], row["rival"])
            if not any(values):
                continue
            if not all(v.isascii() and v.isdigit() and int(v) <= queries.MAX_GAMES for v in values):
                raise forms.ValidationError(_("Revisa el set %(n)s: escribe los juegos de las dos parejas.") % {"n": row["n"]})
            sets.append([int(v) for v in values])
        data["sets"] = sets
        return data


class MaxPulseForm(forms.Form):
    """Pulso máximo de la persona; vacío lo quita."""
    max_pulse = forms.IntegerField(label=_("Pulso máximo"), required=False, min_value=queries.MAX_PULSE_RANGE[0],
                                   max_value=queries.MAX_PULSE_RANGE[1])
