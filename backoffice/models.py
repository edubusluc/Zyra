"""
Modelos del back-office: actividad y carga de la web, procesos programados y sus
ejecuciones, consola SQL (consultas guardadas y auditoría) e importaciones de datos.
"""
from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.public_id import PublicIdModel


class UserActivity(models.Model):
    """
    Última vez que cada usuario hizo una petición. Se actualiza como mucho una vez por
    minuto y por usuario (ver ActivityMiddleware) y se borra al cerrar sesión.
    """
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="activity")
    club = models.ForeignKey("core.Club", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    last_seen = models.DateTimeField(db_index=True)
    last_path = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        verbose_name = _("actividad de usuario")
        verbose_name_plural = _("actividad de usuarios")

    def __str__(self):
        """Usuario y fecha de su última petición."""
        return f"{self.user} ({self.last_seen:%Y-%m-%d %H:%M})"


class RequestMetric(models.Model):
    """Peticiones atendidas por la web, agregadas por minuto."""
    minute = models.DateTimeField(unique=True)
    requests = models.PositiveIntegerField(default=0)
    errors = models.PositiveIntegerField(_("errores 5xx"), default=0)
    slow = models.PositiveIntegerField(_("lentas (más de 1 s)"), default=0)
    total_ms = models.PositiveBigIntegerField(default=0)
    max_ms = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-minute"]
        verbose_name = _("métrica de peticiones")
        verbose_name_plural = _("métricas de peticiones")

    @property
    def avg_ms(self):
        """Tiempo medio por petición en ms (0 si no hubo peticiones)."""
        return round(self.total_ms / self.requests) if self.requests else 0

    def __str__(self):
        """Minuto y número de peticiones."""
        return f"{self.minute:%Y-%m-%d %H:%M}: {self.requests}"


class RouteStat(models.Model):
    """
    Peticiones de un día y una plataforma a un endpoint (nombre de la URL, nunca con identificadores): cuántas, errores 4xx y
    5xx, suma de milisegundos y el histograma de tiempos ``b0``-``b11`` (cubos de ``backoffice.routestats.BUCKET_LIMITS``).
    """
    date = models.DateField(db_index=True)
    platform = models.CharField(max_length=7, choices=[("web", _("Web")), ("app", _("App")), ("unknown", _("Sin clasificar"))])
    route = models.CharField(max_length=100)
    requests = models.PositiveIntegerField(default=0)
    errors_4xx = models.PositiveIntegerField(default=0)
    errors_5xx = models.PositiveIntegerField(default=0)
    total_ms = models.PositiveBigIntegerField(default=0)
    b0 = models.PositiveIntegerField(default=0)
    b1 = models.PositiveIntegerField(default=0)
    b2 = models.PositiveIntegerField(default=0)
    b3 = models.PositiveIntegerField(default=0)
    b4 = models.PositiveIntegerField(default=0)
    b5 = models.PositiveIntegerField(default=0)
    b6 = models.PositiveIntegerField(default=0)
    b7 = models.PositiveIntegerField(default=0)
    b8 = models.PositiveIntegerField(default=0)
    b9 = models.PositiveIntegerField(default=0)
    b10 = models.PositiveIntegerField(default=0)
    b11 = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["date", "platform", "route"], name="unique_route_stat")]
        verbose_name = _("métrica por endpoint")
        verbose_name_plural = _("métricas por endpoint")

    @property
    def buckets(self):
        """Histograma de tiempos como lista de 12 cuentas."""
        return [getattr(self, f"b{i}") for i in range(12)]

    def __str__(self):
        """Día, plataforma y ruta."""
        return f"{self.date} {self.platform} {self.route}"


class PrivacyStat(models.Model):
    """
    Contador mensual de privacidad (cuentas borradas, descargas de datos y descargas frenadas por el límite) por plataforma. Es
    un agregado: no guarda usuario, correo ni IP, y por mes para que una cifra pequeña no señale a una persona.
    """
    KINDS = [("account_deleted", _("Cuenta borrada")), ("data_export", _("Descarga de datos")),
             ("export_blocked", _("Descarga frenada por el límite"))]
    PLATFORMS = [("web", _("Web")), ("app", _("App")), ("unknown", _("Sin clasificar"))]

    month = models.DateField(db_index=True)
    platform = models.CharField(max_length=7, choices=PLATFORMS)
    kind = models.CharField(max_length=20, choices=KINDS)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["month", "platform", "kind"], name="unique_privacy_stat")]
        verbose_name = _("contador de privacidad")
        verbose_name_plural = _("contadores de privacidad")

    def __str__(self):
        """Mes, plataforma, tipo y cifra."""
        return f"{self.month:%Y-%m} {self.platform} {self.kind}: {self.count}"


