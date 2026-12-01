"""
PDF del informe mensual de una cuenta, con el mismo estilo que el informe de convocatoria
(fondo oscuro, acento lima): indicadores del mes, forma, sets, % de victorias de los últimos meses,
evolución de puntos SNP, convocatorias, parejas y el detalle de sus partidos (los que no caben se
cuentan en una nota). Con fichas en varios equipos (SNP y LAPI) es un único informe conjunto: los
partidos se suman y el resto se reparte por competición, sin sumar nunca puntos entre ellas.
"""
import io

from django.utils.formats import date_format
from django.utils.translation import gettext as _, pgettext
from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, KeepTogether, Paragraph, Spacer, Table, TableStyle

from data_analyse.comparison import SET_ROWS
from .monthly_report import CALL_ABSENT, CALL_BENCHED, CALL_PLAYED, MAX_CALL_ROWS, MAX_GAME_ROWS
from .report_pdf import (
    draw_made_with, draw_page_header, BOTTOM_MARGIN, CONTENT_W, GUTTER, HEADING_GAP, MARGIN, PAGE_H, PAGE_W,
    BORDER, LIME, MUTED, SECTION_GAP, TOP_MARGIN, _data_table, _fit, _kpis, _panel, _pips, _record, _register_fonts,
    _streak_label, _styles, esc,
)
from core.models import REPORT_SCOPE_COMPETITIVE


def month_label(month):
    """Mes y año en el idioma activo, p. ej. «septiembre de 2026»."""
    return date_format(month, "F Y")


def report_filename(report):
    """Nombre del PDF, p. ej. 'informe-mensual-2026-09.pdf' (uno por cuenta, con una o varias competiciones)."""
    return f"informe-mensual-{report['month']:%Y-%m}.pdf"


def scope_label(report):
    """Qué partidos cuenta el informe, en una frase."""
    if report["scope"] == REPORT_SCOPE_COMPETITIVE:
        return _("Solo partidos competitivos")
    return _("Todos los partidos, amistosos incluidos")


def _heading(reports):
    """Texto de la cabecera: club y competición; con varias, las competiciones juntas."""
    if len(reports) > 1:
        return " + ".join(str(r["club"].rules.name) for r in reports)
    return f"{reports[0]['club'].name} · {reports[0]['club'].rules.name}"


def _on_page(canvas, doc, reports):
    """Fondo, cabecera (logo, club y mes) y pie del informe mensual."""
    canvas.saveState()
    draw_page_header(canvas, _heading(reports), month_label(reports[0]["month"]).upper())
    canvas.setFont("Archivo", 7)
    canvas.drawString(MARGIN, 8 * mm, _("Informe mensual automático · Zyra"))
    draw_made_with(canvas, PAGE_W - MARGIN, align="right")
    canvas.restoreState()


def _sets_text(sets):
    """'6-4 3-6 10-8' a partir de los sets propios (propios-rival)."""
    return " ".join(f"{own}-{rival}" for own, rival in sets)


def _rate(rate):
    """'2V-1D' de un tipo de situación; vacío si no se ha dado."""
    return f"{rate['wins']}V-{rate['losses']}D" if rate["total"] else ""


def _score(value):
    """Puntos SNP con separador de miles («68 500»)."""
    return f"{value:,.0f}".replace(",", " ")


def _snp_chart(points, width, height=34 * mm):
    """
    Gráfica de la evolución de los puntos SNP del mes (línea lima sobre rejilla tenue).

    ``points`` es [(fecha, puntos)] ordenado. Con un solo punto dibuja solo el punto. El eje
    vertical va de mínimo a máximo (con un margen) y el horizontal, de la primera a la
    última fecha del mes con datos.
    """
    drawing = Drawing(width, height)
    left, right, bottom, top = 30, 8, 14, 6
    plot_w, plot_h = width - left - right, height - bottom - top
    values = [score for _date, score in points]
    low, high = min(values), max(values)
    pad = (high - low) * 0.1 or max(abs(high) * 0.01, 1)
    low, high = low - pad, high + pad
    first, last = points[0][0], points[-1][0]
    span = max((last - first).days, 1)

    def x(day):
        """Posición horizontal de una fecha."""
        return left + (plot_w / 2 if last == first else (day - first).days / span * plot_w)

    def y(score):
        """Posición vertical de unos puntos."""
        return bottom + (score - low) / (high - low) * plot_h

    for frac in (0, 0.5, 1):
        level = low + (high - low) * frac
        drawing.add(Line(left, y(level), left + plot_w, y(level), strokeColor=BORDER, strokeWidth=0.4))
        drawing.add(String(left - 4, y(level) - 2.5, _score(level), fontName="Archivo", fontSize=6.5,
                           fillColor=MUTED, textAnchor="end"))
    if len(points) > 1:
        drawing.add(PolyLine([c for d, sc in points for c in (x(d), y(sc))], strokeColor=LIME, strokeWidth=1.6))
    for day, score in points:
        drawing.add(Circle(x(day), y(score), 2, fillColor=LIME, strokeColor=LIME))
    drawing.add(String(left, 3, f"{first:%d/%m}", fontName="Archivo", fontSize=6.5, fillColor=MUTED))
    if last != first:
        drawing.add(String(left + plot_w, 3, f"{last:%d/%m}", fontName="Archivo", fontSize=6.5,
                           fillColor=MUTED, textAnchor="end"))
    return drawing


