"""Modelos de convocatorias y del envío de su informe PDF a los capitanes."""
from django.db import models
from django.utils.translation import gettext_lazy as _
from core.public_id import PublicIdModel
from players.models import Player
from match.models import Match

# Create your models here.
class Call(PublicIdModel):
    """
    Convocatoria de un partido (una por partido): los jugadores que se han apuntado.
    Mientras ``draft_mode`` es True sigue abierta.
    """
    PUBLIC_ID_PREFIX = "CAL"
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name='match')
    players = models.ManyToManyField(Player, related_name='calls')
    draft_mode = models.BooleanField(default=True)

    class Meta:
        unique_together = ('match',)

    def __str__(self):
        """«Local vs Visitante»."""
        return f"{self.match.local_name} vs {self.match.visiting_name}"


class ReportDelivery(PublicIdModel):
    """
    Envío del informe PDF de una convocatoria a un capitán del club (uno por
    destinatario). Hace de cola: al cerrar la convocatoria se intenta enviar al momento
    y, si falla, el proceso ``send_call_reports`` lo reintenta con esperas crecientes.
    """
    PUBLIC_ID_PREFIX = "RPD"
    PENDING, SENT, FAILED = "pending", "sent", "failed"
    STATUS_CHOICES = [(PENDING, _("Pendiente")), (SENT, _("Enviado")), (FAILED, _("Fallido"))]

    call = models.ForeignKey(Call, on_delete=models.CASCADE, related_name="report_deliveries")
    email = models.EmailField()
    # A quién le llegan las respuestas: quien cerró la convocatoria.
    reply_to = models.EmailField(blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["call", "email"], name="unique_report_delivery")]
        indexes = [models.Index(fields=["status", "next_attempt_at"])]

    def __str__(self):
        """Convocatoria, destinatario y estado del envío."""
        return f"Informe de {self.call} a {self.email} ({self.get_status_display()})"


class Availability(models.Model):
    """
    Respuesta de un jugador al enlace de disponibilidad de un enfrentamiento: Sí, No o Aún no sé
    (con un comentario opcional solo en «Aún no sé»). Es solo disponibilidad: la alineación la hace
    el capitán o un gestor. Una fila por enfrentamiento y jugador; cambiar la fecha o la hora del
    enfrentamiento no la borra.
    """
    YES, NO, MAYBE = "yes", "no", "maybe"
    ANSWERS = [(YES, _("Sí")), (NO, _("No")), (MAYBE, _("Pendiente"))]
    MAX_COMMENT = 200

    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="availabilities")
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="availabilities")
    answer = models.CharField(max_length=5, choices=ANSWERS)
    comment = models.CharField(max_length=MAX_COMMENT, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["match", "player"], name="unique_availability_match_player")]

    def __str__(self):
        """Jugador, enfrentamiento y respuesta."""
        return f"{self.player} · {self.match} · {self.get_answer_display()}"


class PairingAnalysis(models.Model):
    """
    Análisis de parejas de una convocatoria cerrada (``match.pairing.engine``): alineación recomendada, alternativas y
    los datos con los que se decidió. Se calcula al cerrar la convocatoria y se vuelve a calcular si cambian los
    convocados; se borra al reabrirla. El informe, la pantalla de parejas y la app leen siempre esta fila, así que
    muestran lo mismo aunque después cambien los puntos SNP.
    """
    call = models.OneToOneField(Call, on_delete=models.CASCADE, related_name="pairing_analysis")
    engine_version = models.PositiveSmallIntegerField()
    rules_version = models.CharField(max_length=30, blank=True)
    inputs_hash = models.CharField(max_length=64)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        """Convocatoria y versión del motor."""
        return f"Análisis de {self.call} (motor {self.engine_version})"
