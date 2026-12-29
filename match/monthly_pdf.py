"""
PDF del informe mensual de una cuenta, con el mismo estilo que el informe de convocatoria
(fondo oscuro, acento lima): indicadores del mes, forma, sets, % de victorias de los últimos meses,
evolución de puntos SNP, convocatorias, parejas y el detalle de sus partidos (los que no caben se
cuentan en una nota). Con fichas en varios equipos (SNP y LAPI) es un único informe conjunto: los
partidos se suman y el resto se reparte por competición, sin sumar nunca puntos entre ellas.
"""
import io

from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext, pgettext
from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String, Wedge
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (
    BaseDocTemplate, CondPageBreak, Frame, KeepTogether, PageTemplate, Paragraph, Spacer, Table, TableStyle,
)

from data_analyse.comparison import SET_ROWS
from .monthly_report import CALL_ABSENT, CALL_BENCHED, CALL_PLAYED, MAX_CALL_ROWS, MAX_GAME_ROWS
from .report_pdf import (
    draw_made_with, draw_page_header, BOTTOM_MARGIN, CONTENT_W, GUTTER, HEADING_GAP, MARGIN, PAGE_H, PAGE_W,
    BORDER, CORAL, INK, LIME, MUTED, SECTION_GAP, SURFACE, SURFACE_2, TEXT, TOP_MARGIN, _badge, _data_table, _fit, _kpis,
    _panel, _record, _register_fonts, _styles, _wl, esc,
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


BLUE = colors.HexColor("#5CC8FF")  # color de LAPI; el de SNP es el lima de la marca
COMP_COLORS = {"snp": LIME, "lapi": BLUE}
BAND_H = 9 * mm


def _color(report):
    """Color de la competición del informe (todo lo suyo lleva el mismo)."""
    return COMP_COLORS.get(report["club"].competition, LIME)


def _hex(color):
    """'#RRGGBB' de un color de reportlab, para las etiquetas <font> de los párrafos."""
    return "#" + color.hexval()[2:]


def _ink_style(st, key="cell_bold", size=None):
    """Estilo de texto sobre una banda de color (tinta oscura)."""
    base = st[key]
    return ParagraphStyle(f"ink_{key}", parent=base, textColor=INK, **({"fontSize": size, "leading": size * 1.2} if size else {}))


def _band(report, width, st):
    """Cabecera sólida de la competición (sigla grande y club), con su color."""
    table = Table([[Paragraph(esc(str(report["club"].rules.name)),
                              ParagraphStyle("band", fontName="Archivo-Black", fontSize=13, leading=15, textColor=INK)),
                    Paragraph(esc(report["club"].name).upper(),
                              ParagraphStyle("bandc", fontName="Archivo-Bold", fontSize=7.5, leading=9, textColor=INK,
                                             alignment=TA_RIGHT))]],
                  colWidths=[width * 0.4, width * 0.6])
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), _color(report)), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                               ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return table


def _donut(pct, color, size=26 * mm):
    """Aro con el % de victorias en el centro (el tramo de color parte de las 12 y avanza en sentido horario)."""
    d = Drawing(size, size)
    cx = cy = size / 2
    outer, inner = size / 2 - 1, size / 2 - 1 - 8
    d.add(Wedge(cx, cy, outer, 0, 360, radius1=inner, fillColor=SURFACE_2, strokeColor=None))
    if pct >= 100:
        d.add(Wedge(cx, cy, outer, 0, 360, radius1=inner, fillColor=color, strokeColor=None))
    elif pct > 0:
        d.add(Wedge(cx, cy, outer, 90 - 360 * pct / 100, 90, radius1=inner, fillColor=color, strokeColor=None))
    d.add(String(cx, cy - 5, f"{pct}%", fontName="Archivo-Black", fontSize=14, fillColor=TEXT, textAnchor="middle"))
    return d


