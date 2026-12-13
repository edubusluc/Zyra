"""
Continuar con Apple en la web (``/accounts/apple/…``). Apple vuelve con un ``POST`` de otro sitio (``response_mode=form_post``),
y la cookie de sesión de Django (``SameSite=Lax``) no viaja en ese ``POST``, así que el ``state`` va firmado con el ``nonce`` y
una marca que también se guarda en una cookie propia (``SameSite=None; Secure``): sin esa cookie la vuelta se rechaza.

Mismas reglas que ``/api/v1/auth/apple``: la identidad ya enlazada entra; una cuenta con el mismo email verificado y
confirmado se enlaza sola; si no hay ninguna, no se crea nada: la página «¿Ya tienes cuenta en Zyra?» pregunta y el código de
un solo uso (``api.apple_link_code``) espera en la sesión. «Sí» pide iniciar sesión y enlaza; «No» crea la cuenta sin contraseña.
"""
import hashlib
import hmac
import json
import secrets
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from api import access, apple, apple_accounts, apple_link_code, apple_tokens
from api.errors import ApiError
from backoffice import logins, signup

from . import ratelimit

AUTHORIZE_URL = "https://appleid.apple.com/auth/authorize"
STATE_SALT = "core.apple-web-state"
STATE_COOKIE = "zyra_apple_state"
STATE_MAX_AGE = 10 * 60
SESSION_KEY = "apple_link_code"
CHOICE_TEMPLATE = "apple_choice.html"
LOGIN_BACKEND = "django.contrib.auth.backends.ModelBackend"
REGISTER_LIMIT = 10
REGISTER_WINDOW = 3600


def enabled():
    """True si la web puede ofrecer «Continuar con Apple» (hay ``APPLE_WEB_CLIENT_ID``, el Services ID, y Apple está activo)."""
    return bool(settings.APPLE_WEB_CLIENT_ID) and apple.enabled()


def _failed(request, text=None):
    """Vuelta al inicio de sesión con un aviso (Apple canceló, el ``state`` no cuadra, la identidad no es válida…)."""
    messages.error(request, text or _("No se pudo iniciar sesión con Apple. Inténtalo de nuevo."))
    return redirect("login")


