"""
PDF del informe de convocatoria con el estilo de Zyra (fondo oscuro, acento lima).
Pensado para caber en dos páginas A4: la primera con el contexto del partido y
los convocados; la segunda con parejas y las dos alineaciones recomendadas.

Con convocatorias grandes ``render_report`` prueba distribuciones cada vez más
compactas (``LAYOUTS``) hasta que el informe cabe en dos páginas. Si ni la más
compacta cabe, el contenido fluye de una página a la siguiente sin saltos forzados
para no dejar huecos grandes.
"""
import io
from dataclasses import dataclass, replace
from xml.sax.saxutils import escape as xml_escape
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext
from reportlab.graphics.shapes import Circle, Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus.doctemplate import LayoutError
from reportlab.platypus import (
    BaseDocTemplate, CondPageBreak, Frame, KeepTogether, PageBreak, PageTemplate, Paragraph, Spacer, Table,
    TableStyle,
)

# Paleta de la web
BG = colors.HexColor("#0B0B0B")
SURFACE = colors.HexColor("#151515")
SURFACE_2 = colors.HexColor("#1D1D1D")
BORDER = colors.HexColor("#333333")
LIME = colors.HexColor("#B4F100")
INK = colors.HexColor("#0A0A0A")
TEXT = colors.HexColor("#F4F4F4")
MUTED = colors.HexColor("#A3A3A3")
CORAL = colors.HexColor("#FF5C63")

FONT_DIR = Path(settings.BASE_DIR) / "static" / "zyra" / "fonts"
LOGO = Path(settings.BASE_DIR) / "static" / "zyra" / "logo.png"
PAGE_W, PAGE_H = A4
MARGIN = 14 * mm
TOP_MARGIN = 24 * mm       # deja aire bajo la línea de la cabecera
BOTTOM_MARGIN = 16 * mm    # y sobre el pie
CONTENT_W = PAGE_W - 2 * MARGIN

# Escala de espaciado vertical: todos los bloques usan estos valores para que el
# ritmo sea el mismo en las dos páginas.
SECTION_GAP = 6 * mm       # entre secciones
HEADING_GAP = 2.5 * mm     # título de sección -> su contenido
NOTE_GAP = 2 * mm          # tabla -> nota aclaratoria
GUTTER = 6 * mm            # separación entre columnas
PANEL_PAD = 9              # relleno interior de las tarjetas (pt)
CELL_PAD = 3.5             # relleno vertical de las filas de las tablas (pt)

# Anchos de la tabla de convocados (Jugador, SNP, Como sede, Global, Jug./Conv., Último, Racha, Forma):
# el SNP (hasta «14062.5») y los registros caben en una sola línea; el nombre se abrevia solo
PLAYER_COLS = [36 * mm, 17 * mm, 29 * mm, 29 * mm, 20 * mm, 18 * mm, 15 * mm, 18 * mm]
assert abs(sum(PLAYER_COLS) - CONTENT_W) < 0.01
# Sin puntos SNP (LAPI) la columna SNP desaparece y su ancho pasa al nombre
PLAYER_COLS_NO_SNP = [PLAYER_COLS[0] + PLAYER_COLS[1], *PLAYER_COLS[2:]]

MAX_PLAYERS_TABLE = 16     # filas de convocados en las distribuciones más apretadas
MAX_BENCH_NAMES = 8        # nombres en «Descansan»; el resto se cuenta
MIN_ROWS_AFTER_HEADING = 22 * mm  # sin salto forzado, un título no se queda solo al pie


@dataclass(frozen=True)
class Layout:
    """Densidad y reparto del informe.

    Los valores por defecto son la distribución normal; las demás de ``LAYOUTS``
    aprietan el espaciado y la letra, dejan fluir el contenido sin salto forzado y,
    en último caso, limitan las filas de convocados.
    """
    section_gap: float = SECTION_GAP
    heading_gap: float = HEADING_GAP
    note_gap: float = NOTE_GAP
    panel_pad: float = PANEL_PAD
    cell_pad: float = CELL_PAD
    cell_size: float = 9.5        # cuerpo de letra de las celdas
    body_size: float = 9.5        # cuerpo de letra del texto corrido
    max_players: int = None       # filas de convocados (None = todos)
    flow: bool = False            # sin salto de página forzado ni bloques indivisibles


_COMPACT = Layout(section_gap=4 * mm, heading_gap=1.8 * mm, note_gap=1.5 * mm, panel_pad=6,
                  cell_pad=2, cell_size=8.5, body_size=9)
LAYOUTS = (
    Layout(),
    _COMPACT,
    replace(_COMPACT, flow=True),
    *(replace(_COMPACT, max_players=n) for n in (24, 20, MAX_PLAYERS_TABLE)),
    # La última fluye sin huecos: si tampoco cabe en dos páginas, es la que se envía
    replace(_COMPACT, max_players=MAX_PLAYERS_TABLE, flow=True),
)

_fonts_ready = False


def _register_fonts():
    """Registra en reportlab las fuentes de Zyra (solo la primera vez)."""
    global _fonts_ready
    if _fonts_ready:
        return
    for name, file in (("Archivo", "Archivo-Regular.ttf"), ("Archivo-Bold", "Archivo-Bold.ttf"),
                       ("Archivo-Black", "Archivo-ExtraBold.ttf"), ("Syncopate", "Syncopate-Bold.ttf"),
                       ("Syncopate-Italic", "Syncopate-BoldItalic.ttf"), ("Anton", "Anton-Regular.ttf")):
        pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / file)))
    _fonts_ready = True


