"""
Descarga de los puntos SNP de los jugadores de un equipo desde snpgalaxy.com.

Entra con la cuenta de SNP del capitán, navega como él (Series Nacionales → el país del
equipo → Mis equipos → el equipo) y lee la tabla de jugadores (todas las páginas). Devuelve una lista de ``{"name": ..., "score": ...}``
con el nombre tal y como aparece en SNP; el cruce con nuestros jugadores está en
players/snp.py.

Para no cargar a SNP (y que no nos bloquee) cada club se lee como lo haría una persona:
un navegador en español y con la hora de Madrid, sin descargar imágenes, vídeos ni
tipos de letra (son la mayoría de las peticiones y no hacen falta para leer la tabla).
Si SNP responde que hay demasiadas peticiones o niega el acceso (429, 403, 503) se lanza
SnpBlockedError para que el proceso por lotes pare en vez de insistir.
"""
import base64
import binascii
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, sync_playwright

logger = logging.getLogger(__name__)

SNP_HOST = "snpgalaxy.com"
LOGIN_URL = "https://snpgalaxy.com/usuario/login"
LOGIN_BUTTONS = ('input[type="submit"][value="Iniciar Sesión"]', 'button[type="submit"]:has-text("Iniciar Sesión")',
                 'input[type="submit"]', 'button[type="submit"]')
USERNAME_FIELDS = ('input[name="email"]', 'input[name="usuario"]', 'input[name="username"]',
                   'input[type="email"]', 'input[type="text"]')
RESULTS_TABLE = "table.results"
NEXT_PAGE = 'a.pag_numerada.page-link[num_pagina="{}"]'
SERIES_MENU = 'a.menu-link.menu-toggle:has([data-i18n="Series Nacionales"])'
COUNTRY_LINK = 'a.menu-link:has([data-i18n="{}"])'
# Nombre de cada país en el menú «Series Nacionales» de SNP, por el código de Team.COUNTRIES.
SNP_COUNTRIES = {"ES": "España", "MX": "México", "PT": "Portugal", "IT": "Italia", "SE": "Suecia"}
DEFAULT_COUNTRY = "ES"
MY_TEAMS = '.card-equipos'
TEAM_LINKS = '#form_equipos table.results tbody td:first-child a[href*="/equipo/view/"]'
# «Competiciones/Competencias» (en la página del equipo) y la tabla «Clasificación» que abre.
COMPETITIONS_CARD = '.card-competiciones'
GROUP_TEAM_CELLS = '.clasificacion_content table tbody td[idequipo]'
# Ventanas emergentes (publicidad, avisos) que SNP puede poner encima de la web y que tapan los menús. No dependen de
# ninguna campaña concreta: se reconocen por ser un diálogo y se cierran con su botón de cierre o con Escape.
OVERLAY_SELECTORS = ('[role="dialog"]', '[role="alertdialog"]', '[aria-modal="true"]', '.modal.show', '.modal.in',
                     '.modal[style*="display: block"]', '.swal2-container', '.fancybox-container', '.mfp-wrap',
                     '.featherlight', '.popup', '.pop-up', '.overlay', '.lightbox', '.sweet-alert', '.bootbox')
CLOSE_SELECTORS = ('[data-dismiss="modal"]', '[data-bs-dismiss="modal"]', 'button.close', '.btn-close', '.close',
                   '.modal-close', '.swal2-close', '.fancybox-close-small', '.mfp-close', '[aria-label="Close"]',
                   '[aria-label="Cerrar"]', '[aria-label="close"]', '[title="Cerrar"]', '[title="Close"]',
                   'button:text-is("×")', 'button:text-is("✕")', 'a:text-is("×")', 'button:text-is("X")',
                   'button:text-is("Cerrar")', 'a:text-is("Cerrar")', 'button:text-is("No, gracias")')
