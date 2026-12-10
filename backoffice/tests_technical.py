"""Tests de «Salud técnica» (``backoffice.technical``): salud por endpoint desde RouteStat, últimos eventos y fallos de SNP."""
import datetime
import json

from django.contrib.auth import get_user_model
from django.core.cache import caches
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from api.errors import ApiError
from core.services import create_club
from players.models import SnpLoginCheck, SnpTeamImport

from . import logins, sentry, technical
from .models import EmailEventStat, EmailLog, ErrorEvent, LoginStat, RouteStat

User = get_user_model()
PASSWORD = "pass-12345"


class EndpointHealthTests(TestCase):
    """Totales, orden, endpoints lentos e histograma."""

    def stat(self, route, platform="web", day=None, **fields):
        """Fila de RouteStat de hoy (o de ``day``); ``b2``, ``b9``… son las cuentas del histograma."""
        RouteStat.objects.create(date=day or timezone.localdate(), platform=platform, route=route, **fields)

    def test_totals_percentages_and_sort_orders(self):
        """Suma peticiones y errores; el orden por defecto pone primero los 5xx, y los otros ordenes cambian la lista."""
        self.stat("home", requests=100, errors_4xx=4, b2=100)
        self.stat("save", requests=50, errors_4xx=1, errors_5xx=5, b2=50)
        self.stat("slow", requests=20, b9=20)
        health = technical.endpoint_health(7)
        self.assertEqual((health["requests"], health["errors_4xx"], health["errors_5xx"]), (170, 5, 5))
        self.assertEqual((health["pct_4xx"], health["pct_5xx"], health["endpoints"]), (2.9, 2.94, 3))
        self.assertEqual([r["route"] for r in health["rows"]], ["save", "home", "slow"])
        self.assertEqual([r["route"] for r in technical.endpoint_health(7, order="req")["rows"]], ["home", "save", "slow"])
        self.assertEqual(technical.endpoint_health(7, order="p95")["rows"][0]["route"], "slow")
        self.assertEqual(health["rows"][0]["error_pct"], 12.0)

    def test_slow_flag_needs_enough_requests(self):
        """Con pocas peticiones, aunque tarden mucho, no se marca como lento; con suficientes, sí."""
        self.stat("few", requests=3, b9=3)
        self.stat("many", requests=30, b9=30)
        health = technical.endpoint_health(7)
        flags = {r["route"]: r["slow"] for r in health["rows"]}
        self.assertEqual(flags, {"few": False, "many": True})
        self.assertEqual(health["slow"], 1)

    def test_platform_and_period_filters(self):
        """Filtra por plataforma y deja fuera los días anteriores al periodo."""
        today = timezone.localdate()
        self.stat("home", "web", requests=5)
        self.stat("api_home", "app", requests=7)
        self.stat("home", "web", day=today - datetime.timedelta(days=3), requests=11)
        self.assertEqual(technical.endpoint_health(7, "app")["requests"], 7)
        self.assertEqual(technical.endpoint_health(1)["requests"], 12)
        self.assertEqual(technical.endpoint_health(7)["requests"], 23)

    def test_histogram_tones_and_empty_period(self):
        """Los cubos lentos salen en ámbar o rojo; sin datos todo es 0 y la lista, vacía."""
        self.stat("x", requests=10, b0=10, b6=5, b8=2)
        hist = technical.endpoint_health(7)["histogram"]
        self.assertEqual(len(hist), 12)
        self.assertEqual((hist[0]["tone"], hist[6]["tone"], hist[8]["tone"]), ("ok", "warn", "bad"))
        self.assertEqual(hist[0]["pct"], 100)
        empty = technical.endpoint_health(7, "app")
        self.assertEqual((empty["requests"], empty["rows"], empty["p95"]), (0, [], 0))


class EventsAndSnpTests(TestCase):
    """Últimos eventos y fallos de SNP agrupados."""

    def setUp(self):
        """Un club para colgar las importaciones."""
        owner = User.objects.create_user("capi", password=PASSWORD)
        self.club = create_club("Club A", "Sevilla", owner, player_name="Capi", player_last_name="Tan")

    def test_recent_events_respect_period_and_limit(self):
        """Devuelve los más recientes primero, hasta el límite, y no los de fuera del periodo."""
        for i in range(7):
            ErrorEvent.objects.create(path=f"/p{i}", method="GET", status=500)
        old = ErrorEvent.objects.create(path="/old", method="GET", status=500)
        ErrorEvent.objects.filter(pk=old.pk).update(created_at=timezone.now() - datetime.timedelta(days=20))
        events = technical.recent_events(7)
        self.assertEqual(len(events), 5)
        self.assertNotIn("/old", [e.path for e in events])
        self.assertEqual(len(technical.recent_events(30, limit=10)), 8)

    def test_snp_failures_group_by_reason(self):
        """Une importaciones con error (por tipo) y comprobaciones rechazadas o caídas; ignora las correctas."""
        for kind in ("account", "account", "down", "team", ""):
            SnpTeamImport.objects.create(club=self.club, status=SnpTeamImport.ERROR, error_kind=kind)
        SnpTeamImport.objects.create(club=self.club, status=SnpTeamImport.DONE)
        SnpLoginCheck.objects.create(status=SnpLoginCheck.REJECTED)
        SnpLoginCheck.objects.create(status=SnpLoginCheck.DOWN)
        SnpLoginCheck.objects.create(status=SnpLoginCheck.OK)
        failures = dict(technical.snp_failures(7))
        self.assertEqual(sum(failures.values()), 7)
        self.assertEqual(failures["Cuenta rechazada por SNP"], 2)
        self.assertEqual(technical.snp_failures(7)[0], ("Cuenta rechazada por SNP", 2))
        self.assertEqual(technical.snp_failures(1)[0][1], 2)


