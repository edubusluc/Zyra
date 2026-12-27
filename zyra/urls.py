"""
Mapa de URLs del proyecto.

- ADMIN_URL: Django admin (solo superusuarios).
- backoffice/: back-office del personal de Zyra (app backoffice).
- "" (raíz): portada (core.views.home), robots.txt, sitemap.xml, guías públicas (guia/, core.guides), páginas legales
  (privacidad/, terminos/, cookies/) y healthz/ (monitor de caídas).
- players/: jugadores (app players).
- match/: partidos (app match).
- data_analyse/: estadísticas (app data_analyse).
- team/: equipos (app team).
- callLog/: registro de convocatorias (app callLog).
- penalty/: sanciones (app penalty).
- rendimiento/: datos del reloj de la cuenta (app performance); 404 con el interruptor apagado.
- amigos/: perfiles, seguidores y partidos compartidos (app friends); 404 con el interruptor apagado.
- api/v1/: API JSON de la app iOS, con tokens de dispositivo y sin sesión (app api).
- app/: canje del ticket de un solo uso con el que la app abre la web (app api, api/web_urls.py).
- core/: inicio de sesión, alta de club, miembros e invitaciones (app core).
- accounts/: cuentas de django-allauth (inicio de sesión con Google, contraseñas...); solo las rutas aprobadas de core/allauth_urls.py.
- i18n/ y jsi18n/: selector de idioma y traducciones para el JavaScript.

En local también sirve las fotos subidas (MEDIA_URL). Registra el conversor ``<pid:...>``
y las vistas de error 403 y 404.
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include, register_converter
from django.views.i18n import JavaScriptCatalog

from core import apple_web
from core.public_id import PublicIdConverter

from django.contrib.sitemaps.views import sitemap

from core.guides import callup_template_pdf, guide_detail, guide_index, TEMPLATE_PDF
from core.sitemaps import GuidesSitemap, PublicPagesSitemap
from api.views_invitations import apple_app_site_association
from core.views import error_403_view, error_404_view, healthz, home, bing_site_auth, favicon_ico, legal_page, robots_txt

# <pid:...>: identificador público de un objeto (core/public_id.py). Se registra antes de
# cargar las URLs de cada aplicación, que lo usan.
register_converter(PublicIdConverter, "pid")

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path('backoffice/', include('backoffice.urls')),
    path("", home, name="home"),
    # Páginas públicas para buscadores y obligaciones legales.
    path(".well-known/apple-app-site-association", apple_app_site_association, name="apple_app_site_association"),
    path("robots.txt", robots_txt, name="robots_txt"),
    path("favicon.ico", favicon_ico, name="favicon_ico"),
    path("BingSiteAuth.xml", bing_site_auth, name="bing_site_auth"),
    path("sitemap.xml", sitemap, {"sitemaps": {"public": PublicPagesSitemap, "guides": GuidesSitemap}}, name="sitemap"),
    path("privacidad/", legal_page, {"template": "legal/privacy.html"}, name="privacy"),
    path("terminos/", legal_page, {"template": "legal/terms.html"}, name="terms"),
    path("cookies/", legal_page, {"template": "legal/cookies.html"}, name="cookies"),
    # Guías públicas para capitanes (SEO) y la plantilla de convocatoria en PDF.
    path("guia/", guide_index, name="guide_index"),
    path(f"guia/{TEMPLATE_PDF}", callup_template_pdf, name="callup_template_pdf"),
    path("guia/<slug:slug>/", guide_detail, name="guide_detail"),
    # Para el servicio que avisa si la web se cae.
    path("healthz/", healthz, name="healthz"),
    path('players/', include('players.urls')),
    path('match/', include('match.urls')),
    path('data_analyse/',include('data_analyse.urls')),
    path('team/',include('team.urls')),
    path('callLog/',include('callLog.urls')),
    path('penalty/',include('penalty.urls')),
    path('rendimiento/', include('performance.urls')),
    path('amigos/', include('friends.urls')),
    path('api/v1/', include('api.urls')),
    path('app/', include('api.web_urls')),
    path('core/', include('core.urls')),
    # Continuar con Apple en la web (vuelta de Apple con form_post, «¿Ya tienes cuenta?» y vincular); antes que allauth.
    path('accounts/apple/login/', apple_web.start, name='apple_login'),
    path('accounts/apple/login/callback/', apple_web.callback, name='apple_callback'),
    path('accounts/apple/choice/', apple_web.choice, name='apple_choice'),
    path('accounts/apple/link/', apple_web.link, name='apple_link'),
    path('accounts/', include('core.allauth_urls')),
    # Selector de idioma (vista set_language) y traducciones de los textos de static/js.
    path('i18n/', include('django.conf.urls.i18n')),
    path('jsi18n/', JavaScriptCatalog.as_view(), name='javascript-catalog'),
]

# Fotos subidas (MEDIA_URL): en local las sirve Django; en producción, el servidor web.
# static() no añade nada si DEBUG está desactivado.
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler403 = error_403_view
handler404 = error_404_view