CLICK_TIMEOUT_MS = 5_000
MAX_PAGES = 30
TIMEOUT_MS = 30_000
# SNP rellena la tabla de jugadores después de mostrarla (y a veces tarda bastante).
TABLE_TIMEOUT_MS = 60_000
# Respuestas con las que SNP indica que limita o rechaza nuestras peticiones.
BLOCKED_STATUSES = {403, 429, 503}
# Lo que no hace falta descargar para leer la tabla.
SKIPPED_RESOURCES = {"image", "media", "font"}
CONTEXT_OPTIONS = {"locale": "es-ES", "timezone_id": "Europe/Madrid", "viewport": {"width": 1366, "height": 900}}


class SnpScrapeError(Exception):
    """
    Error que se puede enseñar tal cual al capitán del club. ``retryable`` dice si
    tiene sentido volver a intentarlo más tarde (un fallo de red o de carga) o no (la
    contraseña no vale, la cuenta no tiene ese equipo…): reintentar un inicio de sesión
    rechazado una y otra vez puede acabar bloqueando la cuenta del capitán.

    ``kind`` dice dónde puede arreglarlo el capitán: ``ACCOUNT`` en su cuenta SNP (usuario,
    contraseña o equipo de la cuenta), ``TEAM`` en los datos de su equipo (la nacionalidad
    decide en qué país se busca) o vacío si no se sabe.
    """
    retryable = False
    ACCOUNT = "account"
    TEAM = "team"
    # SNP no responde (caído, lento, en mantenimiento): no es culpa del capitán ni de su cuenta.
    DOWN = "down"
    kind = ""

    def __init__(self, message="", kind=None):
        """``message`` se enseña al capitán; ``kind`` sustituye al de la clase si se indica."""
        super().__init__(message)
        if kind is not None:
            self.kind = kind


class SnpTemporaryError(SnpScrapeError):
    """Fallo pasajero (red, SNP lento o caído): se reintenta en la siguiente pasada."""
    retryable = True


class SnpBlockedError(SnpTemporaryError):
    """SNP limita o rechaza nuestras peticiones: hay que parar y dejarle descansar."""


# Texto con el que ``_login`` avisa de que SNP rechazó la cuenta; ``snp_import.friendly_message`` lo reconoce.
ACCOUNT_REJECTED_MESSAGE = "SNP no ha aceptado el usuario o la contraseña."
SNP_TIMEOUT_MESSAGE = ("La web de SNP no responde o tarda demasiado en cargar. No es un fallo de Zyra ni de tu cuenta: "
                       "inténtalo de nuevo más tarde.")
SNP_BROWSER_MESSAGE = ("No hemos podido leer la web de SNP: ha fallado al cargar o está en mantenimiento. "
                       "No es un fallo de Zyra ni de tu cuenta: inténtalo de nuevo más tarde.")


def friendly_browser_error(exc):
    """
    Mensaje en lenguaje llano para un fallo de Playwright al leer SNP (plazo agotado, conexión
    cortada…). El detalle técnico va al log, nunca a la pantalla del capitán.
    """
    logger.warning("Fallo del navegador al leer SNP: %s", str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__)
    return SNP_TIMEOUT_MESSAGE if isinstance(exc, PlaywrightTimeoutError) else SNP_BROWSER_MESSAGE


def parse_team_id(value):
    """
    Número del equipo en SNP a partir de lo que pegue el capitán: el número
    (4380), la página del equipo (.../equipo/view/4380) o un enlace de snpgalaxy.com
    que la lleve codificada en base64 tras ``u_:``. None si no se reconoce.
    """
    value = (value or "").strip()
    if value.isdigit():
        return value
    candidates = [value]
    encoded = re.search(r"/u_:([A-Za-z0-9+/=_-]+)", value)
    if encoded:
        text = encoded.group(1)
        try:
            candidates.append(base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"+/").decode())
        except (binascii.Error, UnicodeDecodeError):
            pass
    for candidate in candidates:
        match = re.search(r"/equipo/view/(\d+)", candidate)
        if match:
            return match.group(1)
    return None


# Puntos de SNP en notación española: «66.406,25», «65.000,00», «950» o «12,5».
_SCORE_FORMAT = re.compile(r"^(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?$")