def _competition_cards(reports, st):
    """Una tarjeta por competición: cabecera de color, aro con el % de victorias, balance y, en SNP, puntos y puesto."""
    n = len(reports)
    gap = 4 * mm
    width = (CONTENT_W - gap * (n - 1)) / n
    cards = []
    for r in reports:
        lines = [Paragraph(f"<b>{esc(_wl_text(r))}</b>", ParagraphStyle("bal", parent=st["body"], fontSize=11, leading=14)),
                 Paragraph(esc(ngettext("%(n)s partido", "%(n)s partidos", r["played"]) % {"n": r["played"]}), st["muted"])]
        if r["club"].rules.has_snp:
            lines.append(Spacer(1, 1.5 * mm))
            lines.append(Paragraph(f"<b>{esc(_('%(n)s puntos del mes') % {'n': r['points']})}</b>", st["body"]))
            extra = [f"{_score(r['snp'][-1][1])} pts"] if r["snp"] else []
            if r["snp_rank"]:
                extra.append(_("Nº %(n)s del equipo") % {"n": r["snp_rank"]})
            if extra:
                lines.append(Paragraph(esc(" · ".join(extra)), st["muted"]))
        body = Table([[_donut(r["pct"], _color(r)), lines]], colWidths=[28 * mm, width - 28 * mm - 14])
        body.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        card = Table([[_band(r, width, st)], [body]], colWidths=[width])
        card.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, BORDER), ("BACKGROUND", (0, 1), (-1, -1), SURFACE),
                                  ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (0, 0), (0, 0), 0),
                                  ("TOPPADDING", (0, 0), (0, 0), 0), ("BOTTOMPADDING", (0, 0), (0, 0), 0),
                                  ("LEFTPADDING", (0, 1), (-1, -1), 9), ("TOPPADDING", (0, 1), (-1, -1), 8),
                                  ("BOTTOMPADDING", (0, 1), (-1, -1), 8)]))
        cards.append(card)
    row = Table([cards], colWidths=[width + gap] * (n - 1) + [width] if n > 1 else [width], hAlign="LEFT")
    row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                             ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-2, 0), gap)]))
    return row


def _wl_text(report):
    """'1V-3D' del mes."""
    return _wl(report["wins"], report["played"] - report["wins"])


def _result_pips(results, color_fn=None, size=7 * mm, limit=10):
    """Resultados como círculos grandes con V/D (lima = victoria, coral = derrota), de izquierda a derecha por fecha."""
    results = results[-limit:]
    gap = 2
    d = Drawing(len(results) * (size + gap), size)
    for i, won in enumerate(results):
        x = i * (size + gap) + size / 2
        d.add(Circle(x, size / 2, size / 2, fillColor=LIME if won else CORAL, strokeColor=None))
        d.add(String(x, size / 2 - 3, pgettext("abreviatura de victoria", "V") if won else pgettext("abreviatura de derrota", "D"),
                     fontName="Archivo-Black", fontSize=8, fillColor=INK, textAnchor="middle"))
    return d


def _streak_pill(report):
    """Pastilla con la racha actual («2 victorias seguidas»), del color del resultado."""
    kind, n = report["streak"]
    if not kind:
        return ""
    won = kind == "V"
    text = (ngettext("%(n)s victoria seguida", "%(n)s victorias seguidas", n) if won
            else ngettext("%(n)s derrota seguida", "%(n)s derrotas seguidas", n)) % {"n": n}
    width = 38 * mm
    d = Drawing(width, 6 * mm)
    d.add(Rect(0, 0, width, 6 * mm, rx=3 * mm, ry=3 * mm, fillColor=SURFACE_2, strokeColor=LIME if won else CORAL,
               strokeWidth=0.8))
    d.add(String(width / 2, 6 * mm / 2 - 2.8, text, fontName="Archivo-Bold", fontSize=7.5,
                 fillColor=LIME if won else CORAL, textAnchor="middle"))
    return d


def _comp_tag(report, width=13 * mm):
    """Etiqueta redondeada con la sigla de la competición en su color."""
    return _badge(str(report["club"].rules.name), fill=_color(report), width=width)


