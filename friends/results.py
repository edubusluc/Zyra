"""
Resultado de un partido apuntado por una persona (un entrenamiento o un partido con amigos), con las reglas de ``match.scoring``: al mejor de tres sets. A diferencia de un enfrentamiento puede
quedarse en uno o en 1-1, porque se acabó la hora de pista, pero cada set apuntado está terminado.
"""
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from match import scoring

MAX_SETS = 3


def clean_sets(pairs):
    """
    Comprueba los sets ``(propios, rivales)`` escritos en orden (``None`` donde no hay nada) y devuelve la lista ``[[a, b]]`` de los
    jugados. Lanza ``ValidationError`` con el primer problema.
    """
    pairs = list(pairs)
    last = max((i for i, pair in enumerate(pairs) if any(v is not None for v in pair)), default=-1)
    played = pairs[:last + 1]
    if len(played) > MAX_SETS:
        raise ValidationError(_("Un partido tiene tres sets como mucho."))
    for n, (own, rival) in enumerate(played, 1):
        if own is None or rival is None:
            raise ValidationError(_("Set %(n)s: falta el resultado.") % {"n": n})
        if not scoring.is_valid_set(own, rival) and not (n == MAX_SETS and scoring.is_valid_super_tiebreak(own, rival)):
            raise ValidationError(_("Set %(n)s: %(score)s no es un resultado válido. %(rule)s")
                                  % {"n": n, "score": f"{own}-{rival}", "rule": scoring.SET_RULE})
    if len(played) == MAX_SETS and scoring.set_winner(*played[0]) == scoring.set_winner(*played[1]):
        raise ValidationError(_("Set 3: no se juega si la misma pareja ha ganado los dos primeros sets. Déjalo vacío."))
    return [list(pair) for pair in played]


def sets_won(scores):
    """True, False o None (empate o sin sets) según quién ganó más sets."""
    own, rival = sum(a > b for a, b in scores), sum(b > a for a, b in scores)
    return None if own == rival else own > rival