def parse_score(text):
    """
    '66.406,25' -> 66406.25; '12,5 / 3' -> 12.5. Solo acepta la notación española (punto de
    millares, coma decimal). Vacío o con otro formato («12.5», «n/d») -> None: sin dato, nunca 0.
    """
    text = (text or "").split("/")[0].strip()
    if not _SCORE_FORMAT.match(text):
        return None
    return float(text.replace(".", "").replace(",", "."))


def _first_visible(page, selectors):
    """Primer elemento visible de la página que encaje con alguno de ``selectors`` (en ese orden), o None."""
    for selector in selectors:
        element = page.query_selector(selector)
        if element and element.is_visible():
            return element
    return None


def _login(page, username, password):
    """
    Inicia sesión en SNP con la cuenta del capitán. Lanza SnpBlockedError si SNP limita el
    acceso, SnpTemporaryError si no encuentra el formulario y SnpScrapeError (no reintentable)
    si SNP rechaza el usuario o la contraseña.
    """
    response = page.goto(LOGIN_URL, timeout=TIMEOUT_MS)
    if response is not None and response.status in BLOCKED_STATUSES:
        raise SnpBlockedError(f"SNP ha respondido {response.status} al abrir la página de inicio de sesión: "
                              "está limitando o rechazando nuestras peticiones.")
    user_field = _first_visible(page, USERNAME_FIELDS)
    password_field = page.query_selector('input[type="password"]')
    if not user_field or not password_field:
        raise SnpTemporaryError("No se ha encontrado el formulario de inicio de sesión de SNP.")
    user_field.fill(username)
    password_field.fill(password)
    button = _first_visible(page, LOGIN_BUTTONS)
    if not button:
        raise SnpTemporaryError("No se ha encontrado el botón «Iniciar Sesión» de SNP.")
    button.click()
    page.wait_for_load_state("load", timeout=TIMEOUT_MS)
    page.wait_for_timeout(2000)
    _dismiss_overlays(page, lambda message: None)
    still_on_login = "/usuario/login" in page.url and page.query_selector('input[type="password"]')
    if still_on_login:
        raise SnpScrapeError(ACCOUNT_REJECTED_MESSAGE, kind=SnpScrapeError.ACCOUNT)


def _visible_overlay(frame):
    """Primera ventana emergente visible del frame (diálogo, modal…), o None."""
    for selector in OVERLAY_SELECTORS:
        for element in frame.query_selector_all(selector):
            if element.is_visible():
                return element
    return None


def _dismiss_overlays(page, log):
    """
    Cierra las ventanas emergentes de SNP (publicidad, avisos) que tapan la web. Sin conocer su
    contenido: busca un diálogo visible y pulsa su botón de cierre; si no lo encuentra (o no se
    cierra) prueba con Escape. Devuelve True si había alguna. Nunca lanza: es solo una ayuda.
    """
    closed = False
    try:
        for _ in range(3):  # por si salen varias seguidas
            found = None
            for frame in page.frames:
                overlay = _visible_overlay(frame)
                if overlay is not None:
                    found = (frame, overlay)
                    break
            if found is None:
                break
            closed = True
            frame, overlay = found
            button = next((b for selector in CLOSE_SELECTORS for b in overlay.query_selector_all(selector)
                           if b.is_visible()), None)
            if button is not None:
                log("Cerrando una ventana emergente de SNP.")
                button.click(timeout=CLICK_TIMEOUT_MS)
            else:
                log("Cerrando una ventana emergente de SNP con Escape.")
                page.keyboard.press("Escape")
            page.wait_for_timeout(500)
    except (PlaywrightError, TypeError, AttributeError) as exc:
        logger.info("No se ha podido cerrar una ventana emergente de SNP: %s", str(exc).splitlines()[0] if str(exc) else exc)
    return closed