def _form_panel(reports, st):
    """Forma reciente: una fila por competición con círculos V/D grandes, su etiqueta y la racha."""
    rows = [[_comp_tag(r), _result_pips(r["form"]), _streak_pill(r)] for r in reports]
    table = Table(rows, colWidths=[17 * mm, CONTENT_W - 2 * 9 - 17 * mm - 40 * mm, 40 * mm])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return [Paragraph(esc(_("Forma reciente")), st["section"]), _panel(table)]


def _sets_table(reports, st):
    """Sets de las situaciones de la web, con una columna por competición (V-D y %) y sus totales de sets y juegos."""
    keys = [(str(label), key) for key, label, _hint in SET_ROWS if key not in ("sets", "bagels")]  # los sets ganados ya van en su fila
    rows = []
    for label, key in keys:
        cells = [Paragraph(esc(label), st["cell"])]
        for r in reports:
            rate = r["sets"][key]
            cells.append(Paragraph(f"{rate['pct']}% · {esc(_rate(rate))}" if rate["total"] else "—", st["cell_bold"]))
        rows.append(cells)
    rows.append([Paragraph(esc(_("Llegan al tercer set")), st["cell"])]
                + [Paragraph(f"{r['sets']['third_share'] or 0}%", st["cell_bold"]) for r in reports])
    rows.append([Paragraph(esc(_("Sets · juegos")), st["cell"])]
                + [Paragraph(f"{r['sets']['sets_won']}-{r['sets']['sets_lost']} · {r['sets']['games_won']}-{r['sets']['games_lost']}",
                             st["cell_bold"]) for r in reports])
    rest = (CONTENT_W - 60 * mm) / len(reports)
    table = _data_table([_("Situación")] + [str(r["club"].rules.name) for r in reports], rows,
                        [60 * mm] + [rest] * len(reports), st)
    # La cabecera de cada columna lleva el color de su competición.
    style = [("TEXTCOLOR", (i + 1, 0), (i + 1, 0), _color(r)) for i, r in enumerate(reports)]
    table.setStyle(TableStyle(style))
    return [Paragraph(esc(_("Sets")), st["section"]), table]


def _trend_chart(reports, width, height=40 * mm):
    """Líneas con el % de victorias de cada mes (una por competición) y el valor sobre cada punto."""
    drawing = Drawing(width, height)
    left, bottom, top = 26, 12, 12
    plot_w, plot_h = width - left - 10, height - bottom - top
    months = [m for m, _played, _pct in reports[0]["trend"]]
    step = plot_w / (len(months) - 1)

    def y(pct):
        """Posición vertical de un %."""
        return bottom + pct / 100 * plot_h

    for level in (0, 50, 100):
        drawing.add(Line(left, y(level), left + plot_w, y(level), strokeColor=BORDER, strokeWidth=0.4))
        drawing.add(String(left - 4, y(level) - 2.5, f"{level}%", fontName="Archivo", fontSize=6.5, fillColor=MUTED,
                           textAnchor="end"))
    for i, month in enumerate(months):
        drawing.add(String(left + i * step, 2, date_format(month, "M").rstrip(".").lower(), fontName="Archivo",
                           fontSize=6.5, fillColor=MUTED, textAnchor="middle"))
    for report in reports:
        color = _color(report)
        points = [(left + i * step, y(pct), pct) for i, (_m, _n, pct) in enumerate(report["trend"]) if pct is not None]
        if len(points) > 1:
            drawing.add(PolyLine([c for px, py, _p in points for c in (px, py)], strokeColor=color, strokeWidth=1.8))
        for px, py, pct in points:
            drawing.add(Circle(px, py, 3, fillColor=color, strokeColor=color))
            drawing.add(String(px, py + 6, f"{pct}%", fontName="Archivo-Bold", fontSize=7, fillColor=TEXT, textAnchor="middle"))
    return drawing


def _trend_section(reports, st):
    """Evolución mensual del % de victorias (una línea por competición, con leyenda si hay varias)."""
    story = [Paragraph(esc(_("% de victorias por mes")), st["section"])]
    if len(reports) > 1:
        story.append(Paragraph("  ".join(f'<font color="{_hex(_color(r))}"><b>{esc(str(r["club"].rules.name))}</b></font>'
                                         for r in reports), st["muted"]))
    return story + [Spacer(1, HEADING_GAP), _panel(_trend_chart(reports, CONTENT_W - 2 * 9))]