def _snp_section(report, st):
    """Título, resumen y gráfica de la evolución SNP del mes (o un aviso si no hay datos)."""
    points = report["snp"]
    story = [Paragraph(esc(_("Evolución de tus puntos SNP")), st["section"])]
    if not points:
        return story + [Paragraph(esc(_("No hay actualizaciones de puntos SNP este mes.")), st["muted"])]
    start, end = points[0][1], points[-1][1]
    if len(points) > 1:
        delta = end - start
        summary = _("De %(start)s a %(end)s puntos (%(delta)s)") % {
            "start": _score(start), "end": _score(end), "delta": f"{'+' if delta > 0 else ''}{_score(delta)}"}
    else:
        summary = _("%(end)s puntos a fecha %(date)s") % {"end": _score(end), "date": f"{points[0][0]:%d/%m}"}
    return story + [Paragraph(esc(summary), st["body"]), Spacer(1, HEADING_GAP),
                    _panel(_snp_chart(points, CONTENT_W - 2 * 9))]


def _clutch_section(report, st):
    """Panel «Sets» de las estadísticas del jugador, con las mismas situaciones y nombres que la web (comparison.SET_ROWS), con su V-D."""
    sets = report["sets"]
    story = [Paragraph(esc(_("Sets")), st["section"]),
             Paragraph(esc(_("Cómo respondes en los momentos decisivos: tercer set, tie-breaks y remontadas.")),
                       st["muted"]), Spacer(1, HEADING_GAP)]
    situations = [(str(label), key) for key, label, _hint in SET_ROWS if key != "bagels"]
    if sets["super_tb"]["total"]:
        situations.append((_("Super tie-break"), "super_tb"))
    cells = []
    for label, key in situations:
        rate = sets[key]
        pct = f"{rate['pct']}%" if rate["pct"] is not None else "—"
        cells.append([Paragraph(esc(label).upper(), st["subsection"]),
                      Paragraph(f"<b>{pct}</b> · {esc(_rate(rate)) if rate['total'] else esc(_('Ninguno'))}", st["body"])])
    cols = 3
    while len(cells) % cols:
        cells.append("")
    grid = Table([cells[i:i + cols] for i in range(0, len(cells), cols)], colWidths=[CONTENT_W / cols - 6] * cols)
    grid.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    facts = _("Llegan al tercer set: %(share)s %%") % {"share": sets["third_share"] or 0}
    return story + [_panel([grid, Paragraph(esc(facts), st["muted"])])]


def _calls_section(report, st, several=False):
    """Convocatorias del mes: totales por estado y listado (apuntado y convocado, apuntado y no convocado, no apuntado)."""
    counts, calls = report["call_counts"], report["calls"]
    title = _("Convocatorias del mes")
    if several:
        title = f"{title} · {report['club'].rules.name}"
    story = [Paragraph(esc(title), st["section"])]
    if not calls:
        return story + [Paragraph(esc(_("No hubo convocatorias cerradas este mes.")), st["muted"])]
    signed = counts[CALL_PLAYED] + counts[CALL_BENCHED]
    story += [_kpis([
        (_("Apuntado"), f"{signed}/{len(calls)}"),
        (_("Convocado"), str(counts[CALL_PLAYED])),
        (_("No convocado"), str(counts[CALL_BENCHED])),
        (_("No apuntado"), str(counts[CALL_ABSENT])),
    ], st), Spacer(1, HEADING_GAP)]
    labels = {CALL_PLAYED: _("Apuntado y convocado"), CALL_BENCHED: _("Apuntado, no convocado"),
              CALL_ABSENT: _("No apuntado")}
    rows = [[Paragraph(f"{c['date']:%d/%m}", st["cell"]),
             Paragraph(esc(_fit(c["rival"], 55 * mm, "Archivo-Bold", 8)), st["cell_bold"]),
             Paragraph(esc(c["match_type"]), st["cell"]),
             Paragraph(esc(labels[c["status"]]), st["cell_bold"] if c["status"] == CALL_PLAYED else st["cell"])]
            for c in calls[:MAX_CALL_ROWS]]
    story.append(_data_table([_("Fecha"), _("Rival"), _("Tipo"), _("Tu estado")], rows,
                             [16 * mm, 62 * mm, 40 * mm, CONTENT_W - 118 * mm], st))
    extra = len(calls) - MAX_CALL_ROWS
    if extra > 0:
        story += [Spacer(1, HEADING_GAP), Paragraph(esc(_("Y %(n)s convocatorias más.") % {"n": extra}), st["muted"])]
    return story