def _click(page, element, log):
    """
    Pulsa ``element`` aunque SNP tenga una ventana emergente encima: si el clic no llega (la ventana lo
    intercepta), la cierra y reintenta; y como último recurso lanza el clic desde la propia página.
    """
    try:
        element.click(timeout=CLICK_TIMEOUT_MS)
        return
    except PlaywrightTimeoutError:
        pass
    _dismiss_overlays(page, log)
    try:
        element.click(timeout=CLICK_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        log("El clic está tapado por algo de SNP: se lanza directamente sobre el elemento.")
        element.evaluate("el => el.click()")


def _frame_label(frame, page):
    """Descripción legible de un frame para los mensajes de log."""
    if frame == page.main_frame:
        return "la página principal"
    return f"el iframe «{frame.name or '(sin nombre)'}» ({frame.url})"


def _find(page, selector, what, log, url_pattern=None, timeout_ms=TIMEOUT_MS):
    """
    Busca ``selector`` visible en la página y en todos sus iframes (SNP carga parte de
    su contenido dentro de iframes) hasta que aparezca. Devuelve (frame, elemento).
    ``url_pattern`` limita la búsqueda a los frames cuya dirección encaje.
    """
    waited = 0
    while True:
        for frame in page.frames:
            if url_pattern and not re.search(url_pattern, frame.url):
                continue
            try:
                element = frame.query_selector(selector)
                if element and element.is_visible():
                    log(f"Encontrado en {_frame_label(frame, page)}: {what}.")
                    return frame, element
            except PlaywrightError:
                continue  # el frame se está recargando
        if waited >= timeout_ms:
            frames = "; ".join(_frame_label(f, page) for f in page.frames)
            log(f"No se encuentra {what}. Frames en la página: {frames}")
            raise SnpTemporaryError(f"No se ha encontrado {what} en SNP (ni en la página ni en sus iframes).")
        page.wait_for_timeout(500)
        waited += 500


def snp_country_name(country):
    """Nombre del país en el menú de SNP; España si el equipo no tiene nacionalidad."""
    return SNP_COUNTRIES.get(country or "", SNP_COUNTRIES[DEFAULT_COUNTRY])


def _same_team_name(a, b):
    """Mismo nombre de equipo sin distinguir mayúsculas, tildes, signos ni espacios."""
    from core.similarity import same_name
    return same_name(a or "", b or "")


def _open_country(page, country, log):
    """Series Nacionales → el país del equipo. Devuelve el nombre del país; ahí está la tarjeta «Competiciones»."""
    country_name = snp_country_name(country)
    try:
        _dismiss_overlays(page, log)
        _click(page, _find(page, SERIES_MENU, "el menú «Series Nacionales»", log)[1], log)
        _click(page, _find(page, COUNTRY_LINK.format(country_name), f"la opción «{country_name}»", log)[1], log)
    except SnpTemporaryError as exc:
        # El menú de SNP depende del país de la cuenta: con otra nacionalidad en el equipo de Zyra no sale.
        raise SnpTemporaryError(
            f"No se ha encontrado el menú «Series Nacionales» de SNP para {country_name}. "
            f"Lo más probable es que la nacionalidad configurada en tu equipo (el país donde "
            f"disputa la competición) no sea la correcta.", kind=SnpScrapeError.TEAM) from exc
    page.wait_for_load_state("load", timeout=TIMEOUT_MS)
    return country_name


def _open_team_page(page, team_id, log, country=None, team_name=None):
    """
    Series Nacionales → el país del equipo → Mis equipos → el equipo, como lo haría el
    capitán. Devuelve el frame donde está la tabla de jugadores. Si la cuenta tiene varios
    equipos y no se indica ``team_id``, se elige el que se llama como el equipo del club
    (``team_name``).
    """
    country_name = _open_country(page, country, log)
    _click(page, _find(page, MY_TEAMS, "el botón «Mis equipos»", log)[1], log)
    frame, _ = _find(page, TEAM_LINKS, "la tabla «Mis equipos»", log)

    teams = {}
    for link in frame.query_selector_all(TEAM_LINKS):
        found = re.search(r"/equipo/view/(\d+)", link.get_attribute("href") or "")
        if found:
            teams.setdefault(found.group(1), (link, link.inner_text().strip()))
    if team_id:
        if team_id not in teams:
            raise SnpScrapeError(f"El equipo {team_id} no aparece en «Mis equipos» de esta cuenta SNP.", kind=SnpScrapeError.ACCOUNT)
        link = teams[team_id][0]
    elif len(teams) == 1:
        link = next(iter(teams.values()))[0]
    elif not teams:
        raise SnpScrapeError(f"Esta cuenta SNP no tiene ningún equipo en «Mis equipos» de {country_name}.", kind=SnpScrapeError.TEAM)
    else:
        same = [link for link, name in teams.values() if _same_team_name(name, team_name)]
        if len(same) != 1:
            names = ", ".join(name for _, name in teams.values())
            raise SnpScrapeError(f"La cuenta tiene varios equipos ({names}) y ninguno se llama como tu equipo en Zyra; "
                                 f"pon a tu equipo el mismo nombre que tiene en SNP.", kind=SnpScrapeError.TEAM)
        link = same[0]

    _click(page, link, log)
    frame, _ = _find(page, RESULTS_TABLE, "la tabla de jugadores", log, url_pattern=r"/equipo/view/\d+")
    return _wait_for_rows(page, frame, log)


def _wait_for_rows(page, frame, log):
    """
    La tabla aparece vacía y SNP la rellena después: espera a que tenga jugadores y a
    que dos lecturas seguidas coincidan (ha terminado de cargar). Leerla nada más
    aparecer daba «la tabla de jugadores está vacía».
    """
    waited, last = 0, None
    while waited < TABLE_TIMEOUT_MS:
        if frame.is_detached():
            frame, _ = _find(page, RESULTS_TABLE, "la tabla de jugadores", log, url_pattern=r"/equipo/view/\d+")
        names = _table_names(frame)
        if names and names == last:
            log(f"Tabla de jugadores cargada tras {waited / 1000:g} s.")
            return frame
        last = names
        page.wait_for_timeout(500)
        waited += 500
    raise SnpTemporaryError(f"La tabla de jugadores de SNP sigue vacía tras {TABLE_TIMEOUT_MS // 1000} s: "
                            "SNP no ha terminado de cargarla.", kind=SnpScrapeError.TEAM)


def _table_names(frame):
    """Nombres de la tabla de jugadores del frame, o None si se está recargando."""
    try:
        return [r["name"] for r in _read_rows(frame)]
    except PlaywrightError:
        return None  # la tabla se está recargando


def _wait_for_next_page(page, frame, previous_names, log):
    """
    Espera a que la tabla muestre la página siguiente: que cambie respecto a la anterior
    y que dos lecturas seguidas coincidan (la tabla ha terminado de cargar). Antes se
    esperaban 3 segundos fijos y, si SNP tardaba más, se leía una página a medio cargar.
    """
    waited, last = 0, None
    while waited < TABLE_TIMEOUT_MS:
        page.wait_for_timeout(500)
        waited += 500
        if frame.is_detached():
            frame, _ = _find(page, RESULTS_TABLE, "la tabla de jugadores", log, url_pattern=r"/equipo/view/\d+")
        names = _table_names(frame)
        if names and names != previous_names and names == last:
            return frame
        last = names
    raise SnpTemporaryError("La página siguiente de la tabla de jugadores de SNP no ha terminado de cargar.")


def _read_rows(page):
    """Filas de la tabla de jugadores de ``page`` (página o frame) como ``{"name", "score"}``."""
    rows = []
    for row in page.query_selector_all(f"{RESULTS_TABLE} tbody tr"):
        name_cell = row.query_selector("td:nth-child(2)")
        value_cell = row.query_selector("td:nth-child(3)")
        name = name_cell.inner_text().strip() if name_cell else ""
        if name:
            rows.append({"name": name, "score": parse_score(value_cell.inner_text() if value_cell else "")})
    return rows


class SnpBrowser:
    """
    Navegador que se reutiliza para leer varios clubes seguidos (un lote): arrancar
    Chromium para cada club es lo más lento. Cada club se lee en un contexto propio
    (como una ventana de incógnito), así las sesiones de los capitanes nunca se mezclan.
    Chromium se arranca la primera vez que hace falta.

    Mientras Playwright está abierto mantiene un bucle asíncrono en su hilo, y en ese
    hilo Django no deja usar la base de datos. Por eso todo el trabajo con el navegador
    se hace en un hilo propio (``run``) y el resto (guardar los puntos) en el del proceso.
    """

    def __init__(self, headed=False):
        """``headed`` abre el navegador a la vista y más despacio, para seguir la ejecución."""
        self.headed = headed
        self._playwright = None
        self.browser = None
        self._executor = None

    def __enter__(self):
        """Arranca el hilo propio del navegador; Chromium no se abre hasta el primer club."""
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="snp-browser")
        return self

    def __exit__(self, *exc):
        """Cierra el navegador desde su propio hilo y termina ese hilo."""
        executor, self._executor = self._executor, None
        if executor:
            executor.submit(self.close).result()
            executor.shutdown()

    def run(self, function, *args, **kwargs):
        """Ejecuta ``function`` en el hilo del navegador y devuelve su resultado (o su error)."""
        if self._executor is None:
            raise RuntimeError("SnpBrowser se usa dentro de un bloque with.")
        return self._executor.submit(function, *args, **kwargs).result()

    def close(self):
        """Cierra Chromium y Playwright ignorando los errores (puede que ya estuvieran caídos)."""
        for closer in (self.browser and self.browser.close, self._playwright and self._playwright.stop):
            if closer:
                try:
                    closer()
                except Exception:
                    pass
        self.browser = self._playwright = None

    def _launch(self):
        """Arranca Playwright y Chromium; si falla lanza SnpTemporaryError."""
        try:
            self._playwright = sync_playwright().start()
            self.browser = self._playwright.chromium.launch(headless=not self.headed, slow_mo=500 if self.headed else 0)
        except PlaywrightError as exc:
            self.close()
            logger.error("No se ha podido abrir el navegador de lectura de SNP: %s", str(exc).splitlines()[0])
            raise SnpTemporaryError("No hemos podido iniciar la lectura de SNP. Inténtalo de nuevo más tarde.") from exc

    def new_context(self):
        """
        Contexto nuevo (como una ventana de incógnito) para leer un club. Vuelve a arrancar
        Chromium si no estaba abierto o se ha caído, se presenta como un Chrome normal en español
        y no descarga imágenes, vídeos ni tipos de letra.
        """
        if self.browser is None or not self.browser.is_connected():
            self.close()
            self._launch()
        options = dict(CONTEXT_OPTIONS)
        # Chromium sin ventana se presenta como «HeadlessChrome»; nos presentamos como
        # el mismo Chrome con ventana.
        options["user_agent"] = (f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                                 f"Chrome/{self.browser.version} Safari/537.36")
        context = self.browser.new_context(**options)
        context.route("**/*", _skip_heavy_resources)
        return context


