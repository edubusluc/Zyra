"""
Comprobación del usuario y la contraseña de SNP en el registro del club (``SnpLoginCheck``).

El formulario de registro la pide (``start``), el proceso ``process_snp_imports`` la atiende junto con la cola de
«Completar equipo» (``process_pending``: un solo Chromium a la vez) y el formulario va preguntando (``current``). Así el
capitán sabe al momento si SNP acepta sus datos y no se crea un club con una cuenta que fallará. Las credenciales se
guardan cifradas solo mientras esperan y se borran al terminar; es solo una ayuda, no una barrera: sin comprobar
(servicio apagado, SNP caído, límite de intentos) el registro sigue su camino de siempre.
"""
import datetime
import logging

from django.conf import settings
from django.utils import timezone

from core.crypto import DecryptionError, decrypt, encrypt

from . import snp_service
from .models import SnpLoginCheck
from .scraper import SnpScrapeError, check_login

logger = logging.getLogger(__name__)

# Una comprobación que nadie ha atendido en este tiempo se da por perdida (SNP «no responde»).
STALE_AFTER = datetime.timedelta(seconds=90)
# Las filas ya terminadas se borran pasado este tiempo.
KEEP_FOR = datetime.timedelta(hours=1)


def start(username, password):
    """Pone en cola la comprobación de estos datos y devuelve la ``SnpLoginCheck`` (en test se atiende al momento)."""
    check = SnpLoginCheck.objects.create(username_encrypted=encrypt(username.strip()), password_encrypted=encrypt(password))
    if getattr(settings, "SNP_IMPORT_INLINE", False):  # tests
        run(check)
        check.refresh_from_db()
    else:
        from .snp_import import _wake_queue
        _wake_queue()
    return check


def current(check):
    """La comprobación al día: si sigue en cola pasado ``STALE_AFTER`` se cierra como «SNP no responde» y se borran sus datos."""
    if check.status == SnpLoginCheck.PENDING and timezone.now() - check.created_at > STALE_AFTER:
        SnpLoginCheck.objects.filter(pk=check.pk, status=SnpLoginCheck.PENDING).update(
            status=SnpLoginCheck.DOWN, username_encrypted="", password_encrypted="")
        check.refresh_from_db()
    return check


def run(check):
    """Atiende una comprobación ya cogida: pregunta a SNP, anota el resultado y borra las credenciales. Nunca lanza."""
    try:
        check_login(decrypt(check.username_encrypted), decrypt(check.password_encrypted))
        status = SnpLoginCheck.OK
        snp_service.report_success()
    except DecryptionError:
        status = SnpLoginCheck.DOWN
    except SnpScrapeError as exc:
        if exc.kind == SnpScrapeError.ACCOUNT:
            status = SnpLoginCheck.REJECTED
        else:
            status = SnpLoginCheck.DOWN
            if exc.retryable:
                snp_service.report_failure(str(exc))
    except Exception:
        logger.exception("Ha fallado la comprobación de la cuenta SNP")
        status = SnpLoginCheck.DOWN
    SnpLoginCheck.objects.filter(pk=check.pk).update(status=status, username_encrypted="", password_encrypted="")


def process_pending(max_items=5):
    """
    Atiende las comprobaciones en cola (las más antiguas primero, recientes solo: las que pasaron ``STALE_AFTER`` ya no las
    espera nadie) y borra las viejas. Devuelve cuántas ha hecho.
    """
    SnpLoginCheck.objects.filter(created_at__lt=timezone.now() - KEEP_FOR).delete()
    done = 0
    fresh = timezone.now() - STALE_AFTER
    while done < max_items:
        candidate = SnpLoginCheck.objects.filter(status=SnpLoginCheck.PENDING, started_at__isnull=True,
                                                 created_at__gte=fresh).order_by("created_at").first()
        if candidate is None:
            break
        claimed = SnpLoginCheck.objects.filter(pk=candidate.pk, started_at__isnull=True).update(started_at=timezone.now())
        if claimed:
            run(candidate)
            done += 1
    return done
