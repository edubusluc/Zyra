"""
Alta de equipo y pantalla de elección en pantallas pequeñas: barra de acciones fija, Google y términos donde
corresponde, campos opcionales plegados y reglas de CSS/JS que evitan que el formulario quede fuera de la ventana.
"""
import re

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings
from django.urls import reverse

from core.tests_invitations import GOOGLE_ON

User = get_user_model()


def _steps(html):
    """Los pasos del asistente (cada ``<section data-wizard-step>``) como trozos de HTML."""
    return re.findall(r"<section data-wizard-step.*?</section>", html, re.S)


def _static(path):
    with open(finders.find(path), encoding="utf-8") as handle:
        return handle.read()


class RegisterClubLayoutTests(TestCase):
    """El formulario se puede completar sin perder botones ni términos en portátiles y móviles."""

    def page(self):
        return self.client.get(reverse("register_club")).content.decode()

    @override_settings(**GOOGLE_ON)
    def test_google_button_lives_in_the_account_step_with_its_own_form(self):
        html = self.page()
        steps = _steps(html)
        self.assertEqual(len(steps), 4)
        for index, step in enumerate(steps):
            self.assertEqual('form="google-signup"' in step, index == 2, f"paso {index + 1}")
        self.assertLess(steps[2].index("Crear mi cuenta con Google"), steps[2].index('name="username"'))
        # El formulario de Google va fuera del asistente (no se anidan formularios) y vuelve al alta de equipo.
        self.assertEqual(html.count('id="google-signup"'), 1)
        self.assertRegex(html, r'<form id="google-signup" method="post" action="[^"]*google[^"]*"')
        self.assertIn('name="next" value="/core/register_club/?google=1"', html)
        wizard_form = re.search(r"<form method=\"post\" enctype.*?</form>", html, re.S).group(0)
        self.assertNotIn("google-signup\" method", wizard_form)

    def test_no_google_button_without_credentials_or_when_already_signed_in(self):
        self.assertNotIn("google-signup", self.page())
        with override_settings(**GOOGLE_ON):
            user = User.objects.create_user("g", email="g@example.com")
            self.client.force_login(user)
            html = self.page()
        self.assertNotIn("google-signup", html)
        self.assertEqual(len(_steps(html)), 3)

    def test_terms_sit_under_the_create_button_in_the_last_step(self):
        steps = _steps(self.page())
        self.assertIn("z-privacy-notice", steps[-1])
        self.assertLess(steps[-1].index('type="submit"'), steps[-1].index("z-privacy-notice"))
        self.assertTrue(all("z-privacy-notice" not in step for step in steps[:-1]))
        self.assertLess(steps[-1].index("data-snp-check"), steps[-1].index("z-wizard-actions"))

    def test_optional_fields_are_folded_but_still_there(self):
        step = _steps(self.page())[1]
        details = re.search(r"<details class=\"z-more-options z-more-options--fields.*?</details>", step, re.S).group(0)
        self.assertNotIn(" open", details.split(">")[0])
        self.assertIn('name="default_time"', details)
        self.assertIn('name="photo"', details)
        self.assertIn("data-crest-field", details)
        for required in ('name="name"', 'name="location"', 'name="gender"', 'name="division"'):
            self.assertIn(required, step.replace(details, ""))

    def test_folded_options_open_themselves_when_they_carry_an_error(self):
        response = self.client.post(reverse("register_club"), {"snp-mode": "manual", "default_time": "99:99"})
        details = re.search(r"<details class=\"z-more-options z-more-options--fields[^>]*>", response.content.decode()).group(0)
        self.assertIn(" open", details)

    def test_footer_links_share_one_row(self):
        self.assertIn("z-auth-foot z-auth-foot--row", self.page())

    def test_wizard_script_puts_errors_in_the_bar_and_names_the_next_step(self):
        source = _static("js/register-wizard.js")
        self.assertIn("function placeSummary", source)
        self.assertIn(".z-wizard-actions", source)
        self.assertIn("z-next-dest", source)

    def test_account_step_blocks_weak_passwords_before_moving_on(self):
        source = _static("js/register-wizard.js")
        self.assertIn("function passwordFailsRules", source)
        self.assertIn("La contraseña no cumple todos los requisitos de la lista.", source)
        # Los tres requisitos que se leen en el navegador bloquean siempre; los del servidor, solo si ya contestó mal.
        self.assertIn("['length', 'numeric', 'match']", source)
        self.assertIn(".z-password-rules", source)

    def test_server_password_rules_are_awaited_before_leaving_the_account_step(self):
        source = _static("js/register-wizard.js")
        self.assertIn("function serverPasswordProblem", source)
        self.assertIn("Promise.all([accountTaken(), serverPasswordProblem()])", source)

    def test_blocked_email_is_reported_in_the_account_step_not_at_the_end(self):
        from core.models import BlockedEmail

        BlockedEmail.objects.create(email="malo@example.com")
        data = self.client.get(reverse("username_check"), {"username": "nuevo", "email": "Malo@Example.com"}).json()
        self.assertTrue(data["email_taken"])
        self.assertEqual(data["email_message"], "Este email no puede registrarse en Zyra.")
        free = self.client.get(reverse("username_check"), {"username": "nuevo", "email": "libre@example.com"}).json()
        self.assertFalse(free["email_taken"])

    def test_country_category_and_division_are_visible_options(self):
        steps = _steps(self.page())
        self.assertNotIn("<select", "".join(steps))
        self.assertIn('type="radio" name="country" value="ES" checked required', steps[0])
        # Primero el país: de él salen las competiciones disponibles.
        self.assertLess(steps[0].index('name="country"'), steps[0].index('name="competition"'))
        for name in ("gender", "division"):
            self.assertIn(f'type="radio" name="{name}"', steps[1])

    def test_stage_draws_each_crest_and_loads_the_3d_only_on_desktop(self):
        html = self.page()
        for code in ("snp", "lapi"):
            self.assertIn(f'data-crest-for="{code}" hidden', html)
            self.assertIn(f'data-facts-for="{code}" hidden', html)
        source = _static("js/competition-stage.js")
        self.assertIn("matchMedia('(min-width: 992px)')", source)
        self.assertIn("!desktop.matches", source)

    def test_stylesheet_keeps_the_action_bar_in_view_with_safe_fallbacks(self):
        css = _static("register.css")
        bar = re.search(r"\.is-wizard \.z-wizard-actions \{[^}]*\}", css).group(0)
        self.assertIn("position: sticky", bar)  # sticky, no fixed: en Safari iOS fixed se descoloca con el teclado
        self.assertNotIn("position: fixed", bar)
        self.assertIn("safe-area-inset-bottom", bar)
        self.assertIn("@media (max-height: 420px) { .is-wizard .z-wizard-actions { position: static", css)
        self.assertIn("html:has(.is-wizard) { scroll-padding-bottom", css)
        # El escudo se ajusta a la ventana (svh con respaldo vh) y no se queda pegado si no cabe.
        self.assertIn("calc(100vh - 150px)", css)
        self.assertIn("calc(100svh - 150px)", css)
        self.assertIn("@media (min-width: 992px) and (max-height: 560px)", css)


