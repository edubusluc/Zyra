"""Pruebas de la recuperación tras un fallo de la cuenta SNP: reintento al corregirla, mensajes, ayuda y correos."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.services import create_club
from core.testing import TeamClient

from . import snp_import, snp_login
from .models import SnpAccount, SnpLoginCheck, SnpTeamImport
from .scraper import ACCOUNT_REJECTED_MESSAGE, SnpScrapeError, SnpTemporaryError

User = get_user_model()
PASSWORD = "pass-12345"
REJECTED = SnpScrapeError(ACCOUNT_REJECTED_MESSAGE, kind=SnpScrapeError.ACCOUNT)


@override_settings(FIELD_ENCRYPTION_KEY="", SNP_IMPORT_INLINE=True)
class RecoveryBase(TestCase):
    """Club con cuenta SNP y una primera búsqueda rechazada por SNP (la del registro)."""
    client_class = TeamClient

    def setUp(self):
        self.admin = User.objects.create_user("admin", password=PASSWORD, email="cap@example.com")
        self.club = create_club("Club A", "Sevilla", self.admin)
        account = SnpAccount(club=self.club)
        account.username, account.password = "capitan", "mala"
        account.save()
        self.client.login(username="admin", password=PASSWORD)
        with mock.patch("players.snp_import.scrape_scores", side_effect=REJECTED):
            self.failed = snp_import.start_search(self.club, self.admin, auto_confirm=True)

    def fix_account(self, password="buena", username="capitan", scrape=None):
        scrape = scrape or mock.Mock(side_effect=SnpScrapeError("Sin jugadores", kind=SnpScrapeError.TEAM))
        with mock.patch("players.snp_import.scrape_scores", scrape):
            return self.client.post(reverse("snp_account"), {"team": self.club.public_id, "username": username, "password": password})


class FixAccountRetriesTests(RecoveryBase):
    """P1: corregir la cuenta rechazada vuelve a buscar el equipo sin que el capitán lo pida."""

    def test_fixing_the_account_relaunches_the_search_and_waits_for_it(self):
        response = self.fix_account()
        searches = SnpTeamImport.objects.order_by("created_at")
        self.assertEqual(searches.count(), 2)
        self.assertTrue(searches.last().auto_confirm)
        self.assertRedirects(response, reverse("complete_team_welcome", args=[searches.last().public_id]), fetch_redirect_response=False)

    def test_not_confirmed_search_goes_back_to_players(self):
        SnpTeamImport.objects.filter(pk=self.failed.pk).update(auto_confirm=False)
        self.assertRedirects(self.fix_account(), reverse("list_players"), fetch_redirect_response=False)

    def test_a_crash_while_saving_the_team_ends_the_search(self):
        """Si falla al guardar lo encontrado, la búsqueda acaba en error: si no, la app se quedaría en «Cargando tu equipo…»."""
        def found(team_import):
            """SNP responde bien: la búsqueda queda lista para confirmarse."""
            team_import.status = SnpTeamImport.READY
            team_import.save(update_fields=["status"])
            return team_import
        with (mock.patch("players.snp_import.search", side_effect=found),
              mock.patch("players.snp_import.confirm", side_effect=RuntimeError("base de datos")),
              self.assertLogs("players.snp_import", level="ERROR")):
            team_import = snp_import.start_search(self.club, self.admin, auto_confirm=True)
        self.assertEqual(team_import.status, SnpTeamImport.ERROR)
        self.assertTrue(team_import.message)
        self.assertIsNone(snp_import.active_import(self.club))

    def test_password_cannot_be_left_empty_after_a_rejection(self):
        response = self.fix_account(password="")
        self.assertContains(response, "Escribe la contraseña de SNP.")
        self.assertEqual(SnpTeamImport.objects.count(), 1)

    def test_the_same_rejected_password_is_refused(self):
        response = self.fix_account(password="mala")
        self.assertContains(response, "Es la misma contraseña que SNP no aceptó")
        self.assertEqual(SnpTeamImport.objects.count(), 1)

    def test_form_does_not_offer_to_keep_the_rejected_password(self):
        page = self.client.get(reverse("snp_account") + "?edit=1")
        self.assertNotContains(page, "Déjala vacía")

    def test_editing_without_a_rejection_keeps_the_usual_behaviour(self):
        SnpTeamImport.objects.all().delete()
        response = self.fix_account(username="otro", password="")
        self.assertRedirects(response, reverse("snp_account"), fetch_redirect_response=False)
        self.assertEqual(SnpTeamImport.objects.count(), 0)
        self.assertContains(self.client.get(reverse("snp_account") + "?edit=1"), "Déjala vacía")

    def test_when_the_wait_is_not_over_it_says_when(self):
        SnpTeamImport.objects.all().update(created_at=timezone.now())
        with mock.patch("players.snp_import.search_limit", return_value=timezone.now() + timedelta(minutes=1)):
            response = self.fix_account()
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertEqual(SnpTeamImport.objects.count(), 1)
        self.assertContains(self.client.get(reverse("home")), "Podrás volver a buscar tu equipo")


class FailureScreenTests(RecoveryBase):
    """P2, P3 y P4: la pantalla de fallo se corrige y se reintenta aquí, con mensajes llanos y ayuda."""

    def test_welcome_failure_has_an_inline_form_and_plain_messages(self):
        page = self.client.get(reverse("complete_team_welcome", args=[self.failed.public_id]))
        self.assertContains(page, "El usuario o la contraseña de SNP no son correctos")
        self.assertNotContains(page, ACCOUNT_REJECTED_MESSAGE)
        self.assertContains(page, "Corregir y reintentar")
        self.assertContains(page, reverse("snp_account"))
        self.assertContains(page, 'value="capitan"')
        self.assertNotContains(page, "mala")  # la contraseña guardada nunca sale en la página
        self.assertNotContains(page, "Pedir ayuda a Zyra")
        self.assertContains(page, "Seguir sin SNP")

    def test_home_notice_uses_the_plain_message(self):
        page = self.client.get(reverse("home"))
        self.assertContains(page, "El usuario o la contraseña de SNP no son correctos")
        self.assertNotContains(page, "Pedir ayuda a Zyra")

    def test_snp_down_gets_its_own_message_and_a_retry(self):
        SnpTeamImport.objects.all().delete()
        with mock.patch("players.snp_import.scrape_scores", side_effect=SnpTemporaryError("Tiempo agotado")):
            down = snp_import.start_search(self.club, self.admin, auto_confirm=True)
        self.assertEqual(down.error_kind, SnpScrapeError.DOWN)
        SnpTeamImport.objects.filter(pk=down.pk).update(created_at=timezone.now() - timedelta(hours=1))
        page = self.client.get(reverse("complete_team_welcome", args=[down.public_id]))
        self.assertContains(page, "SNP no responde ahora mismo")
        self.assertContains(page, reverse("complete_team_start"))
        self.assertNotContains(page, "Corregir y reintentar")


class SnpDownDoesNotCountTests(RecoveryBase):
    """P5: un fallo de SNP (caído o lento) no suma al bloqueo del club."""

    def test_snp_down_failures_do_not_add_up(self):
        self.club.refresh_from_db()
        before = self.club.snp_import_failures
        for _ in range(snp_import.MAX_FAILED_SEARCHES + 1):
            with mock.patch("players.snp_import.scrape_scores", side_effect=SnpTemporaryError("Tiempo agotado")):
                snp_import.start_search(self.club, self.admin)
        self.club.refresh_from_db()
        self.assertEqual(self.club.snp_import_failures, before)
        self.assertFalse(snp_import.web_blocked(self.club))

    def test_rejections_still_count(self):
        self.club.refresh_from_db()
        self.assertEqual(self.club.snp_import_failures, 1)

    def test_friendly_messages(self):
        self.assertIn("no son correctos", snp_import.friendly_message(SnpScrapeError.ACCOUNT, ACCOUNT_REJECTED_MESSAGE))
        self.assertIn("no responde", snp_import.friendly_message(SnpScrapeError.DOWN, "x"))
        self.assertEqual(snp_import.friendly_message(SnpScrapeError.TEAM, "Texto propio"), "Texto propio")


@override_settings(FIELD_ENCRYPTION_KEY="", SITE_URL="https://zyra.test")
class ReminderTests(RecoveryBase):
    """P6: correo de recuperación a las 24 h y a los 5 días, sin repetir y sin molestar a quien ya lo arregló."""

    def age(self, delta):
        SnpTeamImport.objects.filter(pk=self.failed.pk).update(finished_at=timezone.now() - delta)

    def run_command(self):
        mail.outbox.clear()
        call_command("send_snp_reminders", stdout=mock.MagicMock())
        return [m for m in mail.outbox if "SNP" in m.subject]

    def test_nothing_before_24_hours(self):
        self.age(timedelta(hours=3))
        self.assertEqual(self.run_command(), [])

    def test_first_reminder_after_24_hours_with_a_link_and_no_password(self):
        self.age(timedelta(hours=25))
        sent = self.run_command()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].to, ["cap@example.com"])
        body = sent[0].body
        self.assertIn(f"https://zyra.test{reverse('snp_account')}?en={self.club.competition}&edit=1", body)
        self.assertNotIn("mala", body)
        self.failed.refresh_from_db()
        self.assertEqual(self.failed.reminders_sent, 1)

    def test_second_one_after_five_days_and_never_a_third(self):
        self.age(timedelta(hours=25))
        self.run_command()
        self.assertEqual(self.run_command(), [])  # el mismo día no se repite
        self.age(timedelta(days=6))
        self.assertEqual(len(self.run_command()), 1)
        self.age(timedelta(days=9))
        self.assertEqual(self.run_command(), [])
        self.failed.refresh_from_db()
        self.assertEqual(self.failed.reminders_sent, 2)

    def test_no_reminder_once_the_account_was_corrected(self):
        self.age(timedelta(hours=25))
        account = SnpAccount.objects.get(club=self.club)
        account.password = "otra"
        account.save()
        self.assertEqual(self.run_command(), [])

    def test_no_reminder_when_the_team_was_already_brought(self):
        self.age(timedelta(hours=25))
        SnpTeamImport.objects.create(club=self.club, source=SnpTeamImport.WEB, status=SnpTeamImport.DONE)
        self.assertEqual(self.run_command(), [])

    def test_no_reminder_for_other_failures(self):
        self.age(timedelta(hours=25))
        SnpTeamImport.objects.filter(pk=self.failed.pk).update(error_kind=SnpScrapeError.DOWN)
        self.assertEqual(self.run_command(), [])

    def test_respects_the_daily_email_quota(self):
        self.age(timedelta(hours=25))
        with mock.patch("backoffice.metrics.email_quota", return_value={"remaining": 0}):
            self.assertEqual(self.run_command(), [])


@override_settings(FIELD_ENCRYPTION_KEY="", SNP_IMPORT_INLINE=True)
class LoginCheckTests(TestCase):
    """Comprobación de la cuenta SNP al registrar el club, sin crear nada antes."""

    def post(self, **data):
        return self.client.post(reverse("snp_login_check"), {"username": "capi", "password": "clave", **data})

    def check(self, side_effect=None):
        with mock.patch("players.snp_login.check_login", side_effect=side_effect):
            response = self.post()
        return response, response.json()

    def test_accepted_account(self):
        response, data = self.check()
        self.assertEqual(data["status"], "ok")
        status = self.client.get(reverse("snp_login_check_status", args=[data["id"]]))
        self.assertEqual(status.json(), {"status": "ok"})

    def test_rejected_account(self):
        _response, data = self.check(REJECTED)
        self.assertEqual(data["status"], "rejected")

    def test_snp_down_is_not_a_rejection(self):
        _response, data = self.check(SnpTemporaryError("Tiempo agotado"))
        self.assertEqual(data["status"], "down")

    def test_credentials_are_erased_once_checked(self):
        self.check(REJECTED)
        check = SnpLoginCheck.objects.get()
        self.assertEqual((check.username_encrypted, check.password_encrypted), ("", ""))

    def test_credentials_are_encrypted_while_waiting(self):
        with override_settings(SNP_IMPORT_INLINE=False), mock.patch("players.snp_import._wake_queue"):
            data = self.post().json()
        self.assertEqual(data["status"], "pending")
        check = SnpLoginCheck.objects.get()
        self.assertNotIn("clave", check.password_encrypted + check.username_encrypted)
        with mock.patch("players.snp_login.check_login") as scrape:
            self.assertEqual(snp_login.process_pending(), 1)
        self.assertEqual(scrape.call_args.args, ("capi", "clave"))

    def test_a_check_nobody_picked_up_expires_as_down(self):
        with override_settings(SNP_IMPORT_INLINE=False), mock.patch("players.snp_import._wake_queue"):
            data = self.post().json()
        SnpLoginCheck.objects.update(created_at=timezone.now() - timedelta(minutes=5))
        status = self.client.get(reverse("snp_login_check_status", args=[data["id"]]))
        self.assertEqual(status.json(), {"status": "down"})
        self.assertEqual(SnpLoginCheck.objects.get().password_encrypted, "")

    def test_needs_both_fields(self):
        self.assertEqual(self.post(password="").status_code, 400)
        self.assertEqual(SnpLoginCheck.objects.count(), 0)

    def test_service_off_skips_the_check(self):
        with mock.patch("players.snp_service.is_enabled", return_value=False):
            self.assertEqual(self.post().json(), {"status": "skipped"})
        self.assertEqual(SnpLoginCheck.objects.count(), 0)

    @override_settings(RATE_LIMITS_ENABLED=True)
    def test_rate_limited(self):
        from django.core.cache import cache
        from players.views import SNP_CHECK_LIMIT
        cache.clear()
        with mock.patch("players.snp_login.check_login"):
            for _ in range(SNP_CHECK_LIMIT):
                self.post()
            response = self.post()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["status"], "limited")

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(reverse("snp_login_check")).status_code, 405)

    def test_registration_page_carries_the_check_urls(self):
        page = self.client.get(reverse("register_club"))
        self.assertContains(page, reverse("snp_login_check"))
        self.assertContains(page, reverse("username_check"))
        self.assertContains(page, "Sede")
        self.assertNotContains(page, "Localización")


class UsernameCheckTests(TestCase):
    """Aviso de usuario ya cogido antes de pasar a los datos de SNP."""

    def test_taken_and_free(self):
        User.objects.create_user("Alberto", password=PASSWORD)
        taken = self.client.get(reverse("username_check"), {"username": "alberto"}).json()
        self.assertTrue(taken["taken"])
        self.assertIn("ya existe", taken["message"].lower())
        self.assertEqual(self.client.get(reverse("username_check"), {"username": "otro"}).json()["taken"], False)
        self.assertEqual(self.client.get(reverse("username_check")).json()["taken"], False)

    def test_email_taken_and_free(self):
        """El email ya registrado también se avisa, sin distinguir mayúsculas."""
        User.objects.create_user("Alberto", "alberto@example.com", PASSWORD)
        taken = self.client.get(reverse("username_check"), {"email": "ALBERTO@example.com"}).json()
        self.assertTrue(taken["email_taken"])
        self.assertIn("email", taken["email_message"].lower())
        free = self.client.get(reverse("username_check"), {"email": "otro@example.com"}).json()
        self.assertEqual((free["email_taken"], free["email_message"]), (False, ""))

    def test_post_is_not_allowed(self):
        self.assertEqual(self.client.post(reverse("username_check")).status_code, 405)