def _safe_next(request, value):
    """``next`` solo si apunta a esta misma web."""
    if value and url_has_allowed_host_and_scheme(value, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return value
    return settings.LOGIN_REDIRECT_URL


@require_POST
def start(request):
    """Manda a Apple (``/auth/authorize``) con un ``state`` firmado; guarda su marca en una cookie propia."""
    if not enabled():
        raise Http404
    raw_nonce, browser = secrets.token_urlsafe(24), secrets.token_urlsafe(16)
    state = signing.dumps({"n": raw_nonce, "b": browser, "next": _safe_next(request, request.POST.get("next"))}, salt=STATE_SALT)
    query = urlencode({
        "response_type": "code id_token", "response_mode": "form_post", "client_id": settings.APPLE_WEB_CLIENT_ID,
        "redirect_uri": request.build_absolute_uri(reverse("apple_callback")), "scope": "name email", "state": state,
        # Apple copia este valor en el token; ``verify_identity_token`` espera el SHA-256 del valor en claro.
        "nonce": hashlib.sha256(raw_nonce.encode()).hexdigest(),
    })
    response = redirect(f"{AUTHORIZE_URL}?{query}")
    secure = request.is_secure()
    response.set_cookie(STATE_COOKIE, browser, max_age=STATE_MAX_AGE, httponly=True, secure=secure,
                        samesite="None" if secure else "Lax")
    return response


def _names(request):
    """Nombre y apellidos que Apple da solo la primera vez (campo ``user``, un JSON)."""
    try:
        name = json.loads(request.POST.get("user") or "{}").get("name") or {}
        return str(name.get("firstName") or "").strip()[:150], str(name.get("lastName") or "").strip()[:150]
    except (ValueError, AttributeError):
        return "", ""


# Apple vuelve con un POST de otro sitio (``response_mode=form_post``), que no puede llevar el token CSRF de Django. La protección
# equivalente es el ``state`` firmado más la cookie propia del navegador que inició el acceso (se comprueban antes de nada).
@csrf_exempt  # NOSONAR: exención necesaria y compensada con ``state`` firmado y cookie ligada al navegador
@require_POST
def callback(request):
    """Vuelta de Apple (``form_post``): comprueba ``state`` y token y entra, enlaza o pregunta «¿Ya tienes cuenta?»."""
    if not enabled():
        raise Http404
    if request.POST.get("error"):
        return redirect("login")  # la persona canceló en la hoja de Apple
    try:
        payload = signing.loads(request.POST.get("state", ""), salt=STATE_SALT, max_age=STATE_MAX_AGE)
    except signing.BadSignature:
        return _failed(request)
    if not hmac.compare_digest(str(payload.get("b", "")), request.COOKIES.get(STATE_COOKIE, "")):
        return _failed(request)
    code = request.POST.get("code", "")
    try:
        claims = apple.verify_identity_token(request.POST.get("id_token", ""), payload["n"])
    except apple.AppleTokenError:
        return _failed(request)
    except apple.AppleUnavailable:
        return _failed(request, _("Apple no responde. Inténtalo de nuevo en un momento."))
    first_name, last_name = _names(request)
    with logins.tracking(signup.APPLE):
        try:
            user = apple_accounts.resolve_user(claims)
        except apple_accounts.NoAccountYet:
            request.session[SESSION_KEY] = apple_link_code.issue(claims, first_name, last_name, apple_tokens.exchange(claims, code))
            return redirect("apple_choice")
        except ApiError as error:
            return _failed(request, str(error.detail))
        apple_tokens.remember(user, claims, code)
        login(request, user, backend=LOGIN_BACKEND)
    response = redirect(_safe_next(request, payload.get("next")))
    response.delete_cookie(STATE_COOKIE, samesite="None" if request.is_secure() else "Lax")
    return response


def _pending(request):
    """Datos del código de un primer acceso guardado en la sesión, o None si no hay o caducó."""
    code = request.session.get(SESSION_KEY)
    if not code:
        return None
    try:
        return apple_link_code.read(code)
    except ApiError:
        request.session.pop(SESSION_KEY, None)
        return None


@require_http_methods(["GET", "POST"])
def choice(request):
    """
    «¿Ya tienes cuenta en Zyra?». GET enseña las dos opciones; POST («No, crear una cuenta nueva») crea la cuenta sin
    contraseña con el email verificado por Apple y entra. Pide el nombre si Apple no lo dio.
    """
    if not enabled():
        raise Http404
    pending = _pending(request)
    if pending is None:
        return _failed(request, _("El acceso con Apple caducó. Vuelve a empezar."))
    claims, first_name, last_name, encrypted = pending
    needs_name = not (first_name or last_name)
    context = {"needs_name": needs_name, "link_url": f"{reverse('login')}?next={reverse('apple_link')}"}
    if request.method == "GET":
        return render(request, CHOICE_TEMPLATE, context)
    first_name = request.POST.get("first_name", "").strip()[:150] or first_name
    last_name = request.POST.get("last_name", "").strip()[:150] or last_name
    if not (first_name or last_name):
        context["error"] = _("Dinos cómo te llamas.")
        return render(request, CHOICE_TEMPLATE, context, status=400)
    if ratelimit.too_many(request, "register-account", REGISTER_LIMIT, REGISTER_WINDOW):
        context["error"] = _("Demasiados intentos. Inténtalo más tarde.")
        return render(request, CHOICE_TEMPLATE, context, status=429)
    with logins.tracking(signup.APPLE):
        try:
            user = apple_accounts.create_account(claims, first_name, last_name)
        except ApiError as error:
            request.session.pop(SESSION_KEY, None)
            return _failed(request, str(error.detail))
        apple_tokens.store(user, claims, encrypted)
        request.session.pop(SESSION_KEY, None)
        login(request, user, backend=LOGIN_BACKEND)
    return redirect(settings.LOGIN_REDIRECT_URL)


@login_required
@require_GET
def link(request):
    """«Sí, entrar con mi cuenta»: ya con sesión, enlaza el Apple ID guardado (mismas reglas que vincular desde el perfil)."""
    pending = _pending(request)
    if pending is None:
        messages.error(request, _("El acceso con Apple caducó. Vuelve a empezar."))
        return redirect("my_profile")
    claims, _first, _last, encrypted = pending
    try:
        access.link_apple(request.user, claims)
    except ApiError as error:
        messages.error(request, str(error.detail))
    else:
        apple_tokens.store(request.user, claims, encrypted)
        messages.success(request, _("Apple vinculado. La próxima vez podrás entrar solo con Apple."))
    request.session.pop(SESSION_KEY, None)
    return redirect("my_profile")