class TechnicalPageTests(TestCase):
    """La página: filtros, valores raros y acceso."""

    def test_page_renders_with_every_filter_and_needs_staff(self):
        """Sirve cualquier periodo, plataforma y orden (los raros caen en los de por defecto) y rechaza a un usuario normal."""
        User.objects.create_user("staff", password=PASSWORD, is_staff=True)
        self.assertNotEqual(self.client.get(reverse("backoffice:technical")).status_code, 200)
        self.client.login(username="staff", password=PASSWORD)
        RouteStat.objects.create(date=timezone.localdate(), platform="app", route="api_home", requests=12, errors_5xx=1, b9=12)
        ErrorEvent.objects.create(path="/api/v1/home/", method="GET", status=500, exception="Boom")
        for query in ("", "?d=1&plat=app&o=p95", "?d=30&plat=web&o=req", "?d=abc&plat=zzz&o=nope", "?d=5"):
            response = self.client.get(reverse("backoffice:technical") + query)
            self.assertContains(response, "Salud técnica")
        response = self.client.get(reverse("backoffice:technical") + "?d=7&plat=app")
        self.assertContains(response, "api_home")
        self.assertContains(response, "Boom")
        self.assertContains(response, "Endpoints lentos")
        self.assertContains(response, "Inicio de sesión por método")


class LoginHealthTests(TestCase):
    """Contadores de inicio de sesión: se suman en cada camino y la página los resume."""

    def count(self, method, outcome, platform=None):
        """Cuenta guardada hoy (de la plataforma, o de todas)."""
        stats = LoginStat.objects.filter(method=method, outcome=outcome)
        if platform:
            stats = stats.filter(platform=platform)
        return sum(s.count for s in stats)

    def test_web_password_login_counts_invalid_ok_and_locked(self):
        """El login de la web suma datos incorrectos, correctos y bloqueados (de plataforma web)."""
        User.objects.create_user("ana", password=PASSWORD)
        self.client.post(reverse("login"), {"username": "ana", "password": "mala"})
        self.client.post(reverse("login"), {"username": "ana", "password": PASSWORD})
        self.assertEqual((self.count("password", "invalid", "web"), self.count("password", "ok", "web")), (1, 1))
        for _ in range(6):
            self.client.post(reverse("login"), {"username": "bob", "password": "x"})
        self.assertGreaterEqual(self.count("password", "locked", "web"), 1)

    def test_api_login_counts_as_app(self):
        """El login de la API (UA de la app) suma a la plataforma app, con datos incorrectos y correcto."""
        User.objects.create_user("ana", password=PASSWORD)
        headers = {"HTTP_USER_AGENT": "ZyraApp/1.0", "content_type": "application/json"}
        url = "/api/v1/auth/login"
        self.client.post(url, {"login": "ana", "password": "mala"}, **headers)
        self.client.post(url, {"login": "ana", "password": PASSWORD}, **headers)
        self.assertEqual((self.count("password", "invalid", "app"), self.count("password", "ok", "app")), (1, 1))

    def test_tracking_counts_ok_and_provider_failure(self):
        """``tracking`` cuenta correcto al terminar y fallo del proveedor si salta ApiError (que se relanza)."""
        with logins.tracking("google"):
            pass
        with self.assertRaises(ApiError):
            with logins.tracking("apple"):
                raise ApiError("invalid_apple_token", "x", 401)
        self.assertEqual((self.count("google", "ok"), self.count("apple", "provider")), (1, 1))

    def test_login_health_summary_and_filters(self):
        """Resume por método, % de fallo, bloqueados y fallos por día; filtra por plataforma y periodo."""
        today = timezone.localdate()
        LoginStat.objects.create(date=today, platform="web", method="password", outcome="ok", count=8)
        LoginStat.objects.create(date=today, platform="web", method="password", outcome="invalid", count=1)
        LoginStat.objects.create(date=today, platform="web", method="password", outcome="locked", count=1)
        LoginStat.objects.create(date=today, platform="app", method="google", outcome="provider", count=2)
        LoginStat.objects.create(date=today, platform="app", method="google", outcome="ok", count=2)
        LoginStat.objects.create(date=today - datetime.timedelta(days=20), platform="web", method="apple", outcome="ok", count=5)
        health = technical.login_health(7)
        self.assertEqual((health["attempts"], health["ok"], health["failed"], health["locked"]), (14, 10, 4, 1))
        by = {r["method"]: r for r in health["rows"]}
        self.assertEqual((by["password"]["fail_pct"], by["google"]["fail_pct"], by["apple"]["fail_pct"]), (20.0, 50.0, None))
        self.assertEqual((health["daily"][-1]["n"], health["daily"][-1]["pct"], len(health["daily"])), (4, 100, 7))
        self.assertEqual(technical.login_health(7, "app")["attempts"], 4)
        self.assertEqual(technical.login_health(30)["attempts"], 19)
        self.assertEqual(len(technical.login_health(30)["daily"]), 14)
        self.assertIsNone(technical.login_health(7, "web")["rows"][2]["fail_pct"])


