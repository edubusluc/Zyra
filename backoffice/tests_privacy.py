"""Tests de los contadores de privacidad (``backoffice.privacy``) y de la página «Privacidad»."""
import datetime
import json

from django.contrib.auth import get_user_model
from django.core.cache import caches
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from api import tokens
from core.models import Membership
from core.services import create_club

from . import privacy
from .metrics import privacy_summary
from .models import PrivacyStat

User = get_user_model()
PASSWORD = "pass-12345-x"


class PrivacyCounterTests(TestCase):
    """Se cuenta al ocurrir, por plataforma, sin guardar quién."""

    def setUp(self):
        """Un club con capitán y un miembro con token de la app."""
        caches["ratelimit"].clear()
        self.captain = User.objects.create_user("capitan", "cap@example.com", PASSWORD)
        self.club = create_club("Club Uno", "Sevilla", self.captain, gender="M")
        self.member = User.objects.create_user("miembro", "mie@example.com", PASSWORD)
        Membership.objects.create(user=self.member, club=self.club, role=Membership.MEMBER)
        _device, self.raw = tokens.issue_token(self.member, "iPhone")

    def count(self, kind, platform):
        """Cifra del mes actual de un tipo y una plataforma (0 si no hay fila)."""
        row = PrivacyStat.objects.filter(month=timezone.localdate().replace(day=1), kind=kind, platform=platform).first()
        return row.count if row else 0

    def test_web_export_is_counted_as_web(self):
        """La descarga de la web suma «web»."""
        self.client.login(username="miembro", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("export_my_data")).status_code, 200)
        self.assertEqual((self.count("data_export", "web"), self.count("data_export", "app")), (1, 0))

    def test_api_export_is_counted_as_app_and_the_limit_is_counted_as_blocked(self):
        """La de la API suma «app»; las que pasan del límite no se descargan y suman como bloqueadas."""
        with override_settings(RATE_LIMITS_ENABLED=True):
            codes = [self.client.get(reverse("api_profile_export"), HTTP_AUTHORIZATION=f"Bearer {self.raw}").status_code
                     for _ in range(7)]
        self.assertEqual(codes, [200] * 5 + [429] * 2)
        self.assertEqual((self.count("data_export", "app"), self.count("export_blocked", "app")), (5, 2))

    def test_web_delete_is_counted_only_when_confirmed(self):
        """Una contraseña mala no cuenta; el borrado confirmado suma «web» y no deja usuario en la fila."""
        self.client.login(username="miembro", password=PASSWORD)
        self.client.post(reverse("delete_account"), {"confirm": "mal"})
        self.assertEqual(self.count("account_deleted", "web"), 0)
        self.client.post(reverse("delete_account"), {"confirm": PASSWORD})
        self.assertFalse(User.objects.filter(username="miembro").exists())
        self.assertEqual(self.count("account_deleted", "web"), 1)
        self.assertEqual({f.name for f in PrivacyStat._meta.get_fields()}, {"id", "month", "platform", "kind", "count"})

    def test_api_delete_is_counted_as_app_and_a_blocked_captain_is_not(self):
        """El borrado de la API suma «app»; el capitán no puede borrarse y no suma."""
        url = reverse("api_account_delete")
        _device, captain_raw = tokens.issue_token(self.captain, "iPad")
        refused = self.client.post(url, json.dumps({"confirm": PASSWORD}), content_type="application/json",
                                   HTTP_AUTHORIZATION=f"Bearer {captain_raw}")
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(self.count("account_deleted", "app"), 0)
        done = self.client.post(url, json.dumps({"confirm": PASSWORD}), content_type="application/json",
                                HTTP_AUTHORIZATION=f"Bearer {self.raw}")
        self.assertEqual(done.status_code, 200)
        self.assertEqual(self.count("account_deleted", "app"), 1)


class PrivacyPageTests(TestCase):
    """Resumen y página."""

    def test_summary_totals_months_and_account_state(self):
        """Suma 12 meses por plataforma, ordena los meses y calcula las cuentas inactivas."""
        today = timezone.localdate()
        this_month = today.replace(day=1)
        last_month = (this_month - datetime.timedelta(days=1)).replace(day=1)
        old = (this_month - datetime.timedelta(days=400)).replace(day=1)
        for month, platform, kind, n in [(this_month, "web", "account_deleted", 2), (last_month, "app", "account_deleted", 1),
                                         (this_month, "app", "data_export", 3), (old, "web", "account_deleted", 9)]:
            PrivacyStat.objects.create(month=month, platform=platform, kind=kind, count=n)
        User.objects.create_user("vieja", "v@example.com", PASSWORD)
        User.objects.filter(username="vieja").update(date_joined=timezone.now() - datetime.timedelta(days=500))
        User.objects.create_user("reciente", "r@example.com", PASSWORD)
        summary = privacy_summary()
        self.assertEqual(summary["totals"]["account_deleted"], {"all": 3, "web": 2, "app": 1})
        self.assertEqual(summary["totals"]["data_export"]["all"], 3)
        self.assertEqual([r["month"] for r in summary["rows"][:2]], [this_month, last_month])
        self.assertEqual(summary["accounts"]["inactive"], 1)
        self.assertEqual(len(summary["chart"]), 6)

    def test_page_needs_staff(self):
        """El personal ve la página; el resto no."""
        self.assertNotEqual(self.client.get(reverse("backoffice:privacy")).status_code, 200)
        User.objects.create_user("staff", password=PASSWORD, is_staff=True)
        self.client.login(username="staff", password=PASSWORD)
        self.assertContains(self.client.get(reverse("backoffice:privacy")), "Qué se guarda y qué no")
