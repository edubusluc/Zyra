"""
Posicionamiento en buscadores (SEO) de las páginas públicas.

- Idioma en la URL: ``?lang=en`` sirve la versión en inglés de una página con una URL
  propia que los buscadores pueden rastrear (no guardan cookies). La versión en español
  es la URL sin parámetro.
- URLs alternativas por idioma para ``<link rel="alternate" hreflang>`` y el sitemap.
- Datos estructurados (JSON-LD de schema.org) de la portada.
"""
import json

from django.conf import settings
from django.templatetags.static import static
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _

# Como en json_script de Django: <, > y & como \uXXXX para que el JSON no pueda cerrar el
# <script> ni abrir otra etiqueta, aunque un texto traducido los lleve.
JSON_SCRIPT_ESCAPES = {ord("<"): "\\u003C", ord(">"): "\\u003E", ord("&"): "\\u0026"}

LANG_PARAM = "lang"


def url_language(request):
    """
    Idioma pedido en la URL (``?lang=en``) si es uno de LANGUAGES; si no, None. Devuelve el
    código de LANGUAGES, nunca el texto de la petición (va a una cabecera Set-Cookie).
    """
    requested = request.GET.get(LANG_PARAM)
    return next((code for code, _name in settings.LANGUAGES if code == requested), None)


def site_base(request):
    """SITE_URL o, si no está definida (en local), el esquema y dominio de la petición."""
    return settings.SITE_URL or f"{request.scheme}://{request.get_host()}"


def language_url(path, language):
    """Ruta de una página en un idioma: sin parámetro en español, con ``?lang=`` en el resto."""
    if language == settings.LANGUAGE_CODE:
        return path
    return f"{path}?{LANG_PARAM}={language}"


def alternate_urls(request):
    """Lista (código de idioma, URL absoluta) de la página actual en cada idioma."""
    page = site_base(request) + request.path
    return [(code, language_url(page, code)) for code, _name in settings.LANGUAGES]


def path_without_language(request):
    """Ruta actual con su query string pero sin ``?lang=``: destino del selector de idioma."""
    query = request.GET.copy()
    query.pop(LANG_PARAM, None)
    return request.path + (f"?{query.urlencode()}" if query else "")


def landing_faq():
    """Preguntas frecuentes de la portada (se muestran y van también en el JSON-LD)."""
    return [
        (
            _("¿Qué es Zyra?"),
            _("Zyra es una aplicación web para gestionar equipos de pádel que juegan ligas por equipos, como las SNP (Series Nacionales de Pádel): jugadores, convocatorias, parejas, resultados y estadísticas en un solo sitio."),
        ),
        (
            _("¿Cuánto cuesta?"),
            _("Registrar un club y usar Zyra es gratis."),
        ),
        (
            _("¿Quién puede ver los datos de mi equipo?"),
            _("Solo los miembros de tu club. El capitán invita al resto de jugadores con un enlace y nadie de fuera del club puede ver sus jugadores, partidos ni estadísticas."),
        ),
        (
            _("¿Sirve para la liga SNP?"),
            _("Sí. Zyra está pensada para equipos de ligas de pádel por equipos y puede traer los puntos SNP de tus jugadores para ordenar las parejas. Zyra es un proyecto independiente y no está afiliado a las SNP."),
        ),
        (
            _("¿Necesito instalar algo?"),
            _("No. Zyra funciona en el navegador del móvil y del ordenador, en español y en inglés. En iPhone tienes además la app, también gratis."),
        ),
    ]


def landing_structured_data(request):
    """
    JSON-LD de la portada: la organización, el sitio web, la aplicación (gratis, en la web)
    y las preguntas frecuentes. Devuelve la etiqueta ``<script type="application/ld+json">``
    completa (como json_script de Django, que solo genera ``application/json``).
    """
    base = site_base(request)
    home = base + "/"
    languages = [code for code, _name in settings.LANGUAGES]
    description = _("Aplicación web para capitanes de equipos de pádel: convocatorias, parejas, resultados y estadísticas de cada jugador y pareja.")
    data = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": home + "#organization",
                "name": "Zyra",
                "url": home,
                "logo": base + static("zyra/icon-512.png"),
                "email": settings.CONTACT_EMAIL,
            },
            {
                "@type": "WebSite",
                "@id": home + "#website",
                "name": "Zyra",
                "url": home,
                "inLanguage": languages,
                "publisher": {"@id": home + "#organization"},
            },
            {
                "@type": "WebApplication",
                "@id": home + "#app",
                "name": "Zyra",
                "url": home,
                "description": description,
                "applicationCategory": "SportsApplication",
                "operatingSystem": "Web",
                "inLanguage": languages,
                "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"},
                "featureList": [
                    _("Convocatorias con informe en PDF por email"),
                    _("Parejas y resultados de cada set"),
                    _("Estadísticas por jugador, pareja y temporada"),
                    _("Puntos SNP de los jugadores"),
                ],
                "publisher": {"@id": home + "#organization"},
            },
            {
                "@type": "FAQPage",
                "@id": home + "#faq",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": question,
                        "acceptedAnswer": {"@type": "Answer", "text": answer},
                    }
                    for question, answer in landing_faq()
                ],
            },
        ],
    }
    if not settings.CONTACT_EMAIL:
        del data["@graph"][0]["email"]
    text = json.dumps(data, ensure_ascii=False).translate(JSON_SCRIPT_ESCAPES)
    # El JSON ya va escapado: marcarlo como seguro solo evita que se convierta en &quot;...
    return format_html('<script type="application/ld+json">{}</script>', mark_safe(text))


def guide_structured_data(request, guide, language):
    """
    JSON-LD de una guía: el artículo (autor y editor Zyra, fechas, idioma) y sus migas de pan
    (Inicio › Guías › guía). Devuelve la etiqueta ``<script type="application/ld+json">`` completa.
    """
    from django.urls import reverse

    base = site_base(request)
    home = base + "/"
    index_url = base + reverse("guide_index")
    url = base + reverse("guide_detail", args=[guide.slug])
    data = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Article",
                "@id": url + "#article",
                "headline": guide.title_for(language),
                "description": guide.description_for(language),
                "inLanguage": language,
                "datePublished": guide.published.isoformat(),
                "dateModified": guide.updated.isoformat(),
                "mainEntityOfPage": url,
                "image": base + static("zyra/og-image-v2.png"),
                "author": {"@type": "Organization", "name": "Zyra", "url": home},
                "publisher": {"@type": "Organization", "@id": home + "#organization", "name": "Zyra", "url": home,
                              "logo": {"@type": "ImageObject", "url": base + static("zyra/icon-512.png")}},
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Zyra", "item": home},
                    {"@type": "ListItem", "position": 2, "name": _("Guías"), "item": index_url},
                    {"@type": "ListItem", "position": 3, "name": guide.title_for(language), "item": url},
                ],
            },
        ],
    }
    text = json.dumps(data, ensure_ascii=False).translate(JSON_SCRIPT_ESCAPES)
    return format_html('<script type="application/ld+json">{}</script>', mark_safe(text))