@override_settings(BREVO_WEBHOOK_TOKEN="clave-de-prueba")
class BrevoWebhookTests(TestCase):
    """Webhook de Brevo: clave, eventos que cuenta, listas y resumen en la página."""

    url = "/backoffice/webhooks/brevo/"

    def post(self, payload, **kwargs):
        """POST en JSON al webhook, con la clave en la URL salvo que se indique otra cosa."""
        kwargs.setdefault("QUERY_STRING", "token=clave-de-prueba")
        return self.client.post(self.url, data=json.dumps(payload), content_type="application/json", **kwargs)

    def test_counts_known_events_and_ignores_the_rest(self):
        """Cuenta entregas, rebotes, bloqueos (también inválidos), spam y bajas; ignora aperturas y clics; sin guardar direcciones."""
        for event in ("delivered", "delivered", "hard_bounce", "soft_bounce", "invalid_email", "blocked", "spam", "unsubscribed",
                      "opened", "click"):
            self.assertEqual(self.post({"event": event, "email": "a@example.com"}).status_code, 200)
        counts = dict(EmailEventStat.objects.values_list("event", "count"))
        self.assertEqual(counts, {"delivered": 2, "hard_bounce": 1, "soft_bounce": 1, "blocked": 2, "spam": 1, "unsubscribed": 1})
        self.assertEqual(self.post([{"event": "delivered"}, {"event": "opened"}, "raro"]).json(), {"counted": 1})

    def test_authentication_by_query_or_bearer_header(self):
        """Sin clave o con otra: 401; vale la clave en ``?token=`` o en ``Authorization: Bearer``."""
        self.assertEqual(self.post({"event": "delivered"}, QUERY_STRING="").status_code, 401)
        self.assertEqual(self.post({"event": "delivered"}, QUERY_STRING="token=otra").status_code, 401)
        self.assertEqual(self.post({"event": "delivered"}, QUERY_STRING="", HTTP_AUTHORIZATION="Bearer clave-de-prueba").status_code, 200)
        self.assertEqual(EmailEventStat.objects.get().count, 1)

    def test_bad_body_and_method(self):
        """Un cuerpo que no es JSON da 400 y un GET no está permitido."""
        response = self.client.post(self.url + "?token=clave-de-prueba", data="no json", content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(self.url + "?token=clave-de-prueba").status_code, 405)

    @override_settings(BREVO_WEBHOOK_TOKEN="")
    def test_without_configured_token_the_webhook_does_not_exist(self):
        """Sin ``BREVO_WEBHOOK_TOKEN`` responde 404 aunque se mande una clave vacía."""
        self.assertEqual(self.post({"event": "delivered"}, QUERY_STRING="token=").status_code, 404)

    def test_email_health_and_page(self):
        """El resumen une lo enviado (EmailLog) con lo informado por Brevo; sin eventos, la página avisa de que falta configurar."""
        User.objects.create_user("staff", password=PASSWORD, is_staff=True)
        self.client.login(username="staff", password=PASSWORD)
        self.assertContains(self.client.get(reverse("backoffice:technical")), "Brevo aún no ha enviado eventos")
        EmailLog.objects.create(to="a@example.com", subject="x", status=EmailLog.SENT)
        EmailLog.objects.create(to="b@example.com", subject="x", status=EmailLog.FAILED)
        today = timezone.localdate()
        EmailEventStat.objects.create(date=today, event="delivered", count=8)
        EmailEventStat.objects.create(date=today, event="hard_bounce", count=1)
        EmailEventStat.objects.create(date=today, event="soft_bounce", count=1)
        EmailEventStat.objects.create(date=today - datetime.timedelta(days=20), event="spam", count=4)
        health = technical.email_health(7)
        self.assertEqual((health["sent"], health["failed"], health["delivered"], health["bounces"], health["spam"], health["total"]),
                         (1, 1, 8, 2, 0, 10))
        self.assertEqual(health["rows"][0]["pct"], 80.0)
        self.assertEqual(technical.email_health(30)["spam"], 4)
        response = self.client.get(reverse("backoffice:technical"))
        self.assertContains(response, "Rebotes (def.+temp.)")
        self.assertNotContains(response, "Brevo aún no ha enviado eventos")