def _styles(layout=Layout()):
    """Estilos de párrafo del informe, por nombre, con los cuerpos de letra de ``layout``."""
    size, cell = layout.body_size, layout.cell_size
    base = dict(fontName="Archivo", fontSize=size, leading=size * 1.3, textColor=TEXT, alignment=TA_LEFT)
    return {
        "title": ParagraphStyle("title", fontName="Syncopate", fontSize=15, leading=19, textColor=TEXT),
        "subtitle": ParagraphStyle("subtitle", **{**base, "fontSize": 11, "leading": 14, "textColor": MUTED}),
        "section": ParagraphStyle("section", fontName="Syncopate", fontSize=8, leading=11,
                                  textColor=LIME, spaceAfter=layout.heading_gap),
        "subsection": ParagraphStyle("subsection", fontName="Archivo-Bold", fontSize=7.5, leading=9,
                                     textColor=MUTED, spaceAfter=1.5 * mm),
        "body": ParagraphStyle("body", **base),
        "list": ParagraphStyle("list", **{**base, "spaceAfter": 2}),
        "muted": ParagraphStyle("muted", **{**base, "textColor": MUTED, "fontSize": 8.5, "leading": 11}),
        "cell": ParagraphStyle("cell", **{**base, "fontSize": cell, "leading": cell * 1.25}),
        "cell_bold": ParagraphStyle("cell_bold", **{**base, "fontName": "Archivo-Bold", "fontSize": cell,
                                                    "leading": cell * 1.25}),
        "kpi_value": ParagraphStyle("kpi_value", fontName="Anton", fontSize=17, leading=19, textColor=TEXT),
        "kpi_label": ParagraphStyle("kpi_label", fontName="Archivo-Bold", fontSize=7.5, leading=9, textColor=MUTED),
        "small": ParagraphStyle("small", **{**base, "textColor": MUTED, "fontSize": 7.5, "leading": 9.5}),
        "small_body": ParagraphStyle("small_body", **{**base, "fontSize": 8.5, "leading": 11, "spaceAfter": 2}),
        "num": ParagraphStyle("num", fontName="Archivo-Black", fontSize=11, leading=13, textColor=MUTED),
        "hero_title": ParagraphStyle("hero_title", fontName="Archivo-Black", fontSize=10, leading=12, textColor=TEXT),
        "big": ParagraphStyle("big", fontName="Archivo-Black", fontSize=19, leading=21, textColor=LIME),
        "big_label": ParagraphStyle("big_label", fontName="Archivo-Bold", fontSize=5.8, leading=7, textColor=MUTED),
        "card_title": ParagraphStyle("card_title", fontName="Archivo-Bold", fontSize=7, leading=9, textColor=MUTED,
                                     spaceAfter=2 * mm),
        "alt_title": ParagraphStyle("alt_title", fontName="Archivo-Black", fontSize=8.5, leading=10, textColor=TEXT),
        "lineup_title": ParagraphStyle("lineup_title", fontName="Anton", fontSize=11, leading=14,
                                       textColor=LIME, spaceAfter=layout.heading_gap),
    }


def _pips(results, size=6.5):
    """Últimos resultados como círculos (lima = victoria, coral = derrota)."""
    d = Drawing(5 * (size + 2), size + 2)
    for i, won in enumerate(results):
        d.add(Circle(i * (size + 2) + size / 2 + 1, size / 2 + 1, size / 2,
                     fillColor=LIME if won else CORAL, strokeColor=None))
    return d


def _badge(text, fill=LIME, fg=INK, width=16 * mm):
    """Etiqueta redondeada con texto centrado (p. ej. VICTORIA / DERROTA)."""
    d = Drawing(width, 12)
    d.add(Rect(0, 0, width, 12, rx=6, ry=6, fillColor=fill, strokeColor=None))
    d.add(String(width / 2, 3.2, text, fontName="Archivo-Black", fontSize=7, fillColor=fg, textAnchor="middle"))
    return d


def _wl(wins, losses):
    """'3V-2D' (victorias-derrotas) en el idioma activo."""
    return _("%(wins)sV-%(losses)sD") % {"wins": wins, "losses": losses}


def _record(wins, played):
    """'3V-2D · 60%' a partir de victorias y jugados; vacío si no hay partidos."""
    if not played:
        return ""
    return f"{_wl(wins, played - wins)} · {round(wins / played * 100)}%"


def _streak_label(kind, n):
    """'3V' / '2D' (racha de victorias o derrotas) en el idioma activo."""
    return (_("%(n)sV") if kind == "V" else _("%(n)sD")) % {"n": n}


def _streak(streak):
    """Texto de una racha ('3V', '2D'); vacío si no hay (mejor una celda en blanco que un guion)."""
    kind, n = streak
    return _streak_label(kind, n) if kind else ""


def _columns(left, right, left_w):
    """Dos columnas alineadas arriba, sin relleno y separadas por GUTTER."""
    t = Table([[left, right]], colWidths=[left_w + GUTTER, CONTENT_W - left_w - GUTTER])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), GUTTER),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return t