class ScheduledJob(models.Model):
    """
    Estado de un proceso programado. La definición (comando, horario) está en
    backoffice/jobs.py; esta fila se crea sola la primera vez que se ve el proceso.
    """
    name = models.CharField(max_length=100, unique=True)
    enabled = models.BooleanField(_("activo"), default=True)
    next_run_at = models.DateTimeField(null=True, blank=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    # Marca de "en ejecución", para que el mismo proceso no se lance dos veces a la vez.
    running_since = models.DateTimeField(null=True, blank=True)
    # Última señal de vida de la ejecución en marcha (se actualiza cada minuto). Si deja
    # de llegar, el proceso que la ejecutaba ha muerto y se libera la marca.
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    # "Ejecutar ahora" desde el back-office: lo recoge el lanzador en su siguiente pasada.
    run_requested_at = models.DateTimeField(null=True, blank=True)
    run_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    # Datos (JobSpec.params y opciones) con los que se pidió ese "Ejecutar ahora".
    run_requested_args = models.JSONField(default=list, blank=True)
    # Fallos seguidos desde la última ejecución correcta y cuándo se avisó del último: el
    # personal recibe un correo en el primer fallo, recordatorios espaciados y otro al recuperarse.
    consecutive_failures = models.PositiveIntegerField(default=0)
    failure_notified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("proceso programado")
        verbose_name_plural = _("procesos programados")

    @property
    def spec(self):
        """Definición del proceso en backoffice/jobs.py (JobSpec), o None si ya no existe."""
        from .jobs import get_spec
        return get_spec(self.name)

    def __str__(self):
        """Nombre del proceso."""
        return self.name


class JobRun(PublicIdModel):
    """Una ejecución de un proceso programado, con su salida y, si falló, el error."""
    PUBLIC_ID_PREFIX = "RUN"
    RUNNING = "running"
    OK = "ok"
    ERROR = "error"
    STATUSES = [(RUNNING, _("En curso")), (OK, _("Correcta")), (ERROR, _("Con error"))]

    SCHEDULE = "schedule"
    MANUAL = "manual"
    TRIGGERS = [(SCHEDULE, _("Programada")), (MANUAL, _("Manual"))]

    job = models.ForeignKey(ScheduledJob, on_delete=models.CASCADE, related_name="runs")
    trigger = models.CharField(max_length=10, choices=TRIGGERS, default=SCHEDULE)
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    status = models.CharField(max_length=10, choices=STATUSES, default=RUNNING, db_index=True)
    started_at = models.DateTimeField(db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # Datos pedidos al lanzarla a mano (JobSpec.params), que se pasan al comando.
    args = models.JSONField(default=list, blank=True)
    output = models.TextField(blank=True, default="")
    error = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-started_at"]
        verbose_name = _("ejecución de proceso")
        verbose_name_plural = _("ejecuciones de procesos")

    @property
    def duration(self):
        """Cuánto duró la ejecución (timedelta), o None si aún no ha terminado."""
        if self.finished_at:
            return self.finished_at - self.started_at
        return None

    def __str__(self):
        """Proceso, hora de inicio y estado."""
        return f"{self.job} {self.started_at:%Y-%m-%d %H:%M} ({self.get_status_display()})"


class SavedQuery(PublicIdModel):
    """Consulta SQL guardada en la consola, para repetirla o exportarla cuando haga falta."""
    PUBLIC_ID_PREFIX = "QRY"
    name = models.CharField(_("nombre"), max_length=120, unique=True)
    description = models.CharField(_("descripción"), max_length=255, blank=True, default="")
    sql = models.TextField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Exportación programada: el CSV de la consulta se envía por correo al personal indicado.
    EXPORT_EVERY = [("", _("Nunca")), ("daily", _("Cada día")), ("weekly", _("Cada lunes")), ("monthly", _("El día 1"))]
    export_every = models.CharField(max_length=10, choices=EXPORT_EVERY, blank=True, default="")
    export_to = models.CharField(max_length=500, blank=True, default="")
    last_exported_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("consulta guardada")
        verbose_name_plural = _("consultas guardadas")

    def __str__(self):
        """Nombre de la consulta."""
        return self.name


class QueryLog(models.Model):
    """Auditoría: cada consulta lanzada o exportada desde la consola SQL."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    sql = models.TextField()
    exported = models.BooleanField(_("exportada"), default=False)
    row_count = models.PositiveIntegerField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("consulta ejecutada")
        verbose_name_plural = _("consultas ejecutadas")

    def __str__(self):
        """Usuario y hora de la consulta."""
        return f"{self.user} {self.created_at:%Y-%m-%d %H:%M}"


class ImportJob(PublicIdModel):
    """Una importación de datos: el fichero, cómo se emparejaron sus columnas y qué cambió."""
    PUBLIC_ID_PREFIX = "IMP"
    DRAFT = "draft"
    DONE = "done"
    UNDONE = "undone"
    STATUSES = [(DRAFT, _("Sin confirmar")), (DONE, _("Importada")), (UNDONE, _("Deshecha"))]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    club = models.ForeignKey("core.Club", on_delete=models.CASCADE, related_name="+")
    entity = models.CharField(_("objeto"), max_length=20)
    mode = models.CharField(_("modo"), max_length=10)
    filename = models.CharField(max_length=255)
    content = models.TextField()
    mapping = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT)
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    result = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("importación")
        verbose_name_plural = _("importaciones")

    @property
    def entity_spec(self):
        """Definición del objeto importado (importer.Entity), o None si ya no existe."""
        from .importer import ENTITIES
        return ENTITIES.get(self.entity)

    @property
    def mode_label(self):
        """Texto del modo de importación (crear, actualizar o ambos)."""
        from .importer import MODES
        return dict(MODES).get(self.mode, self.mode)

    def __str__(self):
        """Fichero, objeto importado y estado."""
        return f"{self.filename} → {self.entity} ({self.get_status_display()})"


class AccountNoticeLog(models.Model):
    """
    Constancia de lo que el personal hace con las cuentas sin confirmar: cada aviso enviado
    (con el plazo que se dio) y cada eliminación, con fecha y quién lo hizo. Guarda copias del
    usuario y del email porque la cuenta eliminada ya no existe (``user`` queda a nulo).
    """
    WARNING = "warning"
    DELETED = "deleted"
    ACTIONS = [(WARNING, _("Aviso enviado")), (DELETED, _("Cuenta eliminada"))]

    action = models.CharField(max_length=10, choices=ACTIONS)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    username = models.CharField(max_length=150)
    email = models.CharField(max_length=254, blank=True)
    # Cuándo se registró la cuenta, para saber cuánto llevaba sin confirmar.
    joined_at = models.DateTimeField(null=True, blank=True)
    # Solo en los avisos: fecha límite que se comunicó y si el correo llegó a salir.
    deadline_at = models.DateTimeField(null=True, blank=True)
    email_sent = models.BooleanField(default=False)
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    performed_by_name = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("registro de cuentas sin confirmar")
        verbose_name_plural = _("registros de cuentas sin confirmar")

    def __str__(self):
        """Acción, cuenta y fecha."""
        return f"{self.get_action_display()}: {self.username} ({self.created_at:%d/%m/%Y})"


class SchedulerState(models.Model):
    """
    Fila única con la hora de la última pasada del lanzador (``run_scheduler``). El back-office
    avisa de que el lanzador no está en marcha cuando esta marca es antigua o no existe.
    """
    last_pass_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("estado del lanzador")
        verbose_name_plural = _("estado del lanzador")

    def __str__(self):
        """Hora de la última pasada."""
        return f"lanzador: {self.last_pass_at}"


class AuditLog(models.Model):
    """
    Registro de auditoría: qué hizo cada persona del personal en el back-office, sobre qué y
    cuándo. Guarda copias del nombre de usuario y del objeto porque ambos pueden desaparecer.
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    username = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=60, db_index=True)
    object_type = models.CharField(max_length=40, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    object_label = models.CharField(max_length=200, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = _("registro de auditoría")
        verbose_name_plural = _("registros de auditoría")

    def __str__(self):
        """Quién, qué y cuándo."""
        return f"{self.username} {self.action} {self.object_label} ({self.created_at:%Y-%m-%d %H:%M})"


class DailyActivity(models.Model):
    """
    Un usuario activo un día concreto y desde una plataforma (una fila por usuario, día y plataforma): de aquí salen
    los usuarios activos diarios, semanales y mensuales. Una persona que usa la web y la app el mismo día tiene dos filas.
    ``unknown`` son las filas anteriores a que se guardara la plataforma.
    """
    WEB, APP, UNKNOWN = "web", "app", "unknown"
    PLATFORMS = [(WEB, _("Web")), (APP, _("App")), (UNKNOWN, _("Sin clasificar"))]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    date = models.DateField(db_index=True)
    platform = models.CharField(max_length=7, choices=PLATFORMS, default=UNKNOWN)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "date", "platform"], name="unique_daily_activity_platform")]
        verbose_name = _("actividad diaria")
        verbose_name_plural = _("actividad diaria")

    def __str__(self):
        """Usuario, día y plataforma."""
        return f"{self.user} {self.date} {self.platform}"


