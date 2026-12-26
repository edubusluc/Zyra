"""Tests de ``GET/PUT /api/v1/teams/<id>/own-team`` (edición del equipo propio)."""
import base64
import io
from unittest import mock

from django.urls import reverse
from PIL import Image

from core.models import Membership, PhotoCheck
from core.moderation import Moderation
from team.models import divisions_for

from .tests_notices import NoticesBase


class OwnTeamApiTests(NoticesBase):
    """Capitán y gestores; mismos errores que el formulario de la web."""

    def setUp(self):
        """El equipo propio con categoría, país y división (el formulario las exige)."""
        super().setUp()
        team = self.club.own_team
        team.gender, team.country, team.division = "M", "ES", divisions_for(self.club.rules)[0][0]
        team.save()

    def url(self):
        """Ruta del equipo propio."""
        return reverse("api_own_team", args=[self.club.public_id])

    def put(self, body, token=None):
        """PUT con token (capitán por defecto)."""
        return self.client.put(self.url(), body, content_type="application/json",
                               HTTP_AUTHORIZATION=f"Bearer {token or self.captain_token}")

    def test_get(self):
        """Enseña el equipo propio y las opciones."""
        data = self.client.get(self.url(), HTTP_AUTHORIZATION=f"Bearer {self.captain_token}").json()
        self.assertEqual(data["name"], self.club.own_team.name)
        self.assertTrue(data["countries"] and data["divisions"] and data["genders"])

    def test_player_forbidden(self):
        """Una jugadora sin rol recibe 403."""
        self.assertEqual(self.client.get(self.url(), HTTP_AUTHORIZATION=f"Bearer {self.token}").status_code, 403)
        self.assertEqual(self.put({"name": "X"}, self.token).status_code, 403)

    def test_manager_can_edit(self):
        """Un gestor también edita el equipo propio (la web lo permite: ``club_manager_required``)."""
        Membership.objects.filter(user=self.marta, club=self.club).update(role=Membership.MANAGER)
        self.assertEqual(self.put({"name": "Norte B"}, self.token).status_code, 200)

    def test_update(self):
        """Cambia nombre y sede; el resto se conserva."""
        team = self.club.own_team
        division = team.division
        r = self.put({"name": "Norte A", "location": "Pabellón Sur", "default_time": "20:30"})
        self.assertEqual(r.status_code, 200, r.content)
        team.refresh_from_db()
        self.assertEqual((team.name, team.location, f"{team.default_time:%H:%M}", team.division), ("Norte A", "Pabellón Sur", "20:30", division))
        self.assertEqual(r.json()["name"], "Norte A")

    def test_validation(self):
        """Un nombre vacío o una división inválida da 400 con ``fields``."""
        r = self.put({"name": "", "division": "zzz"})
        self.assertEqual((r.status_code, r.json()["error"]), (400, "validation_error"))
        self.assertIn("name", r.json()["fields"])
        self.assertIn("division", r.json()["fields"])

    def test_photo(self):
        """Capitán y gestor cambian la foto: conserva la transparencia, y guardar sin ``photo`` no la toca."""
        Membership.objects.filter(user=self.marta, club=self.club).update(role=Membership.MANAGER)
        buffer = io.BytesIO()
        Image.new("RGBA", (64, 64), (0, 128, 0, 0)).save(buffer, "PNG")
        photo = base64.b64encode(buffer.getvalue()).decode()
        team = self.club.own_team
        seen = set()
        for token in (self.captain_token, self.token):
            with mock.patch("core.moderation.moderate", return_value=Moderation(PhotoCheck.APPROVED)):
                r = self.put({"photo": photo}, token)
            self.assertEqual(r.status_code, 200, r.content)
            team.refresh_from_db()
            self.assertEqual(r.json()["photo"], team.photo.url)
            seen.add(team.photo.name)
        self.assertEqual(len(seen), 2)
        self.assertEqual(PhotoCheck.objects.latest("pk").uploaded_by, self.marta)
        with team.photo.open() as saved, Image.open(saved) as image:
            self.assertEqual(image.mode, "RGBA")
        self.assertEqual(self.put({"name": "Norte C"}).json()["photo"], team.photo.url)

    def test_bad_photo(self):
        """Lo que no es una imagen da error en ``photo`` y no cambia nada."""
        for bad in ("###", base64.b64encode(b"no soy una imagen").decode()):
            r = self.put({"name": "Otro", "photo": bad})
            self.assertEqual(r.status_code, 400)
            self.assertIn("photo", r.json()["fields"])
        self.assertNotEqual(self.club.own_team.__class__.objects.get(pk=self.club.own_team.pk).name, "Otro")