def _is_blocked(response):
    """Una página (o iframe) del propio SNP que responde que nos limita o rechaza."""
    return (response.status in BLOCKED_STATUSES and response.request.resource_type == "document"
            and SNP_HOST in (urlsplit(response.url).hostname or ""))


def _skip_heavy_resources(route):
    """Aborta las peticiones de imágenes, vídeos y tipos de letra; deja pasar el resto."""
    if route.request.resource_type in SKIPPED_RESOURCES:
        route.abort()
    else:
        route.continue_()


def scrape_scores(username, password, team_id=None, headed=False, log=None, browser=None, country=None, team_name=None,
                  with_group_teams=False, group_only=False, progress=None):
    """
    Puntos SNP de los jugadores del equipo ``team_id`` (o del único equipo de la cuenta
    si no se indica). Lanza SnpScrapeError si algo falla. ``country`` es la nacionalidad
    del equipo (código de Team.COUNTRIES) y decide qué país se abre en «Series
    Nacionales»; sin ella se usa España. ``team_name`` es el nombre del equipo del club:
    si la cuenta tiene varios equipos, se lee el que se llama igual.

    ``headed`` abre el navegador a la vista (y más despacio) para seguir la ejecución;
    ``log`` recibe una línea por cada paso. ``browser`` es un SnpBrowser ya abierto que
    se reutiliza (el proceso por lotes); si no se indica, se abre y se cierra uno.

    Con ``with_group_teams`` devuelve ``(jugadores, equipos_del_grupo)``: los equipos salen de
    «Competiciones/Competencias → Clasificación» (ver ``parse_group_teams``). Si ese paso falla
    (salvo que SNP nos bloquee) la lista queda vacía: los jugadores se leen igual. Con
    ``group_only`` solo se leen los equipos (no se abre «Mis equipos» ni se leen jugadores), un
    fallo se lanza como error y devuelve ``([], equipos)``.

    ``progress(porcentaje, texto)`` se llama al avanzar cada paso (la barra de «Completar equipo»).
    """
    with_group_teams = with_group_teams or group_only
    if browser is None:
        with SnpBrowser(headed=headed) as own:
            return own.run(_scrape, username, password, team_id, log, own, country, team_name, with_group_teams, group_only, progress)
    return browser.run(_scrape, username, password, team_id, log, browser, country, team_name, with_group_teams, group_only, progress)