class SignupInfo(models.Model):
    """
    Cómo y desde dónde se dio de alta una cuenta (la guarda la señal de ``backoffice.signals`` al crear el usuario). Las
    cuentas anteriores no la tienen: el método se deduce de su cuenta de Google o Apple y la plataforma es «sin clasificar».
    """
    METHODS = [("password", _("Contraseña")), ("google", "Google"), ("apple", "Apple")]
    PLATFORMS = [("web", _("Web")), ("app", _("App")), ("unknown", _("Sin clasificar"))]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="signup_info")
    method = models.CharField(max_length=10, choices=METHODS, default="password")
    platform = models.CharField(max_length=7, choices=PLATFORMS, default="unknown")

    class Meta:
        verbose_name = _("alta de usuario")
        verbose_name_plural = _("altas de usuarios")

    def __str__(self):
        """Usuario, método y plataforma."""
        return f"{self.user} {self.method} {self.platform}"


class HealthSample(models.Model):
    """
    Muestra de salud del servidor (la guarda ``check_server_health`` cada 5 minutos): si la web respondió a ``/healthz/`` y en
    cuánto tiempo, lo que tardó la base de datos y el uso de disco, memoria y carga de la máquina. Los valores que no se pudieron
    medir (sin ``SITE_URL``, sin ``/proc`` en Windows) quedan en blanco: nunca se inventan.
    """
    at = models.DateTimeField(db_index=True)
    web_ok = models.BooleanField(null=True, blank=True)
    web_ms = models.PositiveIntegerField(null=True, blank=True)
    db_ms = models.PositiveIntegerField(null=True, blank=True)
    disk_used_pct = models.FloatField(null=True, blank=True)
    disk_free_mb = models.PositiveBigIntegerField(null=True, blank=True)
    mem_used_pct = models.FloatField(null=True, blank=True)
    load_1m = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["-at"]
        verbose_name = _("muestra de salud del servidor")
        verbose_name_plural = _("muestras de salud del servidor")

    def __str__(self):
        """Hora y si la web respondió."""
        return f"{self.at:%Y-%m-%d %H:%M} {'ok' if self.web_ok else 'caída' if self.web_ok is False else '—'}"