def _panel(content, padding=PANEL_PAD, width=CONTENT_W, fill=SURFACE, border=BORDER):
    """Tarjeta oscura con borde fino (como .z-card); ``fill`` y ``border`` cambian el color (p. ej. la alineación destacada)."""
    t = Table([[content]], colWidths=[width])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), fill),
        ("BOX", (0, 0), (-1, -1), 0.6, border),
        ("ROUNDEDCORNERS", [8, 8, 8, 8]),
        ("LEFTPADDING", (0, 0), (-1, -1), padding),
        ("RIGHTPADDING", (0, 0), (-1, -1), padding),
        ("TOPPADDING", (0, 0), (-1, -1), padding),
        ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
    ]))
    return t


def _data_table(header, rows, col_widths, st, highlight_first=False, pad=CELL_PAD):
    """Tabla con cabecera y filas al estilo de la web.

    ``highlight_first`` marca con una línea lima las dos primeras filas de datos y
    ``pad`` es el relleno vertical de cada fila.
    """
    data = [[Paragraph(h.upper(), st["kpi_label"]) for h in header]] + rows
    t = Table(data, colWidths=col_widths, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), SURFACE_2),
        ("BACKGROUND", (0, 1), (-1, -1), SURFACE),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, BORDER),
        ("BOX", (0, 0), (-1, -1), 0.6, BORDER),
        ("ROUNDEDCORNERS", [8, 8, 8, 8]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), pad),
        ("BOTTOMPADDING", (0, 0), (-1, -1), pad),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    if highlight_first:
        style.append(("LINEBEFORE", (0, 1), (0, 2), 2.5, LIME))
    t.setStyle(TableStyle(style))
    return t


def _kpis(items, st):
    """Fila de indicadores (etiqueta y valor grande) dentro de una tarjeta; un valor vacío se deja en blanco."""
    cells = [[Paragraph(esc(label.upper()), st["kpi_label"]), Paragraph(value or "&nbsp;", st["kpi_value"])] for label, value in items]
    widths = [CONTENT_W / len(items)] * len(items)
    inner = [Table([[c[0]], [c[1]]], colWidths=[widths[0] - 8]) for c in cells]
    for t in inner:
        t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 1),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    t = Table([inner], colWidths=widths)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), SURFACE),
        ("BOX", (0, 0), (-1, -1), 0.6, BORDER),
        ("LINEAFTER", (0, 0), (-2, -1), 0.6, BORDER),
        ("LINEBEFORE", (0, 0), (0, -1), 3, LIME),
        ("ROUNDEDCORNERS", [8, 8, 8, 8]),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t


def draw_page_header(canvas, club_name, right_text):
    """Dibuja el fondo y la cabecera (logo, ZYRA en cursiva, club y ``right_text``) con su filete."""
    canvas.setFillColor(BG)
    canvas.rect(0, 0, PAGE_W, PAGE_H, stroke=0, fill=1)
    top = PAGE_H - 11 * mm
    if LOGO.exists():
        canvas.drawImage(str(LOGO), MARGIN, top - 3.2 * mm, width=7 * mm, height=7 * mm, mask="auto")
    canvas.setFillColor(TEXT)
    canvas.setFont("Syncopate-Italic", 12)
    canvas.drawString(MARGIN + 9 * mm, top - 1.3 * mm, "ZYRA")
    canvas.setFont("Archivo-Bold", 8)
    canvas.setFillColor(MUTED)
    canvas.drawRightString(PAGE_W - MARGIN, top, club_name.upper())
    canvas.drawRightString(PAGE_W - MARGIN, top - 3.8 * mm, right_text)
    canvas.setStrokeColor(BORDER)
    canvas.line(MARGIN, top - 6 * mm, PAGE_W - MARGIN, top - 6 * mm)


def made_with_zyra():
    """Texto del pie «Hecho con Zyra · dominio» (solo «Hecho con Zyra» si no hay SITE_URL) y su enlace."""
    site = settings.SITE_URL
    host = site.split("://", 1)[-1] if site else ""
    return (f"{_('Hecho con Zyra')} · {host}" if host else _("Hecho con Zyra")), site


def draw_made_with(canvas, x, align="center"):
    """Dibuja en el pie «Hecho con Zyra · dominio» en ``x`` (enlazado a la web si hay SITE_URL)."""
    text, url = made_with_zyra()
    canvas.setFont("Archivo", 7)
    width = canvas.stringWidth(text, "Archivo", 7)
    left = {"center": x - width / 2, "right": x - width}.get(align, x)
    canvas.drawString(left, 8 * mm, text)
    if url:
        canvas.linkURL(url, (left, 7 * mm, left + width, 11 * mm), relative=0)


def _on_page(canvas, doc, report, total):
    """Dibuja el fondo, la cabecera (logo, club y fecha) y el pie («Página n de ``total``»)."""
    canvas.saveState()
    draw_page_header(canvas, report["club"].name,
                     _("Generado el %(date)s") % {"date": timezone.localtime().strftime("%d/%m/%Y %H:%M")})
    # Pie
    canvas.setFont("Archivo", 7)
    canvas.drawString(MARGIN, 8 * mm, _("Informe automático de convocatoria · Zyra"))
    draw_made_with(canvas, PAGE_W / 2)
    canvas.drawRightString(PAGE_W - MARGIN, 8 * mm, _("Página %(page)s de %(total)s") % {"page": doc.page, "total": total})
    canvas.restoreState()


CELL_X_PAD = 10  # relleno horizontal de una celda (5 pt por lado)


