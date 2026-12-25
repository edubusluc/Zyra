"""
Comando ``send_snp_reminders``: correo de recuperación a los capitanes que se quedaron con la cuenta SNP rechazada.

El primero sale a las 24 h del fallo y el segundo (y último) a los 5 días, solo si SNP rechazó la cuenta, nadie la ha
corregido desde entonces y no hay una búsqueda hecha ni en curso. Respeta el cupo diario de correos (deja la reserva
de los avisos de la web). Lo lanza el programador una vez al día (``backoffice/jobs.py``).
"""
import datetime

from django.conf import settings
from django.core.management.base import BaseCommand
from django.urls import reverse
from django.utils import timezone

from core.emails import club_admins, send_snp_reminder_email
from core.models import Club
from players.models import SnpAccount, SnpTeamImport
from players.scraper import SnpScrapeError

FIRST_AFTER = datetime.timedelta(hours=24)
SECOND_AFTER = datetime.timedelta(days=5)
# Un fallo más viejo que esto ya no merece correo.
GIVE_UP_AFTER = datetime.timedelta(days=30)


def due_imports(now=None):
    """Las búsquedas fallidas por cuenta SNP a las que toca un recordatorio (la última de cada club)."""
    now = now or timezone.now()
    due = []
    clubs = Club.objects.live().filter(snp_account__isnull=False)
    for club in clubs:
        latest = SnpTeamImport.objects.filter(club=club, source=SnpTeamImport.WEB).order_by("-created_at").first()
        if not latest or latest.status != SnpTeamImport.ERROR or latest.error_kind != SnpScrapeError.ACCOUNT:
            continue
        if latest.reminders_sent >= 2 or not latest.finished_at or now - latest.finished_at > GIVE_UP_AFTER:
            continue
        account = SnpAccount.objects.filter(club=club).first()
        if account is None or account.updated_at > latest.created_at:
            continue  # ya la corrigió: no hace falta insistir
        wait = FIRST_AFTER if latest.reminders_sent == 0 else SECOND_AFTER
        if now - latest.finished_at >= wait:
            due.append(latest)
    return due


class Command(BaseCommand):
    """Envía los recordatorios de cuenta SNP rechazada que toquen."""
    help = "Recuerda por correo al capitán que corrija su cuenta SNP rechazada (a las 24 h y a los 5 días)."

    def handle(self, *args, **options):
        """Envía hasta donde llegue el cupo de correos y anota cada envío en la búsqueda."""
        from backoffice.metrics import email_quota
        room = max(email_quota()["remaining"] - settings.EMAIL_MASS_RESERVE, 0)
        sent = 0
        for team_import in due_imports():
            admins = [a for a in club_admins(team_import.club) if a.email]
            if admins and room >= len(admins) and self.remind(team_import, admins):
                sent += 1
                room -= len(admins)
        self.stdout.write(f"Recordatorios enviados: {sent}." if sent else "Sin recordatorios que enviar.")

    @staticmethod
    def remind(team_import, admins):
        """Envía el recordatorio a los capitanes y, si salió a alguno, lo anota; devuelve si salió."""
        club = team_import.club
        path = f"{reverse('snp_account')}?en={club.competition}&edit=1"
        url = settings.SITE_URL.rstrip("/") + path
        second = team_import.reminders_sent == 1
        delivered = False
        for admin in admins:
            if send_snp_reminder_email(admin, club, url, second=second):
                delivered = True
        if not delivered:
            return False
        team_import.reminders_sent += 1
        team_import.save(update_fields=["reminders_sent"])
        return True