def _calls_card(reports, st):
    """Convocatorias del mes en una sola tarjeta: una columna por competición con sus totales y su listado."""
    n = len(reports)
    width = CONTENT_W / n
    columns = []
    for r in reports:
        calls = r["calls"]
        inner = [[_band(r, width - 1, st)]]
        if not calls:
            inner.append([Paragraph(esc(_("No hubo convocatorias cerradas este mes.")), st["muted"])])
        else:
            inner.append([_call_counts(r, width - 18, st)])
            for c in calls[:MAX_CALL_ROWS]:
                label = {CALL_PLAYED: _("Convocado"), CALL_BENCHED: _("No convocado"), CALL_ABSENT: _("No apuntado")}
                inner.append([Paragraph(f"{c['date']:%d/%m} · <b>{esc(_fit(c['rival'], width - 52 * mm, 'Archivo-Bold', 8))}</b>"
                                        f" · {esc(label[c['status']])}", st["cell"])])
            extra = len(calls) - MAX_CALL_ROWS
            if extra > 0:
                inner.append([Paragraph(esc(_("Y %(n)s convocatorias más.") % {"n": extra}), st["muted"])])
        table = Table(inner, colWidths=[width - 1])
        table.setStyle(TableStyle([("LEFTPADDING", (0, 1), (-1, -1), 9), ("TOPPADDING", (0, 1), (-1, -1), 2),
                                   ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (0, 0), (0, 0), 0),
                                   ("TOPPADDING", (0, 0), (0, 0), 0), ("BOTTOMPADDING", (0, 0), (0, 0), 0)]))
        columns.append(table)
    outer = Table([columns], colWidths=[width] * n)
    outer.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, -1), SURFACE),
                               ("BOX", (0, 0), (-1, -1), 0.6, BORDER), ("LINEAFTER", (0, 0), (-2, -1), 0.6, BORDER),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return [Paragraph(esc(_("Convocatorias del mes")), st["section"]), outer]


def _call_counts(report, width, st):
    """Cuatro contadores (apuntado, convocado, no convocado, no apuntado) de una competición."""
    counts, calls = report["call_counts"], report["calls"]
    signed = counts[CALL_PLAYED] + counts[CALL_BENCHED]
    items = [(_("Apuntado"), f"{signed}/{len(calls)}"), (_("Convocado"), str(counts[CALL_PLAYED])),
             (_("No convocado"), str(counts[CALL_BENCHED])), (_("No apuntado"), str(counts[CALL_ABSENT]))]
    cells = [[Paragraph(esc(label.upper()), ParagraphStyle("cl", parent=st["kpi_label"], fontSize=5.8, leading=7)),
              Paragraph(value, ParagraphStyle("cv", parent=st["kpi_value"], fontSize=13, leading=15))] for label, value in items]
    table = Table([[c[0] for c in cells], [c[1] for c in cells]], colWidths=[width / 4] * 4)
    table.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 1),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    return table


def _group_table(reports, st, head, widths, row_of, rows_of):
    """
    Tabla única con una subcabecera de color por competición (si hay varias) y sus filas debajo.
    ``rows_of(report)`` da los datos, ``row_of(report, datum)`` las celdas.
    """
    several = len(reports) > 1
    data = [[Paragraph(h.upper(), st["kpi_label"]) for h in head]]
    style = [("BACKGROUND", (0, 0), (-1, 0), SURFACE_2), ("BACKGROUND", (0, 1), (-1, -1), SURFACE),
             ("BOX", (0, 0), (-1, -1), 0.6, BORDER), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
             ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]
    for r in reports:
        if several:
            data.append([Paragraph(esc(f"{r['club'].rules.name} · {r['club'].name}".upper()), _ink_style(st, size=8))]
                        + [""] * (len(head) - 1))
            i = len(data) - 1
            style += [("SPAN", (0, i), (-1, i)), ("BACKGROUND", (0, i), (-1, i), _color(r))]
        for datum in rows_of(r):
            data.append(row_of(r, datum))
            style.append(("LINEBELOW", (0, len(data) - 1), (-1, len(data) - 1), 0.4, BORDER))
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle(style))
    return table