class DailyMetric(models.Model):
    """Resumen de un día (lo guarda ``snapshot_daily_metrics`` cada noche) para ver tendencias sin recalcular."""
    date = models.DateField(unique=True)
    clubs = models.PositiveIntegerField(default=0)
    users = models.PositiveIntegerField(default=0)
    users_without_club = models.PositiveIntegerField(default=0)
    dau = models.PositiveIntegerField(default=0)
    wau = models.PositiveIntegerField(default=0)
    mau = models.PositiveIntegerField(default=0)
    # Usuarios activos por plataforma (los totales dau/wau/mau son personas distintas; ``*_both`` usan web y app).
    dau_web = models.PositiveIntegerField(default=0)
    dau_app = models.PositiveIntegerField(default=0)
    dau_both = models.PositiveIntegerField(default=0)
    wau_web = models.PositiveIntegerField(default=0)
    wau_app = models.PositiveIntegerField(default=0)
    wau_both = models.PositiveIntegerField(default=0)
    mau_web = models.PositiveIntegerField(default=0)
    mau_app = models.PositiveIntegerField(default=0)
    mau_both = models.PositiveIntegerField(default=0)
    active_clubs = models.PositiveIntegerField(default=0)
    matches = models.PositiveIntegerField(default=0)
    calls = models.PositiveIntegerField(default=0)
    reports_sent = models.PositiveIntegerField(default=0)
    requests = models.PositiveIntegerField(default=0)
    errors_5xx = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-date"]
        verbose_name = _("resumen diario")
        verbose_name_plural = _("resúmenes diarios")

    def __str__(self):
        """Día del resumen."""
        return f"{self.date}"


