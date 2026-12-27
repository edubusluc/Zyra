"""
Tests de las hojas de estilo y de los fallos visibles que corrigió la auditoría de interfaz:
llaves equilibradas, reglas dentro de su capa, error de acceso, título de Equipo y enlace a la App Store.
"""
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.services import create_club

STATIC = Path(settings.BASE_DIR) / "static"


def top_level_rules(css):
    """Selectores que abren un bloque de primer nivel; falla si una llave cierra de más o queda abierta."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"\"[^\"\n]*\"|'[^'\n]*'", '""', css)
    depth, found, start = 0, [], 0
    for index, char in enumerate(css):
        if char == "{":
            if depth == 0:
                found.append(css[start:index].rsplit(";", 1)[-1].strip())
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                raise AssertionError(f"Llave de cierre sobrante tras «{found[-1] if found else ''}»")
            start = index + 1
    if depth:
        raise AssertionError(f"Quedan {depth} llaves sin cerrar")
    return found


class StylesheetTests(SimpleTestCase):
    """UI-02 y UI-03: una llave de más anula la regla siguiente y saca de su capa a todas las demás."""

    def test_braces_are_balanced_in_every_stylesheet(self):
        for path in sorted(STATIC.glob("*.css")):
            with self.subTest(path.name):
                top_level_rules(path.read_text(encoding="utf-8"))

    def test_every_rule_of_the_main_stylesheet_lives_in_a_layer(self):
        loose = [rule for rule in top_level_rules((STATIC / "style.css").read_text(encoding="utf-8"))
                 if not rule.startswith(("@layer", "@font-face"))]
        self.assertEqual(loose, [])

    def test_page_stylesheets_live_in_a_layer(self):
        """UI-25: fuera de una capa ganarían a cualquier regla de style.css."""
        for name in ("friends", "landing", "login", "match-list", "members", "performance", "player-list", "public-header"):
            with self.subTest(name):
                self.assertEqual(top_level_rules((STATIC / f"{name}.css").read_text(encoding="utf-8")), ["@layer screens"])

    def test_hidden_beats_bootstrap_display_utilities(self):
        css = (STATIC / "style.css").read_text(encoding="utf-8")
        overrides = css[css.index("@layer overrides {"):css.index("@layer base")]
        self.assertIn("[hidden] { display: none !important; }", overrides)


class LoginErrorTests(TestCase):
    """UI-13: el error de credenciales es corto, se anuncia y se ve como error."""

    def setUp(self):
        """Los fallos de acceso se cuentan por IP en la caché: no deben sumar en otros tests."""
        cache.clear()
        self.addCleanup(cache.clear)

    def test_wrong_password_shows_a_short_announced_error(self):
        page = self.client.post(reverse("login"), {"username": "nadie", "password": "mala"})
        self.assertContains(page, "Usuario o contraseña incorrectos. Revisa las mayúsculas.")
        self.assertContains(page, 'class="alert alert-danger z-login-error" role="alert"')

    def test_error_is_translated(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        page = self.client.post(reverse("login"), {"username": "nadie", "password": "mala"})
        self.assertContains(page, "Incorrect username or password. Check your capital letters.")


class MarkupTests(TestCase):
    """UI-15 y UI-29: título de la pestaña sin código y enlace a la App Store con nombre."""

    def test_club_page_title_has_no_markup(self):
        user = get_user_model().objects.create_user("capi", email="capi@example.com", password="pass-12345")
        create_club("Club Título", "Sevilla", user)
        self.client.force_login(user)
        html = self.client.get(reverse("club_home")).content.decode()
        title = re.search(r"<title>(.*?)</title>", html, re.S).group(1)
        self.assertNotIn("<", title)
        self.assertTrue(title.startswith("Equipo · "), title)

    @override_settings(APP_STORE_URL="https://apps.apple.com/es/app/zyra/id1")
    def test_app_store_link_keeps_its_name_on_mobile(self):
        """En el móvil solo se ve el logotipo: el texto se oculta a la vista, no con display: none."""
        self.assertContains(self.client.get(reverse("login")), "<span>Descargar</span></a>")
        css = (STATIC / "public-header.css").read_text(encoding="utf-8")
        self.assertNotRegex(css, r"\.z-l-dl span \{[^}]*display: none")


class DrawerAnimationTests(SimpleTestCase):
    """El panel lateral se cierra con su propia animación, tan suave como la de entrada."""

    def test_page_entrance_does_not_animate_dialogs(self):
        """``z-page-in`` va en una capa posterior: si alcanza al <dialog>, anula su deslizamiento."""
        css = (STATIC / "style.css").read_text(encoding="utf-8")
        entrance = css[css.index("@keyframes z-page-in"):css.index("body.z-leaving .main-content")]
        exclusions = re.findall(r":not\((script[^)]*?)(?:\)|, div:only)", entrance)
        self.assertTrue(exclusions)
        for excluded in exclusions:
            self.assertIn("dialog", excluded)

    def test_backdrop_has_its_own_closing_keyframes(self):
        """Con los fotogramas de la entrada al revés el navegador no repite la animación y el fondo desaparece de golpe."""
        css = (STATIC / "style.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.z-fdrawer\.is-closing::backdrop \{ animation: z-fdrawer-fade-out ")


class PolishRulesTests(SimpleTestCase):
    """Normas del pulido de la interfaz: duraciones, confirmaciones con nombre y nombres de jugador."""

    SHEETS = ("style.css", "match-list.css", "player-list.css", "form-page.css", "members.css", "login.css", "performance.css", "friends.css")
    # Movimientos largos a propósito (indicador del menú, escenarios 3D, barras de progreso): no usan la escala.
    LONG = ("ease-deck", ".5s", ".6s", ".45s", "none", "cubic-bezier(.4, 0, .2, 1)")

    def test_transitions_use_the_duration_tokens(self):
        """Ninguna transición de botones, filas o tarjetas inventa su duración."""
        loose = []
        for sheet in self.SHEETS:
            css = (STATIC / sheet).read_text()
            for value in re.findall(r"transition:\s*([^;}]+)", css):
                if "var(--z-dur-" not in value and not any(mark in value for mark in self.LONG):
                    loose.append(f"{sheet}: {value.strip()}")
        self.assertEqual(loose, [])

    def test_scales_are_defined_once(self):
        """Las escalas de espacio y de movimiento viven en los tokens."""
        css = (STATIC / "style.css").read_text()
        for name, value in {"dur-1": "150ms", "dur-2": "250ms", "dur-3": "450ms", "sp-1": "4px", "sp-9": "64px"}.items():
            self.assertEqual(re.findall(rf"--z-{name}: ([^;]+);", css), [value])

    def test_every_confirmation_names_its_action(self):
        """Todo formulario con data-confirm lleva título y botón propios (sin «¿Seguro?» ni «Aceptar»)."""
        base = Path(settings.BASE_DIR)
        generic, seen = [], 0
        for path in base.glob("*/templates/**/*.html"):
            if path.is_relative_to(base / "backoffice"):
                continue
            # Sin las etiquetas de plantilla, cuyo «>» confundiría el final del formulario.
            html = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", "", path.read_text(), flags=re.DOTALL)
            for form in re.findall(r"<form\b[^>]*data-confirm=[^>]*>", html):
                seen += 1
                if "data-confirm-title=" not in form or "data-confirm-action=" not in form:
                    generic.append(str(path.relative_to(base)))
        self.assertGreater(seen, 8)
        self.assertEqual(generic, [])

    def test_player_names_are_not_uppercase(self):
        """Los nombres de jugador se escriben con mayúscula inicial en Plantilla, convocatoria y resultados."""
        sheets = "".join((STATIC / sheet).read_text() for sheet in ("style.css", "player-list.css"))
        for selector in (".z-pl-link", ".z-pl-who b", ".z-player-name"):
            rules = re.findall(rf"^{re.escape(selector)} \{{([^}}]*)\}}", sheets, flags=re.MULTILINE)
            self.assertTrue(rules, selector)
            self.assertNotIn("uppercase", "".join(rules))

    def test_panels_opened_with_the_pointer_mark_no_option(self):
        """Al abrir un panel con el ratón el foco va al panel, no a su primera opción (contorno lima en Safari)."""
        for script in ("members.js", "match-filters.js", "match-form.js"):
            code = (STATIC / "js" / script).read_text()
            self.assertRegex(code, r"if \(event\.detail > 0\) (\{\s*dialog\.tabIndex = -1;\s*)?\w+\.focus\(\)", script)
        self.assertIn("dialog:focus-visible { outline: 0; }", (STATIC / "style.css").read_text())