class SentryTests(TestCase):
    """Limpieza de los avisos a Sentry, estado en la página y texto legal."""

    def test_before_send_scrubs_request_and_tags_platform(self):
        """Quita parámetros de URL, cuerpo, cookies y credenciales y etiqueta plataforma y versión de la app."""
        event = {"request": {"url": "https://zyrapadel.com/backoffice/webhooks/brevo/?token=secreto", "query_string": "token=secreto",
                             "data": {"password": "x"}, "cookies": {"sessionid": "y"},
                             "headers": {"Authorization": "Bearer z", "Cookie": "a=b", "User-Agent": "ZyraApp/1.2 (build 34; iOS 17.6; iPhone)",
                                         "Accept": "*/*"}}}
        result = sentry.before_send(event, {})
        request = result["request"]
        self.assertEqual(request["url"], "https://zyrapadel.com/backoffice/webhooks/brevo/")
        self.assertNotIn("query_string", request)
        self.assertNotIn("data", request)
        self.assertNotIn("cookies", request)
        self.assertEqual(sorted(request["headers"]), ["Accept", "User-Agent"])
        self.assertEqual(result["tags"], {"platform": "app", "app_version": "1.2"})
        web = sentry.before_send({"request": {"url": "https://x/", "headers": {"User-Agent": "Mozilla/5.0"}}}, {})
        self.assertEqual(web["tags"], {"platform": "web"})
        self.assertEqual(sentry.before_send({"message": "sin petición"}, {}), {"message": "sin petición"})

    def test_status_page_and_privacy_policy_follow_the_dsn(self):
        """Sin DSN la página dice «Sin configurar» y la política no nombra a Sentry; con DSN, «Activo», el enlace (solo https) y la política lo nombra."""
        User.objects.create_user("staff", password=PASSWORD, is_staff=True)
        ErrorEvent.objects.create(path="/x", method="GET", status=500)
        self.client.login(username="staff", password=PASSWORD)
        response = self.client.get(reverse("backoffice:technical"))
        self.assertContains(response, "Sin configurar")
        self.assertNotContains(self.client.get("/privacidad/"), "Sentry")
        with override_settings(SENTRY_DSN="https://k@o.ingest.sentry.io/1", SENTRY_PROJECT_URL="https://acme.sentry.io/issues/",
                               SENTRY_RELEASE="abc123"):
            response = self.client.get(reverse("backoffice:technical"))
            self.assertContains(response, "Abrir en Sentry")
            self.assertContains(response, "abc123")
            self.assertEqual(technical.sentry_status()["errors_5xx"], 1)
            self.assertContains(self.client.get("/privacidad/"), "Sentry")
        with override_settings(SENTRY_DSN="https://k@o.ingest.sentry.io/1", SENTRY_PROJECT_URL="javascript:alert(1)"):
            self.assertEqual(technical.sentry_status()["url"], "")


@override_settings(BREVO_WEBHOOK_TOKEN="clave-de-prueba", API_AUTH_FAILURES_PER_MINUTE=3, RATE_LIMITS_ENABLED=True)
class BrevoWebhookBruteForceTests(TestCase):
    """Quien prueba claves a ciegas es frenado; las ráfagas legítimas de Brevo no."""

    url = "/backoffice/webhooks/brevo/"

    def setUp(self):
        """Contadores de límite limpios."""
        caches["ratelimit"].clear()

    def post(self, token):
        """POST con un JSON mínimo y la clave dada."""
        return self.client.post(f"{self.url}?token={token}", data="{}", content_type="application/json")

    def test_wrong_keys_are_throttled(self):
        """Tras varios fallos, la IP recibe 429 aunque la clave sea buena."""
        for _ in range(3):
            self.assertEqual(self.post("mala").status_code, 401)
        self.assertEqual(self.post("clave-de-prueba").status_code, 429)

    def test_bursts_with_the_right_key_are_not_limited(self):
        """Más peticiones por minuto que el límite público de la API (30) pasan todas con la clave buena."""
        self.assertTrue(all(self.post("clave-de-prueba").status_code == 200 for _ in range(40)))