class ErrorEvent(models.Model):
    """Petición que terminó en error 500 o que tardó demasiado: ruta, excepción y usuario, para saber qué falla."""
    path = models.CharField(max_length=200)
    method = models.CharField(max_length=10)
    status = models.PositiveSmallIntegerField()
    duration_ms = models.PositiveIntegerField(default=0)
    exception = models.CharField(max_length=300, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = _("evento de error o lentitud")
        verbose_name_plural = _("eventos de error o lentitud")

    def __str__(self):
        """Ruta, código y hora."""
        return f"{self.status} {self.path} ({self.created_at:%Y-%m-%d %H:%M})"


class ClubCrm(models.Model):
    """Ficha de seguimiento comercial de un club: etapa del ciclo y persona de contacto."""
    TRIAL, ACTIVE, AT_RISK, CHURNED = "trial", "active", "at_risk", "churned"
    LIFECYCLES = [(TRIAL, _("En prueba")), (ACTIVE, _("Activo")), (AT_RISK, _("En riesgo")), (CHURNED, _("Baja"))]

    club = models.OneToOneField("core.Club", on_delete=models.CASCADE, related_name="crm")
    lifecycle = models.CharField(_("etapa"), max_length=10, choices=LIFECYCLES, default=TRIAL)
    contact_name = models.CharField(_("persona de contacto"), max_length=120, blank=True)
    contact_email = models.EmailField(_("email de contacto"), blank=True)
    contact_phone = models.CharField(_("teléfono"), max_length=40, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("ficha CRM de club")
        verbose_name_plural = _("fichas CRM de clubes")

    def __str__(self):
        """Club y etapa."""
        return f"{self.club} · {self.get_lifecycle_display()}"


class ClubNote(models.Model):
    """Nota interna del personal sobre un club (llamadas, acuerdos, incidencias)."""
    club = models.ForeignKey("core.Club", on_delete=models.CASCADE, related_name="crm_notes")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    author_name = models.CharField(max_length=150, blank=True)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = _("nota de club")
        verbose_name_plural = _("notas de clubes")

    def __str__(self):
        """Club y fecha."""
        return f"{self.club} {self.created_at:%Y-%m-%d}"


class FollowUpTask(models.Model):
    """Tarea de seguimiento con fecha («escribir al capitán el lunes»), opcionalmente de un club."""
    club = models.ForeignKey("core.Club", on_delete=models.CASCADE, null=True, blank=True, related_name="crm_tasks")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    title = models.CharField(_("tarea"), max_length=200)
    due_date = models.DateField(_("fecha"), db_index=True)
    done_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "id"]
        verbose_name = _("tarea de seguimiento")
        verbose_name_plural = _("tareas de seguimiento")

    def __str__(self):
        """Título y fecha."""
        return f"{self.title} ({self.due_date})"


class EmailLog(models.Model):
    """Cada correo que la web intenta enviar (lo anota el backend de correo): destinatario, asunto y si salió."""
    SENT, FAILED = "sent", "failed"
    STATUSES = [(SENT, _("Enviado")), (FAILED, _("Fallido"))]

    to = models.CharField(max_length=500)
    subject = models.CharField(max_length=300)
    kind = models.CharField(max_length=40, blank=True, db_index=True)
    status = models.CharField(max_length=10, choices=STATUSES, db_index=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = _("correo enviado")
        verbose_name_plural = _("correos enviados")

    def __str__(self):
        """Destinatario, asunto y estado."""
        return f"{self.to}: {self.subject} ({self.get_status_display()})"


class AlertState(models.Model):
    """Estado de una alerta al personal (para avisar al empezar y al terminar, no en cada pasada)."""
    name = models.CharField(max_length=60, unique=True)
    active = models.BooleanField(default=False)
    since = models.DateTimeField(null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("estado de alerta")
        verbose_name_plural = _("estados de alertas")

    def __str__(self):
        """Nombre y si está activa."""
        return f"{self.name}: {'activa' if self.active else 'resuelta'}"


class MassEmail(PublicIdModel):
    """
    Correo del personal a varios usuarios, en cola: se guarda con un ``MassEmailRecipient`` por destinatario y el
    proceso ``send_mass_emails`` lo envía respetando el cupo diario (reanudable: no repite a quien ya lo recibió).
    """
    PUBLIC_ID_PREFIX = "MEM"
    PENDING, DONE, CANCELLED = "pending", "done", "cancelled"
    STATUSES = [(PENDING, _("En cola")), (DONE, _("Terminado")), (CANCELLED, _("Cancelado"))]

    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    subject = models.CharField(max_length=200)
    body_html = models.TextField()
    reply_to = models.EmailField(blank=True)
    audience = models.CharField(max_length=20)
    status = models.CharField(max_length=10, choices=STATUSES, default=PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        """Asunto y estado."""
        return f"{self.subject} ({self.get_status_display()})"

    def count(self, status):
        """Destinatarios en ese estado."""
        return self.recipients.filter(status=status).count()


class MassEmailRecipient(models.Model):
    """Un destinatario de un ``MassEmail`` con los datos para personalizar su correo y el resultado del envío."""
    PENDING, SENT, FAILED = "pending", "sent", "failed"
    STATUSES = [(PENDING, _("Pendiente")), (SENT, _("Enviado")), (FAILED, _("Fallido"))]

    mass = models.ForeignKey(MassEmail, on_delete=models.CASCADE, related_name="recipients")
    email = models.EmailField()
    name = models.CharField(max_length=200, blank=True)
    club = models.CharField(max_length=200, blank=True)
    user_id = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default=PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["mass", "email"], name="unique_mass_email_recipient")]
        indexes = [models.Index(fields=["mass", "status"])]

    def __str__(self):
        """Destinatario y estado."""
        return f"{self.email} ({self.get_status_display()})"


class LoginStat(models.Model):
    """
    Contador diario de inicios de sesión por método y plataforma: correctos, con datos incorrectos, bloqueados por el freno
    de intentos y fallos de Google o Apple. Es un agregado: no guarda usuario, correo ni IP.
    """
    OK, INVALID, LOCKED, PROVIDER = "ok", "invalid", "locked", "provider"
    OUTCOMES = [(OK, _("Correcto")), (INVALID, _("Datos incorrectos")), (LOCKED, _("Bloqueado por intentos")),
                (PROVIDER, _("Fallo de Google o Apple"))]
    METHODS = [("password", _("Contraseña")), ("google", "Google"), ("apple", "Apple")]
    PLATFORMS = [("web", _("Web")), ("app", _("App")), ("unknown", _("Sin clasificar"))]

    date = models.DateField(db_index=True)
    platform = models.CharField(max_length=7, choices=PLATFORMS)
    method = models.CharField(max_length=10, choices=METHODS)
    outcome = models.CharField(max_length=10, choices=OUTCOMES)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["date", "platform", "method", "outcome"], name="unique_login_stat")]
        verbose_name = _("contador de inicios de sesión")
        verbose_name_plural = _("contadores de inicios de sesión")

    def __str__(self):
        """Día, plataforma, método, resultado y cifra."""
        return f"{self.date} {self.platform} {self.method} {self.outcome}: {self.count}"


