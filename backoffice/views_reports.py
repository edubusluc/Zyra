"""Denuncias de Amigos en el back-office: quién denuncia a quién y por qué, y darlas por revisadas."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from friends import people
from friends.models import FriendProfile, Report

from .audit import audit
from .decorators import staff_required

PAGE_SIZE = 25
OPEN, RESOLVED = "open", "resolved"


@staff_required
def report_list(request):
    """
    Denuncias por revisar o, con ``status=resolved``, las revisadas. De cada persona denunciada, su foto y cuántas personas distintas la
    han denunciado. No enseña sus partidos ni nada de su perfil: para suspenderla o quitarle la foto está su ficha.
    """
    status = RESOLVED if request.GET.get("status") == RESOLVED else OPEN
    found = Report.objects.filter(resolved_at__isnull=status == OPEN).select_related("reported", "reporter")
    page = Paginator(found.order_by("-resolved_at" if status == RESOLVED else "-created_at", "-id"), PAGE_SIZE).get_page(request.GET.get("page"))
    reported = {r.reported_id for r in page}
    names = people.names(reported | {r.reporter_id for r in page})
    photos = {p.user_id: p.photo for p in FriendProfile.objects.filter(user__in=reported) if p.photo}
    reporters = dict(Report.objects.filter(reported__in=reported).values_list("reported").annotate(n=Count("reporter", distinct=True)).order_by())
    rows = [{"report": r, "reported": names[r.reported_id], "reporter": names[r.reporter_id], "photo": photos.get(r.reported_id),
             "reporters": reporters[r.reported_id]} for r in page]
    counts = {OPEN: Report.objects.filter(resolved_at__isnull=True).count(), RESOLVED: Report.objects.filter(resolved_at__isnull=False).count()}
    return render(request, "backoffice/report_list.html", {
        "section": "friend_reports", "status": status, "page": page, "rows": rows,
        "filters": [(OPEN, _("Por revisar"), counts[OPEN]), (RESOLVED, _("Revisadas"), counts[RESOLVED])]})


@staff_required
@require_POST
def report_resolve(request, report_id):
    """Da por revisada una denuncia. Lo que se haya hecho con la cuenta se hace en su ficha y queda en la auditoría aparte."""
    report = get_object_or_404(Report.objects.select_related("reported"), public_id=report_id)
    if report.resolved_at is None:
        report.resolved_at = timezone.now()
        report.save(update_fields=["resolved_at"])
        audit(request, "friend_report.resolve", report, label=report.reported.get_username(), motivo=report.reason)
        messages.success(request, _("Denuncia revisada."))
    target = request.POST.get("next", "")
    return redirect(target if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}) else "backoffice:friend_report_list")
