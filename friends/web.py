"""Lo común de las vistas web de Amigos: quién puede entrar, a dónde se vuelve y cómo se dicen los errores."""
from functools import wraps
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from api.errors import ApiError

from . import people, switch


def safe_next(value):
    """La dirección a la que volver si es una página de Amigos; si no, cadena vacía."""
    inside = value.startswith(reverse("friends")) and url_has_allowed_host_and_scheme(value, allowed_hosts=None)
    return value if inside else ""


def go_back(request, fallback="friends", *args):
    """Vuelve a la página de Amigos desde la que se envió el formulario (``next``) o, si no la dice, a ``fallback``."""
    return redirect(safe_next(request.POST.get("next", "")) or reverse(fallback, args=args))


def _answer(request, view, args, kwargs, needs_profile):
    """La respuesta de la vista; lo que no se ha podido hacer se dice en un aviso y lo que no se puede ver es un 404."""
    if needs_profile and request.profile is None:
        target = request.get_full_path() if request.method == "GET" else reverse("friends")
        return redirect(f"{reverse('friends_start')}?{urlencode({'next': target})}")
    try:
        return view(request, *args, **kwargs)
    except ApiError as error:
        if error.status == 404:
            raise Http404 from error
        messages.error(request, error.detail)
        return go_back(request)


def friends_view(view=None, *, needs_profile=True):
    """
    Vista de Amigos: con sesión iniciada, 404 si está apagado y, sin perfil, lleva antes a elegir si es público o privado. Deja las
    relaciones de la cuenta en ``request.circle`` y su perfil en ``request.profile``. Nada se guarda en cachés: dejar de seguir,
    bloquear o hacerse privado corta el acceso en ese momento.
    """
    if view is None:
        return lambda function: friends_view(function, needs_profile=needs_profile)

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        """Comprueba el interruptor y el perfil y marca la respuesta como privada."""
        if not switch.is_enabled():
            raise Http404
        request.profile, request.circle = people.profile_of(request.user), people.Circle(request.user)
        response = _answer(request, view, args, kwargs, needs_profile)
        response["Cache-Control"] = "no-store, private"
        return response
    return login_required(wrapper)