def _story(reports):
    """
    Flowables del informe de una cuenta: con un equipo, su informe; con varios, uno conjunto (partidos
    sumados y el resto de bloques repartido por competición; los puntos nunca se suman entre competiciones).
    """
    st = _styles()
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
            (_("Enfrentamientos"), str(sum(r["matches"] for r in reports))),
        ], st),
        Spacer(1, SECTION_GAP),
        Paragraph(esc(_("% de victorias")), st["section"]),
        _competition_cards(reports, st),
        Spacer(1, SECTION_GAP),
        KeepTogether(_form_panel(reports, st)),
        Spacer(1, SECTION_GAP),
        KeepTogether(_sets_table(reports, st)),
        Spacer(1, SECTION_GAP),
        KeepTogether(_trend_section(reports, st)),
        Spacer(1, SECTION_GAP),
    ]
    for r in reports:
        if r["club"].rules.has_snp:
            story += [KeepTogether(_snp_section(r, st)), Spacer(1, SECTION_GAP)]
    story += [KeepTogether(_calls_card(reports, st)), Spacer(1, SECTION_GAP)]

    # Parejas: una tarjeta con las de cada competición
    if any(r["partners"] for r in reports):
        head = [_("Pareja"), _("Jugados"), _("Balance")]
        table = _group_table(
            reports, st, head, [CONTENT_W - 70 * mm, 25 * mm, 45 * mm],
            lambda r, p: [Paragraph(esc(_fit(p["name"], 90 * mm)), st["cell_bold"]), Paragraph(str(p["played"]), st["cell"]),
                          Paragraph(esc(_record(p["wins"], p["played"])), st["cell"])],
            lambda r: r["partners"][:6])
        story += [KeepTogether([Paragraph(esc(_("Tus parejas")), st["section"]), table]), Spacer(1, SECTION_GAP)]

    # Detalle: una tarjeta con los partidos de cada competición
    def game_row(r, g):
        """Celdas de un partido."""
        return [Paragraph(f"{g['date']:%d/%m}", st["cell"]),
                Paragraph(esc(_fit(g["rival"], 38 * mm - 10, "Archivo-Bold", 8)), st["cell_bold"]),
                Paragraph(esc(_fit(g["match_type"], 27 * mm - 10, "Archivo", 8)), st["cell"]),
                Paragraph(esc(_fit(g["partner"], 35 * mm - 10, "Archivo", 8)), st["cell"]),
                Paragraph(f"{g['n_game'] or ''}", st["cell"]),
                Paragraph(esc(_sets_text(g["sets"])), st["cell"]),
                Paragraph(pgettext("abreviatura de victoria", "V") if g["won"] else pgettext("abreviatura de derrota", "D"),
                          ParagraphStyle("vd", parent=st["cell_bold"], textColor=LIME if g["won"] else CORAL))]

    head = [_("Fecha"), _("Rival"), _("Tipo"), _("Pareja"), _("Nº"), _("Sets"), ""]
    widths = [14 * mm, 38 * mm, 27 * mm, 35 * mm, 8 * mm, CONTENT_W - 134 * mm, 12 * mm]
    table = _group_table(reports, st, head, widths, game_row, lambda r: r["games"][:MAX_GAME_ROWS])
    story += [CondPageBreak(45 * mm), Paragraph(esc(_("Tus partidos")), st["section"]), table]
    for r in reports:
        extra = len(r["games"]) - MAX_GAME_ROWS
        if extra > 0:
            label = f"{r['club'].rules.name}: " if len(reports) > 1 else ""
            story += [Spacer(1, HEADING_GAP), Paragraph(esc(label + _("Y %(n)s partidos más.") % {"n": extra}), st["muted"])]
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
