"""Versión de la app y de iOS que la app anuncia en su User-Agent (``ZyraApp/1.2 (build 34; iOS 17.6; iPhone)``)."""
import re

# «ZyraApp/<versión>» al principio; el resto es opcional y se lee con tolerancia (los User-Agent antiguos, como
# ``ZyraApp/1.0``, solo traen la versión).
_VERSION = re.compile(r"^ZyraApp/(?P<version>[0-9A-Za-z.+_-]{1,32})")
_BUILD = re.compile(r"\bbuild[ :=]*(?P<build>[0-9A-Za-z.]{1,12})", re.IGNORECASE)
_OS = re.compile(r"\biOS[ /]*(?P<os>[0-9]+(?:\.[0-9]+){0,2})")


def parse_user_agent(user_agent):
    """
    ``{"app_version", "app_build", "os_version"}`` (vacíos si no constan) o ``None`` si no es el User-Agent de la
    app. Solo se leen tres datos genéricos: nunca modelo exacto ni identificadores del dispositivo.
    """
    match = _VERSION.match(user_agent or "")
    if not match:
        return None
    rest = user_agent[match.end():]
    build, os_version = _BUILD.search(rest), _OS.search(rest)
    return {
        "app_version": match["version"],
        "app_build": build["build"] if build else "",
        "os_version": os_version["os"] if os_version else "",
    }


def record_client(device, user_agent):
    """
    Guarda en el dispositivo la versión de la app y de iOS si han cambiado. Escribe solo cuando cambian (al actualizar
    la app o iOS), no en cada petición. No hace nada si el User-Agent no es el de la app.
    """
    info = parse_user_agent(user_agent)
    if info is None or all(getattr(device, field) == value for field, value in info.items()):
        return
    type(device).objects.filter(pk=device.pk).update(**info)
    for field, value in info.items():
        setattr(device, field, value)