def _check_login(username, password, browser):
    """Comprobación en el hilo del navegador: solo abre la página de acceso de SNP e inicia sesión (no lee nada más)."""
    context = None
    blocked = []
    try:
        context = browser.new_context()
        page = context.new_page()
        page.on("response", lambda r: blocked.append(r.status) if _is_blocked(r) else None)
        _login(page, username, password)
    except (SnpScrapeError, PlaywrightError) as exc:
        if blocked and not isinstance(exc, SnpBlockedError):
            raise SnpBlockedError(f"SNP ha respondido {blocked[-1]}: está limitando o rechazando nuestras peticiones.") from exc
        if isinstance(exc, PlaywrightError):
            raise SnpTemporaryError(friendly_browser_error(exc)) from exc
        raise
    finally:
        if context is not None:
            try:
                context.close()
            except PlaywrightError:
                pass


def check_login(username, password, browser=None):
    """
    Comprueba que SNP acepta el usuario y la contraseña, sin leer el equipo. No devuelve nada: lanza
    ``SnpScrapeError`` (``kind=ACCOUNT``) si SNP los rechaza y ``SnpTemporaryError`` si SNP no responde.
    ``browser`` es un SnpBrowser ya abierto; si no, se abre y se cierra uno.
    """
    if browser is None:
        with SnpBrowser() as own:
            return own.run(_check_login, username, password, own)
    return browser.run(_check_login, username, password, browser)