class EmailEventStat(models.Model):
    """
    Contador diario de lo que Brevo informa de los correos (entregados, rebotes, bloqueados, spam, bajas), por tipo de evento.
    Es un agregado: no guarda direcciones, asuntos ni aperturas o clics.
    """
    EVENTS = [("delivered", _("Entregado")), ("hard_bounce", _("Rebote definitivo")), ("soft_bounce", _("Rebote temporal")),
              ("blocked", _("Bloqueado")), ("spam", _("Spam")), ("unsubscribed", _("Baja"))]

    date = models.DateField(db_index=True)
    event = models.CharField(max_length=15, choices=EVENTS)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["date", "event"], name="unique_email_event_stat")]
        verbose_name = _("contador de eventos de correo")
        verbose_name_plural = _("contadores de eventos de correo")

    def __str__(self):
        """Día, evento y cifra."""
        return f"{self.date} {self.event}: {self.count}"


class MaintenanceWindow(models.Model):
    """
    Periodo de mantenimiento: mientras está en curso, solo el personal del back-office puede usar Zyra y el resto ve «No disponible».
    Termina al llegar ``ends_at`` (vacío = hasta que alguien lo termine a mano) o al marcar ``ended_at``. Una ventana con
    ``starts_at`` futuro está programada. Es también el historial de mantenimientos.
    """
    starts_at = models.DateTimeField(db_index=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    message = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["-starts_at", "-id"]
        verbose_name = _("periodo de mantenimiento")
        verbose_name_plural = _("periodos de mantenimiento")

    def __str__(self):
        """Desde, hasta y mensaje."""
        return f"{self.starts_at:%Y-%m-%d %H:%M} → {self.ends_at:%Y-%m-%d %H:%M}" if self.ends_at else f"{self.starts_at:%Y-%m-%d %H:%M} →"
