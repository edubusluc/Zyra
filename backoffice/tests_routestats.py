"""Tests de la telemetría por endpoint (``backoffice.routestats``): histograma, buffer, plataforma, errores y panel."""
import datetime
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from . import routestats
from .metrics import route_stats
from .middleware import flush_metrics
from .models import RouteStat

User = get_user_model()


class HistogramTests(SimpleTestCase):
    """Cubos y percentiles."""

    def test_bucket_index_uses_upper_limits(self):
        """Cada tiempo cae en el primer cubo cuya cota lo contiene; lo que pasa de la última va al cubo sin cota."""
        self.assertEqual([routestats.bucket_index(ms) for ms in (0, 25, 26, 1000, 3000, 3001)], [0, 0, 1, 7, 10, 11])

    def test_percentile_interpolates_inside_the_bucket(self):
        """100 peticiones en el cubo de 26-50 ms: p50 a mitad del cubo y p95 casi en su cota."""
        buckets = [0] * routestats.BUCKETS
        buckets[1] = 100
        self.assertEqual(routestats.percentile(buckets, 0.5), 38)
        self.assertEqual(routestats.percentile(buckets, 0.95), 49)
        self.assertEqual(routestats.percentile([0] * routestats.BUCKETS, 0.5), 0)

    def test_percentile_spans_buckets(self):
        """90 rápidas y 10 lentas: p50 en el primer cubo, p95 en el de las lentas."""
        buckets = [0] * routestats.BUCKETS
        buckets[0], buckets[7] = 90, 10
        self.assertLessEqual(routestats.percentile(buckets, 0.5), 25)
        self.assertGreater(routestats.percentile(buckets, 0.95), 750)


class RouteStatsTests(TestCase):
    """Medición real de las peticiones y panel."""

    def setUp(self):
        """Buffer y cachés limpios."""
        from django.core.cache import cache
        cache.clear()
        routestats.route_buffer.take()

    def stat(self, route, platform):
        """Fila de hoy del endpoint y la plataforma."""
        return RouteStat.objects.get(date=timezone.localdate(), route=route, platform=platform)

    def test_web_and_api_requests_are_counted_per_route_and_platform(self):
        """La web cuenta en «web»; la API, en «app»; y los 4xx y desconocidos (404) se anotan."""
        self.client.get(reverse("login"))
        self.client.get("/api/v1/home")  # sin token: 401
        self.client.get("/no-existe-zyra/")
        flush_metrics()
        self.assertEqual(self.stat("login", "web").requests, 1)
        api = self.stat("api_home", "app")
        self.assertEqual((api.requests, api.errors_4xx, api.errors_5xx), (1, 1, 0))
        self.assertEqual(self.stat(routestats.OTHER, "web").errors_4xx, 1)
        self.assertEqual(sum(self.stat("login", "web").buckets), 1)

    def test_flush_adds_to_existing_rows(self):
        """Volcar dos veces suma en la misma fila (varios procesos escriben en ella)."""
        for _ in range(2):
            self.client.get(reverse("login"))
            flush_metrics()
        self.assertEqual(self.stat("login", "web").requests, 2)

    def test_buffer_caps_distinct_keys(self):
        """Pasado el tope de filas distintas, las rutas nuevas se agrupan en «other»."""
        day = timezone.localdate()
        with mock.patch.object(routestats, "MAX_KEYS", 1):
            routestats.route_buffer.add(day, "web", "a", 10, 200)
            routestats.route_buffer.add(day, "web", "b", 10, 200)
        self.assertEqual(sorted(route for _day, _platform, route in routestats.route_buffer.rows), ["a", "other"])

    def test_route_stats_merge_platforms_and_page_shows_them(self):
        """El resumen suma web y app de un endpoint, ordena por peticiones y la página de carga lo muestra."""
        today = timezone.localdate()
        old = today - datetime.timedelta(days=5)
        RouteStat.objects.create(date=today, platform="web", route="home", requests=3, total_ms=300, b2=3)
        RouteStat.objects.create(date=today, platform="app", route="home", requests=1, errors_5xx=1, total_ms=100, b2=1)
        RouteStat.objects.create(date=today, platform="app", route="api_ping", requests=2, total_ms=20, b0=2)
        RouteStat.objects.create(date=old, platform="web", route="viejo", requests=9)
        rows = route_stats(1)
        self.assertEqual([r["route"] for r in rows], ["home", "api_ping"])
        home = rows[0]
        self.assertEqual((home["requests"], home["errors_5xx"], home["avg_ms"], home["error_pct"]), (4, 1, 100, 25.0))
        self.assertEqual([r["route"] for r in route_stats(1, platform="app")], ["api_ping", "home"])
        staff = User.objects.create_user("staff", password="pass-12345", is_staff=True)
        self.client.force_login(staff)
        self.assertContains(self.client.get(reverse("backoffice:load")), "Endpoints más usados hoy")