class RegisterChooseLayoutTests(TestCase):
    """La pantalla «¿Cómo quieres usar Zyra?» explica con «i» y no con notas visibles."""

    def test_notes_are_tooltips_and_the_whole_card_still_links(self):
        html = self.client.get(reverse("register")).content.decode()
        self.assertNotIn("z-role-note", html)
        self.assertEqual(html.count('class="z-tip"'), 2)
        self.assertIn("Necesitas la invitación de tu capitán", html)
        for url in (reverse("register_account"), reverse("register_club")):
            self.assertIn(f'<a class="z-login-opt-go" href="{url}">', html)
        # No hay botones «i» dentro de un enlace.
        self.assertIsNone(re.search(r"<a [^>]*>(?:(?!</a>).)*z-tip", html, re.S))
        self.assertIn("stats-tips.js", html)

    def test_whole_card_links_and_only_the_form_fades_between_auth_pages(self):
        css = _static("login.css")
        self.assertIn(".z-login-opt-go::after", css)
        # Entre el inicio de sesión y esta pantalla solo se funde el formulario; la vista previa queda fija.
        self.assertIn("body.z-login-page.z-leaving .z-login-form { opacity: .12; }", css)
        self.assertIn("animation: none", css)
        for name in ("login", "register"):
            self.assertContains(self.client.get(reverse(name)), 'class="z-login-preview"')