def _fit(text, width, font="Archivo-Bold", size=8):
    """Recorta ``text`` con «…» para que quepa en una línea de ``width`` puntos."""
    text = str(text)
    if pdfmetrics.stringWidth(text, font, size) <= width:
        return text
    while text and pdfmetrics.stringWidth(text.rstrip() + "…", font, size) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _player_label(player, width, font="Archivo-Bold", size=8):
    """Nombre corto del jugador en una sola línea de ``width`` puntos.

    Si no cabe entero se abrevia el nombre de pila («F. J. FERNÁNDEZ») y, como
    último recurso, se recorta con «…»: así cada jugador ocupa una fila y la
    tabla no crece con los nombres largos.
    """
    full = player.short_name.upper()
    if pdfmetrics.stringWidth(full, font, size) <= width:
        return full
    initials = " ".join(f"{part[0]}." for part in player.name.split() if part)
    return _fit(f"{initials} {player.get_first_last_name()}".strip().upper(), width, font, size)


def _pair_label(pair, width, font="Archivo-Bold", size=8):
    """'JUGADOR A / JUGADOR B' en una línea de ``width`` puntos (cada nombre en su mitad si no cabe)."""
    name = pair.name.upper()
    if pdfmetrics.stringWidth(name, font, size) <= width:
        return name
    half = (width - pdfmetrics.stringWidth(" / ", font, size)) / 2
    return f"{_player_label(pair.a.player, half, font, size)} / {_player_label(pair.b.player, half, font, size)}"


def _pair_label_text(row, width, font="Archivo-Bold", size=8):
    """Como ``_pair_label`` para una fila del análisis (``label`` y los dos ``Player`` en ``players``)."""
    name = row["label"].upper()
    if pdfmetrics.stringWidth(name, font, size) <= width:
        return name
    half = (width - pdfmetrics.stringWidth(" / ", font, size)) / 2
    return f"{_player_label(row['players'][0], half, font, size)} / {_player_label(row['players'][1], half, font, size)}"


def _fmt_points(value):
    """Puntos esperados con un decimal ('5,2'); sin decimal si es entero."""
    return f"{value:.1f}".replace(".", ",") if value % 1 else str(int(value))


def _gain_line(summary):
    """Frase sobre los puntos que la recomendación gana frente a un reparto medio (vacía si no hay ganancia)."""
    gain = summary["gain"]
    if gain is not None and gain > 0:
        return _("La alineación A espera %(gain)s puntos más que un reparto medio de estos convocados (de %(total)s "
                 "puntos en juego).") % {"gain": _fmt_points(gain), "total": summary["total"]}
    return _("Con estos convocados la alineación A no mejora de forma apreciable a un reparto medio.")


def _dots(filled, total=4):
    """Fiabilidad dibujada como ``total`` puntos, ``filled`` de ellos llenos."""
    size, gap = 3, 3
    d = Drawing(total * (2 * size + gap), 2 * size)
    for i in range(total):
        d.add(Circle(size + i * (2 * size + gap), size, size,
                     fillColor=LIME if i < filled else SURFACE_2, strokeColor=BORDER, strokeWidth=0.5))
    return d


HERO_FILL = colors.HexColor("#141711")
HERO_BORDER = colors.HexColor("#2F3A12")
ROW_FILL = colors.HexColor("#0D0D0D")
AMBER = colors.HexColor("#FFB020")
CORAL_DARK = colors.HexColor("#3A1D1F")
BAR_DIM = colors.HexColor("#7C9A1B")


def _level_bar(level, level_range, width, height=13):
    """Nivel (0-100) como barra con su cifra encima; la barra va de ``level_range[0]`` a ``level_range[1]``."""
    lo, hi = level_range
    frac = max(0.06, min(1.0, (level - lo) / (hi - lo))) if hi > lo else 0.5
    d = Drawing(width, height)
    d.add(String(0, height - 6.5, f"{_('Nivel').upper()} {level}", fontName="Archivo-Bold", fontSize=6.5, fillColor=MUTED))
    d.add(Rect(0, 0, width, 3.5, rx=1.7, ry=1.7, fillColor=SURFACE_2, strokeColor=None))
    d.add(Rect(0, 0, width * frac, 3.5, rx=1.7, ry=1.7, fillColor=LIME, strokeColor=None))
    return d


def _reliability(dots, width=22 * mm):
    """Puntos de fiabilidad con su etiqueta debajo."""
    d = Drawing(width, 13)
    size, gap = 2.6, 2.6
    for i in range(4):
        d.add(Circle(size + i * (2 * size + gap), 9.5, size, fillColor=LIME if i < dots else SURFACE_2,
                     strokeColor=BORDER, strokeWidth=0.4))
    d.add(String(0, 0.5, _("FIABILIDAD"), fontName="Archivo-Bold", fontSize=5.5, fillColor=MUTED))
    return d


def _together(games):
    """'3 partidos juntos' o 'primera vez juntos'."""
    return (ngettext("%(n)s partido juntos", "%(n)s partidos juntos", games) % {"n": games}) if games \
        else _("primera vez juntos")


