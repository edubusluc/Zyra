"""Señales de Amigos, para que otras apps reaccionen sin que Amigos las conozca."""
from django.dispatch import Signal

# La persona ``user`` ha apuntado o aceptado ``match`` en la web; ``data`` es el formulario enviado. La recibe Rendimiento, que une al
# partido la grabación que haya elegido. Quien envía la señal no sabe si había una.
match_answered = Signal()

# ``user`` ha dicho que ``old``, que apuntó, es el mismo partido que ``new``, con el que se queda. Se envía antes de quitarle ``old``.
match_replaced = Signal()
