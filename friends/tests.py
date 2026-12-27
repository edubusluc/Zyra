"""Tests de los partidos que apunta una persona y de la frontera con los datos del reloj."""
import ast
import datetime
from pathlib import Path

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase

from backoffice import sql
from friends import services
from friends.models import FriendMatch, FriendMatchPlayer

User = get_user_model()
APP = Path(__file__).resolve().parent
MODELS = list(apps.get_app_config("friends").get_models(include_auto_created=True))


class BoundaryTests(SimpleTestCase):
    """Amigos no puede llegar a los datos de salud de nadie."""

    def test_code_never_imports_performance(self):
        """Ningún módulo de la app importa ``performance``."""
        for path in APP.rglob("*.py"):
            if path.name.startswith("test"):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                self.assertFalse([n for n in names if n.split(".")[0] == "performance"], path)

    def test_models_have_no_way_to_a_recording(self):
        """Desde ninguna tabla de Amigos hay relación, ni de vuelta, con las de Rendimiento."""
        for model in MODELS:
            related = {f.name: f.related_model for f in model._meta.get_fields() if f.related_model}
            self.assertFalse([n for n, m in related.items() if m._meta.app_label == "performance"], model)

    def test_match_fields_are_a_closed_list(self):
        """Un campo nuevo en el partido obliga a pensar si puede compartirse."""
        self.assertEqual({f.name for f in FriendMatch._meta.fields},
                         {"id", "public_id", "creator", "played_on", "start_time", "place", "sets", "version", "created_at", "updated_at"})
        self.assertEqual({f.name for f in FriendMatchPlayer._meta.fields},
                         {"id", "match", "slot", "user", "name", "state", "asked_at", "counted_on", "counted_sets", "proposed_sets",
                          "link_token", "link_expires_at"})

    def test_sql_console_cannot_read_it(self):
        """La consola SQL del back-office no llega a estas tablas."""
        for model in MODELS:
            self.assertIn(model._meta.db_table, sql.HIDDEN_TABLES)


class FriendMatchTests(TestCase):
    """Guardar, cambiar y ver un partido."""
    DAY = datetime.date(2026, 12, 17)

    def setUp(self):
        """Dos cuentas sin equipo."""
        self.user = User.objects.create_user("eva", "eva@example.com", "Clave-Segura-123")
        self.other = User.objects.create_user("leo", "leo@example.com", "Clave-Segura-123")

    def test_save_and_change(self):
        """El partido guarda a cada uno en su puesto; al quitar un nombre su puesto queda libre."""
        match = services.save_match(self.user, self.DAY, [[6, 3], [4, 6]], "Marta", ["Leo", "Dani"])
        self.assertTrue(match.public_id.startswith("FRM"))
        self.assertEqual(list(match.players.values_list("slot", "user", "name")),
                         [(1, self.user.pk, ""), (2, None, "Marta"), (3, None, "Leo"), (4, None, "Dani")])
        same = services.save_match(self.user, self.DAY, [], "", ["Leo"], match=match)
        self.assertEqual((same.pk, same.seen_by(self.user)), (match.pk, {"sets": [], "partner": "", "rivals": ["Leo"]}))

    def test_nothing_to_save(self):
        """Sin resultado ni nombres no se crea partido, y el que había se borra."""
        self.assertIsNone(services.save_match(self.user, self.DAY, [], "", []))
        match = services.save_match(self.user, self.DAY, [[6, 0]], "", [])
        self.assertIsNone(services.save_match(self.user, self.DAY, [], "", [], match=match))
        self.assertFalse(FriendMatch.objects.exists())

    def test_each_player_sees_their_side(self):
        """Un rival que lo aceptó lo ve al revés; antes de aceptarlo no le cuenta, y a quien no lo jugó, tampoco."""
        match = services.save_match(self.user, self.DAY, [[6, 3], [4, 6]], "Marta", ["", "Dani"])
        rival = FriendMatchPlayer.objects.create(match=match, slot=3, user=self.other, state=FriendMatchPlayer.PENDING)
        self.assertIsNone(match.seen_by(self.other))
        rival.count(match)
        rival.save()
        self.assertEqual(match.seen_by(self.other), {"sets": [[3, 6], [6, 4]], "partner": "Dani", "rivals": ["eva", "Marta"]})
        self.assertIsNone(match.seen_by(User.objects.create_user("ana", "ana@example.com", "Clave-Segura-123")))

    def test_one_place_per_person(self):
        """Una cuenta no puede ocupar dos puestos del mismo partido."""
        match = services.save_match(self.user, self.DAY, [[6, 3]], "", [])
        with self.assertRaises(IntegrityError), transaction.atomic():
            FriendMatchPlayer.objects.create(match=match, slot=2, user=self.user)

    def test_names(self):
        """Los nombres salen del partido más reciente al más antiguo y solo de los suyos."""
        services.save_match(self.user, self.DAY, [], "Marta", ["Leo"])
        services.save_match(self.user, self.DAY + datetime.timedelta(days=1), [], "", ["Dani"])
        services.save_match(self.other, self.DAY, [], "Eva", [])
        self.assertEqual(services.names_played_with(self.user), ["Dani", "Marta", "Leo"])

    def test_account_deletion(self):
        """Al borrar la cuenta se borran los partidos que apuntó; si jugó en el de otra persona, su puesto queda sin cuenta."""
        services.save_match(self.user, self.DAY, [[6, 3]], "Marta", [])
        match = services.save_match(self.other, self.DAY, [[6, 1]], "", [])
        FriendMatchPlayer.objects.create(match=match, slot=2, user=self.user)
        self.user.delete()
        self.assertEqual(list(FriendMatch.objects.values_list("pk", flat=True)), [match.pk])
        self.assertIsNone(match.players.get(slot=2).user)