def _hero_rows(item, summary, snp, width, st, size):
    """Filas de la alineación destacada: una tarjeta por pareja (partido, valor, nombres, nivel, fiabilidad)."""
    out = []
    level_w, rel_w, num_w, badge_w = 36 * mm, 22 * mm, 6 * mm, 15 * mm
    for row in item["rows"]:
        top = snp and row["value"] == 3
        name_w = width - 2 * 8 - num_w - level_w - rel_w - (badge_w if snp else 0) - 4 * 6
        sub = [_("Suma SNP") + f" <font color='#B4F100'>{row['snp_sum']:g}</font>"] if snp else []
        sub.append(_together(row["games_together"]))
        if row["dots"] <= 1:
            sub.append(f"<font color='#FFB020'><b>{_('POCOS DATOS')}</b></font>")
        pair = [Paragraph(f"<b>{esc(_pair_label_text(row, name_w, size=size + 1))}</b>",
                          ParagraphStyle("hp", parent=st["cell"], fontSize=size + 1, leading=(size + 1) * 1.2)),
                Paragraph(" · ".join(sub), st["small"])]
        cells = [Paragraph(f"<font color='#A3A3A3'><b>{row['n']}</b></font>", st["num"])]
        widths = [num_w]
        if snp:
            cells.append(_badge(_("%(n)s PTS") % {"n": row["value"]}, fill=LIME if top else SURFACE_2,
                                fg=INK if top else TEXT, width=badge_w))
            widths.append(badge_w)
        cells += [pair, _level_bar(row["level"], summary["level_range"], level_w), _reliability(row["dots"], rel_w)]
        widths += [name_w, level_w, rel_w]
        t = Table([cells], colWidths=widths)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), ROW_FILL), ("BOX", (0, 0), (-1, -1), 0.6, HERO_BORDER if top else BORDER),
            ("ROUNDEDCORNERS", [6, 6, 6, 6]), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (-3, 0), (-3, 0), 10), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        out += [t, Spacer(1, 1.3 * mm)]
    return out