BLUE = colors.HexColor("#5CC8FF")  # segunda serie de los gráficos (LAPI); la primera es lima
SERIES = (LIME, BLUE)


def _trend_chart(reports, width, height=34 * mm):
    """Barras agrupadas con el % de victorias de los últimos meses, una serie por competición."""
    drawing = Drawing(width, height)
    left, bottom, top = 26, 12, 4
    plot_w, plot_h = width - left - 6, height - bottom - top
    months = [m for m, _played, _pct in reports[0]["trend"]]
    group = plot_w / len(months)
    bar = min(14, (group - 6) / len(reports))
    for level in (0, 50, 100):
        y = bottom + level / 100 * plot_h
        drawing.add(Line(left, y, left + plot_w, y, strokeColor=BORDER, strokeWidth=0.4))
        drawing.add(String(left - 4, y - 2.5, f"{level}%", fontName="Archivo", fontSize=6.5, fillColor=MUTED,
                           textAnchor="end"))
    for i, month in enumerate(months):
        x0 = left + i * group + group / 2 - bar * len(reports) / 2
        for j, report in enumerate(reports):
            pct = report["trend"][i][2]
            if pct:
                drawing.add(Rect(x0 + j * bar, bottom, bar - 1.5, pct / 100 * plot_h, fillColor=SERIES[j % 2],
                                 strokeColor=None))
        drawing.add(String(left + i * group + group / 2, 2, date_format(month, "M").rstrip(".").lower(),
                           fontName="Archivo", fontSize=6.5, fillColor=MUTED, textAnchor="middle"))
    return drawing


def _trend_section(reports, st):
    """Gráfico de % de victorias de los últimos meses (una serie por competición, con leyenda si hay varias)."""
    story = [Paragraph(esc(_("% de victorias de los últimos meses")), st["section"])]
    if len(reports) > 1:
        legend = "  ".join(f'<font color="{SERIES[i % 2].hexval().replace("0x", "#")}"><b>{esc(r["club"].rules.name)}</b></font>'
                           for i, r in enumerate(reports))
        story.append(Paragraph(legend, st["muted"]))
    return story + [Spacer(1, HEADING_GAP), _panel(_trend_chart(reports, CONTENT_W - 2 * 9))]


def _competition_cards(reports, st):
    """Una tarjeta por competición con su balance y, en SNP, sus puntos y su puesto en el equipo."""
    cells = []
    for r in reports:
        lines = [Paragraph(esc(f"{r['club'].rules.name} · {r['club'].name}").upper(), st["subsection"]),
                 Paragraph(f"<b>{esc(_record(r['wins'], r['played']))}</b>", st["body"])]
        if r["club"].rules.has_snp:
            lines.append(Paragraph(esc(_("%(n)s puntos del mes") % {"n": r["points"]}), st["body"]))
            if r["snp_rank"]:
                lines.append(Paragraph(esc(_("Nº %(n)s del equipo en puntos SNP") % {"n": r["snp_rank"]}), st["muted"]))
        cells.append(lines)
    card = Table([cells], colWidths=[CONTENT_W / len(reports) - 9] * len(reports))
    card.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    return _panel(card)


def _form_panel(reports, st):
    """Forma reciente: una fila de resultados por competición, con su racha."""
    rows = []
    for r in reports:
        kind, n = r["streak"]
        label = r["club"].rules.name if len(reports) > 1 else ""
        rows.append([Paragraph(esc(label), st["cell_bold"]), _pips(r["form"][-10:]),
                     Paragraph(esc(_("Racha actual: %(streak)s") % {"streak": _streak_label(kind, n)}) if kind else "",
                               st["body"])])
    widths = [14 * mm if len(reports) > 1 else 0.1, 62 * mm, CONTENT_W - 2 * 9 - 76 * mm]
    table = Table(rows, colWidths=widths)
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return [Paragraph(esc(_("Forma")), st["section"]), _panel(table)]


