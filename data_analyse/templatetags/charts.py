"""Etiqueta de plantilla de la barra común de los gráficos de Estadísticas."""
from django import template
from django.utils.html import format_html, format_html_join

register = template.Library()


@register.simple_tag
def split_bar(*parts):
    """
    Barra a todo el ancho repartida en tramos, con la cifra escrita en cada uno. Es la misma para sets, partidos,
    compañeros y convocatorias, y no cambia de aspecto con el número de casos.

    ``parts``: clase y cantidad alternadas (``{% split_bar 'is-w' 8 'is-l' 4 %}``); los tramos sin casos no salen.
    Es decorativa (``aria-hidden``): las cifras se dicen con texto a su lado. Vacía si no hay ningún caso.
    """
    pairs = [(css, int(n)) for css, n in zip(parts[::2], parts[1::2]) if n]
    if not pairs:
        return ''
    cells = format_html_join('', '<b class="{}" style="flex-grow: {}">{}</b>', ((css, str(n), str(n)) for css, n in pairs))
    return format_html('<span class="z-ch-split" aria-hidden="true">{}</span>', cells)


@register.simple_tag
def round_pips(played, minimum):
    """Una marca por jornada exigida para las fases finales, llenas las ya jugadas. Decorativa: el texto lo dice al lado."""
    marks = format_html_join('', '<i class="{}"></i>', (('is-on' if i < played else '',) for i in range(minimum)))
    return format_html('<span class="z-ch-pips" aria-hidden="true">{}</span>', marks)