def _hero(item, summary, report, snp, st, layout):
    """Tarjeta de la alineación recomendada: puntos esperados, filas de parejas y fichas (descansan, estabilidad)."""
    inner_w = CONTENT_W - 2 * layout.panel_pad
    if summary["considered"]:
        subtitle = _("Mejor de %(n)s combinaciones valoradas") % {"n": f"{summary['considered']:,}".replace(",", ".")}
        if snp:
            subtitle += " · " + _("orden fijado por la suma de puntos SNP (art. 15.1)")
    else:
        subtitle = ""
    left = [Paragraph(esc(item["title"].upper()), st["hero_title"]), Paragraph(esc(subtitle), st["small"])]
    gain = summary["gain"]
    big = [[Paragraph(f"{_fmt_points(item['expected'])}<font size=9 color='#A3A3A3'> / {summary['total']}</font>", st["big"]),
            Paragraph(f"+{_fmt_points(gain)}" if gain and gain > 0 else "0", st["big"])],
           [Paragraph(_("PUNTOS ESPERADOS"), st["big_label"]), Paragraph(_("SOBRE UN REPARTO MEDIO"), st["big_label"])]]
    big_t = Table(big, colWidths=[30 * mm, 34 * mm])
    big_t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    head = Table([[left, big_t]], colWidths=[inner_w - 64 * mm, 64 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    chips = []
    if item["bench"]:
        names = ", ".join(f.short_name for f in item["bench"][:MAX_BENCH_NAMES])
        if len(item["bench"]) > MAX_BENCH_NAMES:
            names = _("%(names)s y %(n)s más") % {"names": names, "n": len(item["bench"]) - MAX_BENCH_NAMES}
        chips.append(_("Descansan: %(names)s") % {"names": names})
    if summary["robust_pct"] is not None:
        chips.append(_("Mejor en el %(pct)s %% de las simulaciones") % {"pct": summary["robust_pct"]})
    block = [head, Spacer(1, 2.5 * mm), *_hero_rows(item, summary, snp, inner_w, st, layout.cell_size)]
    if chips:
        block.append(Paragraph(esc("  ·  ".join(chips)), st["muted"]))
    return _panel(block, layout.panel_pad, fill=HERO_FILL, border=HERO_BORDER)


def _balance_chart(item, summary, snp, width, height=22 * mm):
    """Barras por pareja (suma SNP o, sin SNP, nivel), de la 1 a la última."""
    values = [row["snp_sum"] if snp else row["level"] for row in item["rows"]]
    top = max(values) or 1
    n = len(values)
    slot = width / n
    d = Drawing(width, height + 9)
    for i, value in enumerate(values):
        h = max(2, height * value / top)
        d.add(Rect(i * slot + slot * 0.12, 9, slot * 0.76, h, rx=1.5, ry=1.5, fillColor=LIME if i < 2 else BAR_DIM, strokeColor=None))
        label = f"{value / 1000:.1f}k".replace(".", ",") if snp and top >= 1000 else f"{value:g}"
        d.add(String(i * slot + slot / 2, 0, label, fontName="Archivo", fontSize=6.5, fillColor=MUTED, textAnchor="middle"))
    return d


def _why_cards(item, summary, snp, st, layout):
    """Dos tarjetas: por qué esta alineación y equilibrio del equipo."""
    gap = 4 * mm
    w = (CONTENT_W - gap) / 2
    pad = layout.panel_pad
    left = [Paragraph(_("POR QUÉ ESTA ALINEACIÓN"), st["card_title"])] + [
        Paragraph(f"<font color='#B4F100' size='13'><b>·</b></font> {esc(reason)}", st["small_body"]) for reason in item["reasons"]]
    title = _("EQUILIBRIO DEL EQUIPO · SUMA SNP") if snp else _("EQUILIBRIO DEL EQUIPO · NIVEL")
    legend = _("Pareja 1 a %(n)s") % {"n": len(item["rows"])}
    right = [Paragraph(title, st["card_title"]), _balance_chart(item, summary, snp, w - 2 * pad),
             Paragraph(legend, st["small"])]
    t = Table([[_panel(left, pad, width=w), "", _panel(right, pad, width=w)]], colWidths=[w, gap, w])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _alternative_card(item, width, st, layout):
    """Tarjeta de una alternativa: título, diferencia de puntos, parejas y qué cambia."""
    pad = layout.panel_pad
    if item["equivalent"]:
        tag = _badge("= " + _("IGUAL"), fill=SURFACE_2, fg=MUTED, width=17 * mm)
    else:
        tag = _badge(f"-{_fmt_points(-item['delta_expected'])} " + _("PTS"), fill=CORAL_DARK, fg=CORAL, width=17 * mm)
    head = Table([[Paragraph(esc(item["title"].upper()), st["alt_title"]), tag]], colWidths=[width - 2 * pad - 19 * mm, 19 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    name_w = width - 2 * pad - 6 * mm
    rows = [Paragraph(f"<font color='#B4F100'><b>{row['n']}</b></font>  "
                      f"{esc(_pair_label_text(row, name_w, 'Archivo', layout.cell_size))}", st["small_body"])
            for row in item["rows"]]
    block = [head, Spacer(1, 2 * mm), *rows, Spacer(1, 1.5 * mm),
             Paragraph(esc(item["explanation"]), st["small"])]
    return _panel(block, pad, width=width)


def esc(value):
    """Texto escrito por los usuarios (nombres de equipos y jugadores) dentro de un Paragraph:
    reportlab interpreta < > & como etiquetas, así que sin escaparlos un nombre podía meter
    formato en el PDF o hacer fallar su generación (y con ella el envío del informe)."""
    return xml_escape(str(value))


def _story(report, layout):
    """Flowables del informe con la densidad y el reparto de ``layout``."""
    st = _styles(layout)
    match, venue = report["match"], report["venue_label"]
    own = match.local if match.own_is_local else match.visiting
    cell_size, pad = layout.cell_size, layout.cell_pad
    comp = report["competition"]
    snp = comp.has_snp  # sin puntos SNP no hay columnas SNP ni orden de juego
    story = []

    def section(text):
        """Título de sección; sin saltos forzados no se queda solo al pie de una página."""
        if layout.flow:
            story.append(CondPageBreak(MIN_ROWS_AFTER_HEADING))
        story.append(Paragraph(text, st["section"]))

    # ---------------- Página 1 ----------------
    story.append(Paragraph(_("%(own)s VS %(rival)s") % {"own": esc(str(own).upper()), "rival": esc(str(report["rival"]).upper())}, st["title"]))
    story.append(Spacer(1, 1 * mm))
    if match.neutral_venue:
        subtitle = _("%(date)s · <font color='#B4F100'><b>%(venue)s</b></font> · temporada %(season)s")
    else:
        subtitle = _("%(date)s · jugáis como <font color='#B4F100'><b>%(venue)s</b></font> · temporada %(season)s")
    story.append(Paragraph(
        subtitle % {
            "date": f"{match.start_date:%d/%m/%Y}",
            "venue": venue.upper(), "season": match.season},
        st["subtitle"]))
    story.append(Spacer(1, 5 * mm if layout.section_gap >= SECTION_GAP else 3 * mm))

    s = report["season"]
    prec = report["precedents"]
    prec_w = sum(p["outcome"] == "V" for p in prec)
    story.append(_kpis([
        (_("Convocados"), str(len(report["called"]))),
        (_("Temporada"), _wl(s['won'], s['played'] - s['won'])),
        (_("Como %(venue)s") % {"venue": venue}, _wl(s['venue_won'], s['venue_played'] - s['venue_won'])),
        ((_("Vs %(rival)s") % {"rival": report['rival']})[:22], _wl(prec_w, len(prec) - prec_w) if prec else ""),
    ], st))


    # Alineación recomendada (la A) con su porqué; las alternativas van en la página 2
    summary = report["analysis"]
    lineups = report["lineups"]
    alternatives = lineups[1:]
    story.append(Spacer(1, layout.section_gap))
    section(_("ALINEACIÓN RECOMENDADA"))
    if not report["enough_players"]:
        story.append(Paragraph(_("Hacen falta al menos %(n)s convocados para proponer una alineación.")
                               % {"n": comp.players_per_lineup}, st["body"]))
    elif lineups and summary:
        story.append(_hero(lineups[0], summary, report, snp, st, layout))
        story.append(Spacer(1, layout.note_gap + 1 * mm))
        story.append(_why_cards(lineups[0], summary, snp, st, layout))
        notes = [summary["equivalent_text"], summary["quality"], summary["mode_text"] if summary["mode"] != "complete" else "",
                 *summary["warnings"]]
        story.append(Spacer(1, layout.note_gap))
        story.append(Paragraph(esc(" ".join(n for n in notes if n)), st["muted"]))

    # Precedentes y rachas, en dos columnas
    prec_col_w = CONTENT_W * 0.56 - GUTTER
    if prec:
        prec_rows = [[Paragraph(f"{p['date']:%d/%m/%Y}", st["cell"]), Paragraph(p["venue"], st["cell"]),
                      Paragraph(f"<b>{p['score']}</b>", st["cell"]),
                      _badge(_("VICTORIA") if p["outcome"] == "V" else _("DERROTA") if p["outcome"] == "D" else _("EMPATE"),
                             fill=LIME if p["outcome"] == "V" else CORAL if p["outcome"] == "D" else MUTED)]
                     for p in prec]
        prec_block = [Paragraph(_("PRECEDENTES CONTRA %(rival)s") % {"rival": esc(str(report['rival']).upper())}, st["section"]),
                      _data_table([_("Fecha"), _("Sede"), _("Puntos"), ""], prec_rows,
                                  [22 * mm, 22 * mm, 18 * mm, prec_col_w - 62 * mm], st, pad=pad)]
    else:
        prec_block = [Paragraph(_("PRECEDENTES CONTRA %(rival)s") % {"rival": esc(str(report['rival']).upper())}, st["section"]),
                      Paragraph(_("Primer enfrentamiento contra este equipo."), st["muted"])]

    streak_w = CONTENT_W - prec_col_w - GUTTER - 18  # columna derecha menos la etiqueta «3V»

    def streak_lines(items, color):
        """Una línea por jugador en racha, o un aviso si no hay ninguno."""
        if not items:
            return [Paragraph(_("Nadie con 2 o más resultados seguidos."), st["muted"])]
        return [Paragraph(f"<font color='{color}'><b>{_streak_label(f.streak[0], f.streak[1])}</b></font>  "
                          f"{esc(_player_label(f.player, streak_w, 'Archivo', layout.body_size))}", st["list"])
                for f in items]

    streak_block = [Paragraph(_("JUGADORES EN RACHA"), st["section"]),
                    *streak_lines(report["hot"], "#B4F100"),
                    Spacer(1, 3 * mm if layout.section_gap >= SECTION_GAP else 2 * mm),
                    Paragraph(_("EN MALA RACHA"), st["subsection"]),
                    *streak_lines(report["cold"], "#FF5C63")]
    story.append(Spacer(1, layout.section_gap))
    story.append(_columns(prec_block, streak_block, prec_col_w))


    # ---------------- Página 2 ----------------
    if layout.flow:
        story.append(Spacer(1, layout.section_gap))
    else:
        story.append(PageBreak())
    if alternatives and summary:
        section(_("ALTERNATIVAS VALORADAS"))
        gap = 4 * mm
        w = (CONTENT_W - gap) / 2
        cards = [_alternative_card(item, w, st, layout) for item in alternatives]
        row = [cards[0], "", cards[1] if len(cards) > 1 else ""]
        alt_t = Table([row], colWidths=[w, gap, w])
        alt_t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
        story.append(alt_t)
        discarded = max(0, summary["considered"] - len(lineups))
        story.append(Spacer(1, layout.note_gap))
        story.append(Paragraph(esc(_("Se han descartado %(n)s combinaciones más.") % {"n": f"{discarded:,}".replace(",", ".")}
                                   + ((" " + summary["robust"]) if summary["robust"] else "")), st["muted"]))

    # Convocados
    players = report["players"]
    shown = players[:layout.max_players] if layout.max_players else players
    story.append(Spacer(1, layout.section_gap))
    neutral = match.neutral_venue  # sin local ni visitante no hay columna «Como …»
    section(_("CONVOCADOS · RENDIMIENTO") if neutral else _("CONVOCADOS · RENDIMIENTO COMO %(venue)s") % {"venue": venue.upper()})
    widths = list(PLAYER_COLS if snp else PLAYER_COLS_NO_SNP)
    venue_at = 2 if snp else 1
    if neutral:
        widths[0] += widths.pop(venue_at)
    name_w = widths[0] - CELL_X_PAD
    usage = report["usage"]

    def last_played(f):
        """Fecha del último partido disputado por el convocado; vacía si aún no ha jugado."""
        last = usage[f.player.id]["last"]
        return f"{last:%d/%m/%y}" if last else ""

    player_rows = [[
        Paragraph(f"<b>{esc(_player_label(f.player, name_w, size=cell_size))}</b>", st["cell"]),
        *([Paragraph(f"{f.snp:g}" if f.snp else "", st["cell"])] if snp else []),
        *([] if neutral else [Paragraph(_record(f.venue_wins, f.venue_played), st["cell"])]),
        Paragraph(_record(f.wins, f.played), st["cell"]),
        Paragraph(f"<b>{usage[f.player.id]['games']}</b>/{usage[f.player.id]['calls']}", st["cell"]),
        Paragraph(last_played(f), st["cell"]),
        Paragraph(f"<font color='{'#B4F100' if f.streak[0] == 'V' else '#FF5C63'}'><b>{_streak(f.streak)}</b></font>", st["cell"]),
        _pips(f.form),
    ] for f in shown]
    story.append(_data_table(
        [_("Jugador"), *(["SNP"] if snp else []), *([] if neutral else [_("Como %(venue)s") % {"venue": venue}]),
         _("Global"), _("Jug./Conv."),
         _("Último"), _("Racha"), _("Forma")],
        player_rows, widths, st, pad=pad))
    note = _("Jug./Conv.: partidos jugados / convocatorias en las que se apuntó esta temporada, sin contar "
             "esta convocatoria ni este partido. Último: fecha del último partido disputado.")
    if report["competitive_only"]:
        note += " " + _("Estadísticas calculadas solo con enfrentamientos competitivos.")
    if len(players) > len(shown):
        note += " " + _("%(n)s convocados más no caben en la tabla.") % {"n": len(players) - len(shown)}
    story.append(Spacer(1, layout.note_gap))
    story.append(Paragraph(note, st["muted"]))

    if report.get("other_competitions"):
        story.append(Spacer(1, layout.section_gap))
        section(_("OTRAS COMPETICIONES · TEMPORADA %(season)s") % {"season": match.season})
        other_rows = [[
            Paragraph(f"<b>{esc(_player_label(r['player'], 70 * mm - CELL_X_PAD, size=cell_size))}</b>", st["cell"]),
            Paragraph(esc(f"{r['club'].rules.name} · {r['club'].name}"), st["cell"]),
            Paragraph(_record(r["wins"], r["played"]) or "0", st["cell"]),
        ] for r in report["other_competitions"]]
        story.append(_data_table([_("Jugador"), _("Competición"), _("Partidos")], other_rows,
                                 [70 * mm, CONTENT_W - 110 * mm, 40 * mm], st, pad=pad))
        story.append(Spacer(1, layout.note_gap))
        story.append(Paragraph(_("Solo convocados con cuenta enlazada. Es informativo: no cuenta en las "
                                 "alineaciones recomendadas."), st["muted"]))


    story.append(Spacer(1, layout.section_gap))
    section(_("PAREJAS CON HISTORIAL ENTRE LOS CONVOCADOS"))
    if report["pairs"]:
        pair_col = 84 * mm if snp else 102 * mm
        pair_name_w = pair_col - CELL_X_PAD
        pair_rows = [[
            Paragraph(f"<b>{esc(_pair_label(p, pair_name_w, size=cell_size))}</b>", st["cell"]),
            *([Paragraph(f"{p.snp_sum:g}", st["cell"])] if snp else []),
            *([] if neutral else [Paragraph(_record(p.venue_wins, p.venue_played), st["cell"])]),
            Paragraph(_record(p.wins, p.played), st["cell"]),
            Paragraph(_streak(p.streak), st["cell"]),
        ] for p in report["pairs"]]
        story.append(_data_table([_("Pareja"), *([_("Suma SNP")] if snp else []),
                                  *([] if neutral else [_("Como %(venue)s") % {"venue": venue}]), _("Juntos"), _("Racha")],
                                 pair_rows, [pair_col + (30 * mm if neutral else 0), *([18 * mm] if snp else []),
                                             *([] if neutral else [30 * mm]), 30 * mm, 20 * mm], st, pad=pad))
    else:
        story.append(Paragraph(_("Ninguna pareja de convocados ha jugado junta todavía."), st["muted"]))

    story.append(Spacer(1, layout.section_gap))
    if snp:
        format_note = _("Formato SNP: 5 partidos; los partidos 1 y 2 valen 3 puntos y los 3, 4 y 5 valen 2. Las parejas se "
                        "ordenan por la suma de puntos SNP de sus jugadores y se necesitan 7 de 12 puntos para ganar la "
                        "eliminatoria. Las estimaciones se basan en el historial del club y son orientativas.")
    else:
        format_note = _("Formato %(competition)s: %(games)s partidos de 1 punto y gana la eliminatoria quien gana "
                        "%(needed)s. Las parejas se cruzan por sorteo, así que no hay orden de juego. Las alineaciones "
                        "se basan en el historial y la afinidad de los convocados y son orientativas.") % {
            "competition": comp.name, "games": comp.games, "needed": comp.total_points // 2 + 1}
    story.append(Paragraph(format_note, st["muted"]))
    return story


def _build(report, layout, total=2):
    """Maqueta el informe con ``layout``; devuelve (bytes del PDF, número de páginas)."""
    match = report["match"]
    own = match.local if match.own_is_local else match.visiting
    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=TOP_MARGIN, bottomMargin=BOTTOM_MARGIN,
        title=_("Informe de convocatoria · %(own)s vs %(rival)s") % {"own": own, "rival": report['rival']}, author="Zyra",
    )
    # Marco sin relleno: los títulos y las tablas (que miden CONTENT_W) quedan alineados al mismo margen
    frame = Frame(MARGIN, BOTTOM_MARGIN, CONTENT_W, PAGE_H - TOP_MARGIN - BOTTOM_MARGIN,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(frames=[frame], onPage=lambda c, d: _on_page(c, d, report, total))])
    doc.build(_story(report, layout))
    return buffer.getvalue(), doc.page


def render_report(report):
    """Devuelve los bytes del PDF.

    Usa la primera distribución de ``LAYOUTS`` que cabe en dos páginas; si ninguna
    cabe, la última (el contenido sigue de una página a otra sin huecos). El pie
    numera sobre el total real de páginas.
    """
    _register_fonts()
    for layout in LAYOUTS[:-1]:
        try:
            pdf, pages = _build(report, layout)
        except LayoutError:  # un bloque indivisible más alto que una página: solo cabe fluyendo
            continue
        if pages <= 2:
            return pdf
    layout = LAYOUTS[-1]
    pdf, pages = _build(report, layout)
    return pdf if pages == 2 else _build(report, layout, total=pages)[0]
