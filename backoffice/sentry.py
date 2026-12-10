"""
Limpieza de los avisos que se envían a Sentry (``before_send``): sin parámetros de URL (por ejemplo la clave del webhook de
Brevo), sin cuerpo de la petición, sin cookies ni cabeceras con credenciales. Etiqueta cada error con la plataforma (web o
app) y la versión de la app. Sin imports de Django: se carga desde ``settings``.
"""
SENSITIVE_HEADERS = {"authorization", "cookie", "x-csrftoken", "proxy-authorization", "x-api-key"}
APP_UA_PREFIX = "ZyraApp/"


def before_send(event, _hint):
    """Quita datos personales y claves del aviso y añade las etiquetas ``platform`` y ``app_version``; devuelve el aviso a enviar."""
    request = event.get("request")
    if not isinstance(request, dict):
        return event
    url = request.get("url")
    if isinstance(url, str):
        request["url"] = url.split("?", 1)[0]
    for key in ("query_string", "data", "cookies"):
        request.pop(key, None)
    headers = request.get("headers")
    user_agent = ""
    if isinstance(headers, dict):
        user_agent = next((str(value) for name, value in headers.items() if name.lower() == "user-agent"), "")
        request["headers"] = {name: value for name, value in headers.items() if name.lower() not in SENSITIVE_HEADERS}
    tags = event.setdefault("tags", {})
    if not isinstance(tags, dict):
        return event
    tags["platform"] = "app" if user_agent.startswith(APP_UA_PREFIX) else "web"
    if user_agent.startswith(APP_UA_PREFIX):
        tags["app_version"] = user_agent[len(APP_UA_PREFIX):].split(" ", 1)[0][:20]
    return event
