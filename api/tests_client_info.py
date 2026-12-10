"""Tests de la versión de la app y de iOS que anuncia el User-Agent (``api.client_info``)."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import caches
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from api import tokens
from api.client_info import parse_user_agent

User = get_user_model()


class ParseTests(SimpleTestCase):
    """Lectura tolerante del User-Agent."""

    def test_full_user_agent(self):
        """Versión, build e iOS."""
        self.assertEqual(parse_user_agent("ZyraApp/1.2 (build 34; iOS 17.6; iPhone)"),
                         {"app_version": "1.2", "app_build": "34", "os_version": "17.6"})

    def test_old_and_partial_user_agents(self):
        """``ZyraApp/1.0`` y los formatos antiguos solo informan de lo que traen."""
        self.assertEqual(parse_user_agent("ZyraApp/1.0"), {"app_version": "1.0", "app_build": "", "os_version": ""})
        self.assertEqual(parse_user_agent("ZyraApp/1.0 (iPhone; iOS 18.1)")["os_version"], "18.1")

    def test_other_agents_are_not_the_app(self):
        """Navegadores, vacío y variantes del prefijo no cuentan."""
        for agent in ("Mozilla/5.0", "", None, "Mozilla ZyraApp/1.0", "zyraapp/1.0", "ZyraApp"):
            self.assertIsNone(parse_user_agent(agent), agent)


class RecordClientTests(TestCase):
    """El servidor guarda la versión del dispositivo y solo escribe cuando cambia."""

    def setUp(self):
        """Cuenta con un token y cachés de límites limpias."""
        caches["ratelimit"].clear()
        self.user = User.objects.create_user("ana", "ana@example.com", "pass-12345-x")
        self.device, self.raw = tokens.issue_token(self.user, "iPhone")
        self.url = reverse("api_me")

    def get(self, agent):
        """GET autenticado con el User-Agent dado."""
        return self.client.get(self.url, HTTP_AUTHORIZATION=f"Bearer {self.raw}", HTTP_USER_AGENT=agent)

    def test_request_stores_version_and_ios(self):
        """Una petición con el User-Agent de la app deja versión, build e iOS en el dispositivo."""
        self.assertEqual(self.get("ZyraApp/1.2 (build 34; iOS 17.6; iPhone)").status_code, 200)
        self.device.refresh_from_db()
        self.assertEqual((self.device.app_version, self.device.app_build, self.device.os_version), ("1.2", "34", "17.6"))

    def test_update_changes_version_without_writing_each_request(self):
        """Al actualizar la app cambia la versión; con la misma no se vuelve a escribir."""
        agent = "ZyraApp/1.2 (build 34; iOS 17.6; iPhone)"
        self.get(agent)
        with self.assertNumQueries(self.count_queries(agent)):
            self.get(agent)
        self.get("ZyraApp/1.3 (build 40; iOS 17.6; iPhone)")
        self.device.refresh_from_db()
        self.assertEqual((self.device.app_version, self.device.app_build), ("1.3", "40"))

    def count_queries(self, agent):
        """Consultas de una petición sin cambios de versión (la referencia: otra con el mismo valor)."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as queries:
            self.get(agent)
        self.assertFalse([q for q in queries if q["sql"].startswith("UPDATE") and "app_version" in q["sql"]])
        return len(queries)

    def test_browser_user_agent_changes_nothing(self):
        """Un User-Agent que no es el de la app no toca los datos."""
        self.get("Mozilla/5.0")
        self.device.refresh_from_db()
        self.assertEqual((self.device.app_version, self.device.os_version), ("", ""))