def parse_group_teams(cells):
    """
    Equipos de la tabla «Clasificación» a partir de sus celdas (``td[idequipo]``): una lista de
    ``{"snp_id", "name", "own"}`` sin repetir equipos. ``own`` es True en el equipo propio, que
    SNP escribe en negrita (``span.negrita``).
    """
    teams, seen = [], set()
    for cell in cells:
        snp_id = (cell.get_attribute("idequipo") or "").strip()
        span = cell.query_selector("a span") or cell.query_selector("span")
        name = " ".join((span.inner_text() if span else "").split())
        if not snp_id or not name or snp_id in seen:
            continue
        seen.add(snp_id)
        classes = (span.get_attribute("class") or "").split() if span else []
        teams.append({"snp_id": snp_id, "name": name, "own": "negrita" in classes})
    return teams


def _read_group_teams(page, log):
    """
    Desde la página del equipo, entra en «Competiciones/Competencias» y lee los equipos de la
    tabla «Clasificación» (los del grupo del capitán). Espera a que dos lecturas seguidas coincidan.
    """
    _dismiss_overlays(page, log)
    _click(page, _find(page, COMPETITIONS_CARD, "la tarjeta «Competiciones/Competencias»", log)[1], log)
    page.wait_for_load_state("load", timeout=TIMEOUT_MS)
    frame, _ = _find(page, GROUP_TEAM_CELLS, "la tabla «Clasificación»", log)
    waited, last = 0, None
    while waited < TABLE_TIMEOUT_MS:
        try:
            teams = parse_group_teams(frame.query_selector_all(GROUP_TEAM_CELLS))
        except PlaywrightError:
            teams = None  # la tabla se está recargando
        if teams and teams == last:
            log(f"Clasificación cargada: {', '.join(t['name'] for t in teams)}.")
            return teams
        last = teams
        page.wait_for_timeout(500)
        waited += 500
    raise SnpTemporaryError("La tabla «Clasificación» de SNP no ha terminado de cargar.")