def _sets_table(reports, st):
    """Sets de las situaciones de la web, con una columna por competición (V-D y %)."""
    keys = [(str(label), key) for key, label, _hint in SET_ROWS if key != "bagels"]
    rows = []
    for label, key in keys:
        cells = [Paragraph(esc(label), st["cell"])]
        for r in reports:
            rate = r["sets"][key]
            cells.append(Paragraph(f"{rate['pct']}% · {esc(_rate(rate))}" if rate["total"] else "—", st["cell_bold"]))
        rows.append(cells)
    rows.append([Paragraph(esc(_("Llegan al tercer set")), st["cell"])]
                + [Paragraph(f"{r['sets']['third_share'] or 0}%", st["cell_bold"]) for r in reports])
    rest = (CONTENT_W - 60 * mm) / len(reports)
    return [Paragraph(esc(_("Sets")), st["section"]),
            _data_table([_("Situación")] + [r["club"].rules.name for r in reports], rows,
                        [60 * mm] + [rest] * len(reports), st)]


def _single_cards(report, st):
    """Tarjetas «Forma» y «Sets» de un solo equipo, como en la web."""
    sets = report["sets"]
    kind, n = report["streak"]
    form = Table([[_pips(report["form"][-10:])]], colWidths=[CONTENT_W / 2 - GUTTER])
    form.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    left = [Paragraph(esc(_("Forma")).upper(), st["subsection"]), form, Spacer(1, 2 * mm),
            Paragraph(esc(_("Racha actual: %(streak)s") % {"streak": _streak_label(kind, n)} if kind else ""), st["body"]),
            Paragraph(esc(_("Enfrentamientos jugados: %(n)s") % {"n": report["matches"]}), st["body"])]
    if report["snp_rank"]:
        left.append(Paragraph(esc(_("Nº %(n)s del equipo en puntos SNP") % {"n": report["snp_rank"]}), st["body"]))
    right = [Paragraph(esc(_("Sets")).upper(), st["subsection"]),
             Paragraph(esc(_("Sets: %(w)s ganados, %(l)s perdidos") % {"w": sets["sets_won"], "l": sets["sets_lost"]}),
                       st["body"]),
             Paragraph(esc(_("Juegos: %(w)s a favor, %(l)s en contra") % {"w": sets["games_won"], "l": sets["games_lost"]}),
                       st["body"])]
    if sets["bagels_for"] or sets["bagels_against"]:
        right.append(Paragraph(esc(_("Roscos: %(f)s dados, %(a)s recibidos")
                                   % {"f": sets["bagels_for"], "a": sets["bagels_against"]}), st["body"]))
    cards = Table([[left, right]], colWidths=[CONTENT_W / 2, CONTENT_W / 2])
    cards.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    return [_panel(cards)]