def _read_all_pages(page, frame, log):
    """Filas de todas las páginas de la tabla de jugadores (hasta MAX_PAGES), pasando de una a otra."""
    players = []
    for page_number in range(2, MAX_PAGES + 2):
        rows = _read_rows(frame)
        log(f"Página {page_number - 1} de la tabla: {len(rows)} jugadores ({', '.join(r['name'] for r in rows)}).")
        players.extend(rows)
        next_button = frame.query_selector(NEXT_PAGE.format(page_number))
        if not next_button or not next_button.is_visible():
            break
        before = [r["name"] for r in rows]
        _click(page, next_button, log)
        frame = _wait_for_next_page(page, frame, before, log)
    return players


def _scrape(username, password, team_id, log, browser, country=None, team_name=None, with_group_teams=False,
            group_only=False, progress=None):
    """
    Lectura de un club en el hilo del navegador: inicia sesión, abre la página del equipo y
    recorre las páginas de la tabla de jugadores. Si durante la lectura SNP ha respondido que
    nos limita, cualquier fallo se convierte en SnpBlockedError; los errores de Playwright pasan
    a SnpTemporaryError. Devuelve los jugadores sin repetir nombres.
    """
    log = log or (lambda message: None)
    progress = progress or (lambda percent, text: None)
    players, group_teams = [], []
    blocked = []  # respuestas de SNP que indican que nos está limitando
    context = None
    try:
        context = browser.new_context()
        page = context.new_page()
        page.on("response", lambda r: blocked.append(r.status) if _is_blocked(r) else None)
        log("Iniciando sesión en SNP…")
        progress(10, "Iniciando sesión en SNP")
        _login(page, username, password)
        progress(30, "Sesión iniciada en SNP")
        if with_group_teams:
            # La tarjeta «Competiciones/Competencias» está en la página del país, antes de «Mis equipos».
            log(f"Sesión iniciada. Abriendo Series Nacionales → {snp_country_name(country)} → Competiciones…")
            try:
                _open_country(page, country, log)
                group_teams = _read_group_teams(page, log)
                progress(50, "Equipos del grupo leídos")
            except SnpBlockedError:
                raise
            except (SnpScrapeError, PlaywrightError) as exc:
                if group_only:
                    raise
                log(f"No se han podido leer los equipos del grupo: {str(exc).splitlines()[0]}")
            if group_only:
                return [], group_teams
        log(f"Abriendo Series Nacionales → {snp_country_name(country)} → Mis equipos…")
        progress(60, "Abriendo tu equipo")
        frame = _open_team_page(page, team_id, log, country, team_name)
        log(f"Página del equipo abierta: {frame.url}")
        progress(75, "Leyendo jugadores y puntos")
        players = _read_all_pages(page, frame, log)
        progress(90, "Jugadores leídos")
    except (SnpScrapeError, PlaywrightError) as exc:
        if blocked and not isinstance(exc, SnpBlockedError):
            raise SnpBlockedError(f"SNP ha respondido {blocked[-1]} mientras se leía el equipo: "
                                  "está limitando o rechazando nuestras peticiones.") from exc
        if isinstance(exc, PlaywrightError):
            raise SnpTemporaryError(friendly_browser_error(exc)) from exc
        raise
    finally:
        if context is not None:
            try:
                context.close()
            except PlaywrightError:
                pass
    if not players:
        raise SnpTemporaryError("La tabla de jugadores de SNP está vacía.", kind=SnpScrapeError.TEAM)
    # Algunas páginas pueden repetir filas: nos quedamos con la primera aparición.
    unique = {}
    for player in players:
        unique.setdefault(player["name"], player)
    players = list(unique.values())
    return (players, group_teams) if with_group_teams else players