def _story(reports):
    """
    Flowables del informe de una cuenta: con un equipo, su informe; con varios, uno conjunto (partidos
    sumados y el resto de bloques repartido por competición; los puntos nunca se suman entre competiciones).
    """
    st = _styles()
    several = len(reports) > 1
    first = reports[0]
    played = sum(r["played"] for r in reports)
    wins = sum(r["wins"] for r in reports)
    story = [
        Paragraph(esc(_("Tu mes en pista")).upper(), st["title"]),
        Spacer(1, 1.5 * mm),
        Paragraph(f"{esc(first['player'].full_name)} · {esc(month_label(first['month']))}", st["subtitle"]),
        Paragraph(esc(scope_label(first)), st["muted"]),
        Spacer(1, SECTION_GAP),
        _kpis([
            (_("Partidos"), str(played)),
            (_("Victorias"), str(wins)),
            (_("% victorias"), f"{round(wins / played * 100)}%"),
            (_("Enfrentamientos") if several else _("Puntos"),
             str(sum(r["matches"] for r in reports)) if several else str(first["points"])),
        ], st),
        Spacer(1, SECTION_GAP),
    ]
    if several:
        story += [_competition_cards(reports, st), Spacer(1, SECTION_GAP)]
        story += _form_panel(reports, st) + [Spacer(1, SECTION_GAP)]
        story += _sets_table(reports, st) + [Spacer(1, SECTION_GAP)]
    else:
        story += _single_cards(first, st) + [Spacer(1, SECTION_GAP)]
        story += [KeepTogether(_clutch_section(first, st)), Spacer(1, SECTION_GAP)]
    story += [KeepTogether(_trend_section(reports, st)), Spacer(1, SECTION_GAP)]
    # Sin puntos SNP en las competiciones que no los tienen (LAPI).
    for r in reports:
        if r["club"].rules.has_snp:
            story += [KeepTogether(_snp_section(r, st)), Spacer(1, SECTION_GAP)]
    for r in reports:
        story += [KeepTogether(_calls_section(r, st, several)), Spacer(1, SECTION_GAP)]

    # Parejas
    partners = [(r, p) for r in reports for p in r["partners"][:6]]
    if partners:
        story.append(Paragraph(esc(_("Tus parejas")), st["section"]))
        head = ([_("Equipo")] if several else []) + [_("Pareja"), _("Jugados"), _("Balance")]
        rows = []
        for r, p in partners[:8 if several else 6]:
            rows.append(([Paragraph(esc(r["club"].rules.name), st["cell"])] if several else [])
                        + [Paragraph(esc(_fit(p["name"], 80 * mm)), st["cell_bold"]), Paragraph(str(p["played"]), st["cell"]),
                           Paragraph(esc(_record(p["wins"], p["played"])), st["cell"])])
        widths = [CONTENT_W - 70 * mm, 25 * mm, 45 * mm]
        if several:
            widths = [18 * mm, CONTENT_W - 88 * mm, 25 * mm, 45 * mm]
        story += [_data_table(head, rows, widths, st, highlight_first=not several), Spacer(1, SECTION_GAP)]

    # Detalle, en orden cronológico con todas las competiciones
    games = sorted(((g, r) for r in reports for g in r["games"]), key=lambda x: (x[0]["date"], x[0]["match_id"], x[0]["n_game"] or 0))
    story.append(Paragraph(esc(_("Tus partidos")), st["section"]))
    rows = []
    for g, r in games[:MAX_GAME_ROWS]:
        rows.append(([Paragraph(esc(r["club"].rules.name), st["cell"])] if several else []) + [
            Paragraph(f"{g['date']:%d/%m}", st["cell"]),
            Paragraph(esc(_fit(g["rival"], 31 * mm, "Archivo-Bold", 8)), st["cell_bold"]),
            Paragraph(esc(g["match_type"]), st["cell"]),
            Paragraph(esc(_fit(g["partner"], 35 * mm, "Archivo", 8)), st["cell"]),
            Paragraph(f"{g['n_game'] or ''}", st["cell"]),
            Paragraph(esc(_sets_text(g["sets"])), st["cell"]),
            Paragraph(pgettext("abreviatura de victoria", "V") if g["won"] else pgettext("abreviatura de derrota", "D"),
                      st["cell_bold"]),
        ])
    head = ([""] if several else []) + [_("Fecha"), _("Rival"), _("Tipo"), _("Pareja"), _("Nº"), _("Sets"), ""]
    widths = [14 * mm, 32 * mm, 30 * mm, 34 * mm, 9 * mm, CONTENT_W - 131 * mm, 12 * mm]
    if several:
        widths = [12 * mm, 13 * mm, 29 * mm, 30 * mm, 31 * mm, 8 * mm, CONTENT_W - 135 * mm, 12 * mm]
    story.append(_data_table(head, rows, widths, st))
    extra = len(games) - MAX_GAME_ROWS
    if extra > 0:
        story += [Spacer(1, HEADING_GAP),
                  Paragraph(esc(_("Y %(n)s partidos más.") % {"n": extra}), st["muted"])]
    return story


def render_monthly_report(reports):
    """
    Devuelve los bytes del PDF del informe mensual de una cuenta. ``reports`` es la lista de informes de
    sus fichas que jugaron ese mes (``build_monthly_report``); también vale un solo informe.
    """
    if isinstance(reports, dict):
        reports = [reports]
    _register_fonts()
    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=TOP_MARGIN,
        bottomMargin=BOTTOM_MARGIN, author="Zyra",
        title=_("Informe mensual · %(month)s") % {"month": month_label(reports[0]["month"])},
    )
    frame = Frame(MARGIN, BOTTOM_MARGIN, CONTENT_W, PAGE_H - TOP_MARGIN - BOTTOM_MARGIN,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(frames=[frame], onPage=lambda c, d: _on_page(c, d, reports))])
    doc.build(_story(reports))
    return buffer.getvalue()
