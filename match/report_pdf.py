"""
PDF del informe de convocatoria con el estilo editorial de Zyra: fondo oscuro, tipografía
limpia, separadores finos en lugar de tarjetas y el lima solo para lo recomendado.
Pensado para caber en dos páginas A4: la primera con el contexto del partido y la alineación
recomendada; la segunda con las alternativas, los convocados y las parejas con historial.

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
from reportlab.graphics.shapes import Circle, Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus.doctemplate import LayoutError
from reportlab.platypus import (
    BaseDocTemplate, CondPageBreak, Flowable, Frame, HRFlowable, KeepTogether, PageBreak, PageTemplate, Paragraph, Spacer, Table,
    TableStyle,
)

# Paleta: casi negro, grises para lo secundario y lima solo para lo recomendado o ganado
BG = colors.HexColor("#0B0B0B")
TEXT = colors.HexColor("#F4F4F4")
MUTED = colors.HexColor("#A3A3A3")
MUTED_2 = colors.HexColor("#5C5C5C")
LINE = colors.HexColor("#262626")
LINE_2 = colors.HexColor("#3A3A3A")
LIME = colors.HexColor("#B4F100")
CORAL = colors.HexColor("#FF5C63")
BORDER = LINE_2
# Tarjetas del informe mensual (match/monthly_pdf.py), que sigue con el estilo anterior
SURFACE = colors.HexColor("#151515")
SURFACE_2 = colors.HexColor("#1D1D1D")
INK = colors.HexColor("#0A0A0A")
HEX_LIME, HEX_CORAL, HEX_MUTED, HEX_TEXT, HEX_SOFT = "#B4F100", "#FF5C63", "#A3A3A3", "#F4F4F4", "#CFCFCF"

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
HEADING_GAP = 2.5 * mm      # título de sección -> su contenido
NOTE_GAP = 2 * mm          # tabla -> nota aclaratoria
GUTTER = 6 * mm            # separación entre columnas
PANEL_PAD = 9              # relleno interior de las tarjetas del informe mensual (pt)
ED_GUTTER = 7 * mm         # separación entre columnas del informe de convocatoria
CELL_PAD = 3.5             # relleno vertical de las filas de las tablas del informe mensual (pt)
CELL_X_PAD = 6             # relleno derecho de una celda (pt)

# Anchos de la tabla de convocados (Jugador, SNP, Global, Como sede, Forma, Racha, Jug./Conv., Último):
# el SNP (hasta «14062.5») y los registros caben en una sola línea; el nombre se abrevia solo
PLAYER_COLS = [40 * mm, 16 * mm, 30 * mm, 30 * mm, 16 * mm, 12 * mm, 18 * mm, 20 * mm]
assert abs(sum(PLAYER_COLS) - CONTENT_W) < 0.01
# Sin puntos SNP (LAPI) la columna SNP desaparece y su ancho pasa al nombre
PLAYER_COLS_NO_SNP = [PLAYER_COLS[0] + PLAYER_COLS[1], *PLAYER_COLS[2:]]

MAX_PLAYERS_TABLE = 16     # filas de convocados en las distribuciones más apretadas
MAX_BENCH_NAMES = 8        # nombres en «Descansan»; el resto se cuenta
MIN_ROWS_AFTER_HEADING = 22 * mm  # sin salto forzado, un título no se queda solo al pie
NUM_COL = 21 * mm          # columna «Partido» de las tablas de alineación
LEVEL_COL, REL_COL, SUM_COL = 15 * mm, 22 * mm, 24 * mm


@dataclass(frozen=True)
class Layout:
    """Densidad y reparto del informe.

    Los valores por defecto son la distribución normal; las demás de ``LAYOUTS``
    aprietan el espaciado y la letra, dejan fluir el contenido sin salto forzado y,
    en último caso, limitan las filas de convocados.
    """
    section_gap: float = 5.5 * mm
    heading_gap: float = HEADING_GAP
    note_gap: float = NOTE_GAP
    cell_pad: float = 2.7
    cell_size: float = 9.5        # cuerpo de letra de las celdas
    body_size: float = 9.5        # cuerpo de letra del texto corrido
    max_players: int = None       # filas de convocados (None = todos)
    flow: bool = False            # sin salto de página forzado
    compact_alts: bool = False    # las alternativas en una línea por pareja
    compact_hero: bool = False    # la alineación recomendada también en una línea por pareja
    bars: bool = True             # línea de porcentaje bajo cada registro


_COMPACT = Layout(section_gap=5 * mm, heading_gap=2 * mm, note_gap=1.5 * mm, cell_pad=1.4, cell_size=8.5,
                  body_size=9, compact_alts=True, bars=False)
_TIGHT = replace(_COMPACT, section_gap=3 * mm, heading_gap=1.2 * mm, note_gap=1 * mm, cell_pad=0.9, cell_size=8,
                 body_size=8.5, flow=True, compact_hero=True)
LAYOUTS = (
    Layout(compact_alts=True),
    _COMPACT,
    replace(_COMPACT, flow=True),
    _TIGHT,
    *(replace(_TIGHT, max_players=n) for n in (24, 20, MAX_PLAYERS_TABLE)),
    # La última fluye sin huecos: si tampoco cabe en dos páginas, es la que se envía
    replace(_TIGHT, max_players=MAX_PLAYERS_TABLE),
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
    base = dict(fontName="Archivo", fontSize=size, leading=size * 1.35, textColor=TEXT, alignment=TA_LEFT)
    return {
        # Estilos del informe mensual
        "title": ParagraphStyle("title", fontName="Syncopate", fontSize=15, leading=19, textColor=TEXT),
        "subtitle": ParagraphStyle("subtitle", **{**base, "fontSize": 11, "leading": 14, "textColor": MUTED}),
        "section": ParagraphStyle("section", fontName="Syncopate", fontSize=8, leading=11,
                                  textColor=LIME, spaceAfter=layout.heading_gap),
        "cell_bold": ParagraphStyle("cell_bold", **{**base, "fontName": "Archivo-Bold", "fontSize": cell,
                                                    "leading": cell * 1.25}),
        "kpi_value": ParagraphStyle("kpi_value", fontName="Anton", fontSize=17, leading=19, textColor=TEXT),
        "kpi_label": ParagraphStyle("kpi_label", fontName="Archivo-Bold", fontSize=7.5, leading=9, textColor=MUTED),
        "headline": ParagraphStyle("headline", **{**base, "fontName": "Archivo-Bold", "fontSize": 28, "leading": 30}),
        "headline_light": ParagraphStyle("headline_light", **{**base, "fontSize": 28, "leading": 30}),
        "versus": ParagraphStyle("versus", **{**base, "fontSize": 10, "leading": 16, "textColor": MUTED_2}),
        "heading": ParagraphStyle("heading", **{**base, "fontSize": 13.5, "leading": 16, "spaceAfter": layout.heading_gap}),
        "body": ParagraphStyle("body", **base),
        "list": ParagraphStyle("list", **{**base, "fontSize": 9, "leading": 12, "textColor": colors.HexColor(HEX_SOFT)}),
        "muted": ParagraphStyle("muted", **{**base, "textColor": MUTED, "fontSize": 8.5, "leading": 11.5}),
        "small": ParagraphStyle("small", **{**base, "textColor": MUTED, "fontSize": 7.5, "leading": 10}),
        "cell": ParagraphStyle("cell", **{**base, "fontSize": cell, "leading": cell * 1.25}),
        "cell_muted": ParagraphStyle("cell_muted", **{**base, "fontSize": cell, "leading": cell * 1.25, "textColor": MUTED}),
        "name": ParagraphStyle("name", **{**base, "fontName": "Archivo-Bold", "fontSize": cell + 0.5, "leading": (cell + 0.5) * 1.3}),
        "fact": ParagraphStyle("fact", **{**base, "fontSize": 22, "leading": 24}),
        "fact_text": ParagraphStyle("fact_text", **{**base, "fontSize": 13, "leading": 15}),
        "hero": ParagraphStyle("hero", **{**base, "fontSize": 44, "leading": 47}),
        "hero_a": ParagraphStyle("hero_a", **{**base, "fontSize": 44, "leading": 52, "textColor": LIME}),
        "num": ParagraphStyle("num", **{**base, "fontSize": 17, "leading": 19}),
        "num_inline": ParagraphStyle("num_inline", **{**base, "fontSize": 13, "leading": 15}),
        "streak": ParagraphStyle("streak", **{**base, "fontSize": cell + 2, "leading": (cell + 2) * 1.2}),
    }


class Kicker(Flowable):
    """Etiqueta en mayúsculas pequeñas con tracking, en gris (o ``color``); una sola línea."""

    def __init__(self, text, color=MUTED, size=6.5, space=1.1, after=0):
        """Guarda el texto (en mayúsculas), el color, el cuerpo, el espaciado entre letras y el hueco inferior."""
        super().__init__()
        self.text, self.color, self.size, self.space, self.after = str(text).upper(), color, size, space, after
        self.hAlign = "LEFT"

    def wrap(self, avail_w, avail_h):
        """Ocupa todo el ancho y la altura de una línea más el espacio posterior."""
        return avail_w, self.size + 2 + self.after

    def draw(self):
        """Dibuja el texto con espaciado entre letras."""
        t = self.canv.beginText(0, self.after)
        t.setFont("Archivo-Bold", self.size)
        t.setCharSpace(self.space)
        t.setFillColor(self.color)
        t.textOut(self.text)
        self.canv.drawText(t)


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

CELL_X = CELL_X_PAD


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


def _fit(text, width, font="Archivo-Bold", size=8):
    """Recorta ``text`` con «…» para que quepa en una línea de ``width`` puntos."""
    text = str(text)
    if pdfmetrics.stringWidth(text, font, size) <= width:
        return text
    while text and pdfmetrics.stringWidth(text.rstrip() + "…", font, size) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _player_label(player, width, font="Archivo-Bold", size=8, upper=True):
    """Nombre corto del jugador en una sola línea de ``width`` puntos.

    Si no cabe entero se abrevia el nombre de pila («F. J. Fernández») y, como
    último recurso, se recorta con «…»: así cada jugador ocupa una fila y la
    tabla no crece con los nombres largos. ``upper`` lo pone en mayúsculas.
    """
    full = player.short_name.upper() if upper else player.short_name
    if pdfmetrics.stringWidth(full, font, size) <= width:
        return full
    initials = " ".join(f"{part[0]}." for part in player.name.split() if part)
    label = f"{initials} {player.get_first_last_name()}".strip()
    return _fit(label.upper() if upper else label, width, font, size)


def _pair_label(pair, width, font="Archivo-Bold", size=8, upper=True):
    """'Jugador A / Jugador B' en una línea de ``width`` puntos (cada nombre en su mitad si no cabe)."""
    name = pair.name.upper() if upper else pair.name
    if pdfmetrics.stringWidth(name, font, size) <= width:
        return name
    half = (width - pdfmetrics.stringWidth(" / ", font, size)) / 2
    return (f"{_player_label(pair.a.player, half, font, size, upper)} / "
            f"{_player_label(pair.b.player, half, font, size, upper)}")


def _pair_label_text(row, width, font="Archivo-Bold", size=8, upper=True):
    """Como ``_pair_label`` para una fila del análisis (``label`` y los dos ``Player`` en ``players``)."""
    name = row["label"].upper() if upper else row["label"]
    if pdfmetrics.stringWidth(name, font, size) <= width:
        return name
    half = (width - pdfmetrics.stringWidth(" / ", font, size)) / 2
    return (f"{_player_label(row['players'][0], half, font, size, upper)} / "
            f"{_player_label(row['players'][1], half, font, size, upper)}")


def _fmt_points(value):
    """Puntos esperados con un decimal ('5,2'); sin decimal si es entero."""
    return f"{value:.1f}".replace(".", ",") if value % 1 else str(int(value))


def _pct(wins, played):
    """Porcentaje de victorias redondeado, o ``None`` si no hay partidos."""
    return round(wins / played * 100) if played else None


def _together(games):
    """'3 partidos juntos' o 'primera vez juntos'."""
    return (ngettext("%(n)s partido juntos", "%(n)s partidos juntos", games) % {"n": games}) if games \
        else _("primera vez juntos")


def _hairline(color=LINE, thickness=0.5):
    """Separador fino a todo el ancho."""
    return HRFlowable(width="100%", thickness=thickness, color=color, spaceBefore=0, spaceAfter=0)


def _plain_table(data, widths, extra=(), repeat=0):
    """Tabla sin fondo ni caja: relleno lateral nulo y alineación vertical centrada; ``extra`` añade estilos."""
    t = Table(data, colWidths=widths, repeatRows=repeat)
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), CELL_X),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0), *extra]))
    return t


def _columns(left, right):
    """Dos columnas iguales alineadas arriba, separadas por GUTTER."""
    w = (CONTENT_W - ED_GUTTER) / 2
    t = Table([[left, "", right]], colWidths=[w, ED_GUTTER, w])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _flat_table(header, rows, widths, pad, extra=()):
    """Tabla editorial: cabecera en versalitas, un filete bajo ella y otro, más tenue, bajo cada fila."""
    head = [Kicker(h, size=6, space=0.7) for h in header]
    t = _plain_table([head, *rows], widths, repeat=1, extra=[
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, LINE_2), ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 4), ("TOPPADDING", (0, 1), (-1, -1), pad),
        ("BOTTOMPADDING", (0, 1), (-1, -1), pad), *extra])
    return t


def _bar(pct, width=52):
    """Porcentaje de victorias como una línea fina con la marca del 50 %."""
    d = Drawing(width, 4)
    d.hAlign = "LEFT"
    d.add(Rect(0, 1.5, width, 1, fillColor=LINE_2, strokeColor=None))
    if pct:
        d.add(Rect(0, 1.5, max(1.5, width * pct / 100), 1, fillColor=colors.HexColor(HEX_SOFT), strokeColor=None))
    d.add(Line(width / 2, 0, width / 2, 4, strokeColor=MUTED_2, strokeWidth=0.5))
    return d


def _record_cell(wins, played, st, bars=True):
    """Registro 'V-D · %' con su línea de porcentaje debajo; vacío si no hay partidos."""
    if not played:
        return Paragraph("", st["cell"])
    text = Paragraph(_record(wins, played), st["cell"])
    return [text, _bar(_pct(wins, played))] if bars else text


def _form(results):
    """Últimos resultados como puntos: lleno = victoria, hueco = derrota."""
    size, gap = 2.6, 2.6
    d = Drawing(max(1, len(results)) * (2 * size + gap), 2 * size + 2)
    d.hAlign = "LEFT"
    for i, won in enumerate(results):
        d.add(Circle(size + i * (2 * size + gap), size + 1, size - (0 if won else 0.4),
                     fillColor=TEXT if won else None, strokeColor=TEXT if won else MUTED_2, strokeWidth=0.8))
    return d


def _reliability(dots):
    """Fiabilidad como cuatro rayas, tantas llenas como ``dots``."""
    d = Drawing(4 * 9, 4)
    d.hAlign = "LEFT"
    for i in range(4):
        d.add(Rect(i * 9, 1.5, 7, 1.2, fillColor=TEXT if i < dots else LINE_2, strokeColor=None))
    return d


def _scale(lineups, summary, width):
    """Escala de 0 al total de puntos con la marca de los necesarios para ganar y las alineaciones A y B encima."""
    total = summary["total"]
    need = total // 2 + 1
    d = Drawing(width, 34)
    d.hAlign = "LEFT"
    y = 14

    def x(v):
        """Posición horizontal de ``v`` puntos."""
        return width * v / total

    d.add(Line(0, y, width, y, strokeColor=LINE_2, strokeWidth=0.6))
    for value, label, anchor in ((0, "0", "start"), (need, _("%(n)s para ganar") % {"n": need}, "middle"),
                                 (total, str(total), "end")):
        d.add(Line(x(value), y - 3.5, x(value), y + 3.5, strokeColor=MUTED_2, strokeWidth=0.6))
        d.add(String(x(value), y - 14, label, fontName="Archivo", fontSize=7, fillColor=MUTED, textAnchor=anchor))
    a = lineups[0]
    if len(lineups) > 1:
        b = lineups[1]
        d.add(Circle(x(b["expected"]), y, 4, fillColor=BG, strokeColor=TEXT, strokeWidth=1))
        d.add(String(x(b["expected"]) - 8, y + 9, f"B · {_fmt_points(b['expected'])}", fontName="Archivo-Bold",
                     fontSize=7.5, fillColor=TEXT, textAnchor="end"))
    d.add(Circle(x(a["expected"]), y, 3.6, fillColor=LIME, strokeColor=None))
    d.add(String(x(a["expected"]) + 8, y + 9, f"A · {_fmt_points(a['expected'])}", fontName="Archivo-Bold",
                 fontSize=7.5, fillColor=LIME, textAnchor="start"))
    return d


def _pair_key(row):
    """Identificador de una pareja de una alineación: sus dos ids de jugador (sin orden)."""
    return frozenset(p.id for p in row["players"])


def _lineup_table(item, summary, snp, st, layout, first=None, compact=False):
    """Tabla de una alineación: partido, pareja, suma SNP, nivel y fiabilidad.

    ``first`` es la alineación A: si una pareja se repite en ella se atenúa y se avisa.
    ``compact`` pone cada pareja en una línea.
    """
    size = layout.cell_size
    same = {_pair_key(r) for r in first["rows"]} if first else set()
    name_w = CONTENT_W - NUM_COL - LEVEL_COL - REL_COL - (SUM_COL if snp else 0) - CELL_X
    rows, extra = [], []
    for i, row in enumerate(item["rows"], 1):
        top = snp and row["value"] == 3
        pts = ngettext("%(n)s punto", "%(n)s puntos", row["value"]) % {"n": row["value"]} if snp else ""
        pts_color = HEX_TEXT if top else HEX_MUTED
        if compact:
            num = Paragraph(f"{row['n']}  <font size='7' color='{pts_color}'>{pts}</font>", st["num_inline"])
        else:
            num = [Paragraph(str(row["n"]), st["num"]), Paragraph(f"<font size='7' color='{pts_color}'>{pts}</font>", st["small"])]
        repeated = _pair_key(row) in same
        color = HEX_SOFT if not repeated else "#5C5C5C"
        if compact or repeated:
            label = esc(_pair_label_text(row, name_w - (100 if repeated else 0), "Archivo-Bold", size + 0.5, upper=False))
            label = label.replace(" / ", f" <font color='{HEX_MUTED}'>/</font> ")
            text = f"<font color='{color}'>{label}</font>"
            if repeated:
                text += f"  <font size='7' color='{HEX_MUTED}'>{esc(_('= misma pareja que en la A'))}</font>"
        else:
            a, b = (esc(p.short_name) for p in row["players"])
            text = f"{a}<br/>{b}"
        cells = [num, Paragraph(text, st["name"])]
        if snp:
            cells.append(Paragraph(f"{row['snp_sum']:g}", st["cell_muted"]))
        cells += [Paragraph(str(row["level"]), st["cell_muted"]), _reliability(row["dots"])]
        rows.append(cells)
    header = [_("Partido"), _("Pareja"), *([_("Suma SNP")] if snp else []), _("Nivel"), _("Fiabilidad")]
    widths = [NUM_COL, name_w + CELL_X, *([SUM_COL] if snp else []), LEVEL_COL, REL_COL]
    pad = layout.cell_pad + (0 if compact else 1)
    return _flat_table(header, rows, widths, pad, extra)


def _bench_line(item, st):
    """Línea «Descansan: …» con los jugadores que no juegan en esa alineación."""
    if not item["bench"]:
        return None
    names = ", ".join(f.short_name for f in item["bench"][:MAX_BENCH_NAMES])
    if len(item["bench"]) > MAX_BENCH_NAMES:
        names = _("%(names)s y %(n)s más") % {"names": names, "n": len(item["bench"]) - MAX_BENCH_NAMES}
    return Paragraph(f"<font color='{HEX_MUTED}' size='6.5'><b>{esc(_('Descansan').upper())}</b></font>&nbsp;&nbsp;{esc(names)}",
                     st["muted"])


def _numbered(title, texts, st):
    """Columna con título en versalitas y una lista numerada separada por filetes."""
    rows = [[Paragraph(f"<font color='#5C5C5C' size='7'>{i}</font>", st["small"]), Paragraph(esc(text), st["list"])]
            for i, text in enumerate(texts, 1)]
    w = (CONTENT_W - ED_GUTTER) / 2
    t = _plain_table(rows, [5 * mm, w - 5 * mm], extra=[
        ("LINEABOVE", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 0)])
    return [Kicker(title, after=4), t]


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
    neutral = match.neutral_venue  # sin local ni visitante no hay columna «Como …»
    story = []

    def section(kicker, heading=None, first=False):
        """Filete, etiqueta y título de una sección; sin saltos forzados no se queda solo al pie de una página."""
        story.append(CondPageBreak(MIN_ROWS_AFTER_HEADING))
        if not first:
            story.extend([Spacer(1, layout.section_gap), _hairline(), Spacer(1, 2 * mm)])
        story.append(Kicker(kicker, after=1.5))
        if heading:
            story.append(Paragraph(esc(heading), st["heading"]))
        else:
            story.append(Spacer(1, layout.heading_gap))

    # ---------------- Página 1 ----------------
    if neutral:
        top = _("Temporada %(season)s · %(date)s · %(venue)s")
    else:
        top = _("Temporada %(season)s · %(date)s · jugáis como %(venue)s")
    story.append(Kicker(top % {"season": match.season, "date": f"{match.start_date:%d/%m/%Y}", "venue": venue}, after=4))
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(esc(str(own)), st["headline"]))
    story.append(Paragraph(esc(_("contra")), st["versus"]))
    story.append(Paragraph(esc(str(report["rival"])), st["headline_light"]))
    story.append(Spacer(1, 4 * mm))

    s = report["season"]
    prec = report["precedents"]
    prec_w = sum(p["outcome"] == "V" for p in prec)

    def fact_record(won, played):
        """'1V 6D' con las derrotas en pequeño y gris."""
        return (f"{_streak_label('V', won)}<font size='10' color='{HEX_MUTED}'>&nbsp;{_streak_label('D', played - won)}</font>"
                if played else "–")

    def fact_caption(won, played):
        """'14 % de victorias' (vacío sin partidos)."""
        return _("%(pct)s %% de victorias") % {"pct": _pct(won, played)} if played else ""

    with_history = sum(1 for f in report["players"] if f.played)
    facts = [
        (_("Temporada"), fact_record(s["won"], s["played"]), "fact", fact_caption(s["won"], s["played"])),
        (_("Como %(venue)s") % {"venue": venue}, fact_record(s["venue_won"], s["venue_played"]), "fact",
         fact_caption(s["venue_won"], s["venue_played"])),
        (_("Contra %(rival)s") % {"rival": report["rival"]},
         fact_record(prec_w, len(prec)) if prec else _("Primer<br/>enfrentamiento"), "fact" if prec else "fact_text",
         fact_caption(prec_w, len(prec)) if prec else _("Sin precedentes")),
        (_("Convocados"), str(len(report["called"])), "fact",
         _("%(n)s con partidos esta temporada") % {"n": with_history}),
    ]
    cols = [[Kicker(label, after=3), Paragraph(value if style == "fact_text" else value, st[style]),
             Paragraph(esc(caption), st["small"])] for label, value, style, caption in facts]
    w = CONTENT_W / 4
    t = Table([cols], colWidths=[w] * 4)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEABOVE", (0, 0), (-1, 0), 0.5, LINE),
                           ("LINEBEFORE", (1, 0), (-1, -1), 0.5, LINE), ("LEFTPADDING", (0, 0), (0, -1), 0),
                           ("LEFTPADDING", (1, 0), (-1, -1), 11), ("TOPPADDING", (0, 0), (-1, -1), 9),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
    story.append(t)

    # Alineación recomendada (la A) con su porqué; las alternativas van en la página 2
    summary = report["analysis"]
    lineups = report["lineups"]
    alternatives = lineups[1:2]  # la A y una alternativa: con más no cabe en dos páginas
    section(_("La decisión"), _("Alineación recomendada"))
    if not report["enough_players"]:
        story.append(Paragraph(_("Hacen falta al menos %(n)s convocados para proponer una alineación.")
                               % {"n": comp.players_per_lineup}, st["body"]))
    elif lineups and summary:
        a = lineups[0]
        gain = summary["gain"]
        a_caption = (_("Puntos esperados · %(gain)s más que un reparto medio") % {"gain": _fmt_points(gain)}
                     if gain and gain > 0 else _("Puntos esperados"))
        total = summary["total"]

        def hero(item, style, caption):
            """Etiqueta, puntos esperados en grande y su pie."""
            return [Kicker(item["title"], after=3),
                    Paragraph(f"{_fmt_points(item['expected'])}<font size='10' color='{HEX_MUTED}'>&nbsp;&nbsp;"
                              f"{esc(_('de %(total)s') % {'total': total})}</font>", st[style]),
                    Spacer(1, 1.5), Paragraph(esc(caption), st["small"])]

        left = hero(a, "hero_a", a_caption)
        if alternatives:
            b = alternatives[0]
            b_caption = (_("Puntos esperados · cambia %(n)s de %(total)s parejas")
                         % {"n": b["changed_pairs"], "total": len(b["rows"])})
            right = hero(b, "hero", b_caption)
            story.append(_columns(left, right))
        else:
            story.append(_columns(left, ""))
        story += [Spacer(1, 2 * mm), _scale(lineups, summary, CONTENT_W)]
        notes = " ".join(n for n in (summary["equivalent_text"], summary["robust"]) if n)
        if notes:
            story += [Spacer(1, 1 * mm), Paragraph(esc(notes), st["muted"])]
        story += [Spacer(1, 2.5 * mm), _lineup_table(a, summary, snp, st, layout, compact=layout.compact_hero)]
        bench = _bench_line(a, st)
        if bench:
            story += [Spacer(1, 2 * mm), bench]
        story.append(Spacer(1, layout.section_gap * 0.8))
        why = _numbered(_("Por qué la A"), a["reasons"], st)
        what = _numbered(_("Qué cambia en la B"), alternatives[0]["reasons"], st) if alternatives else ""
        story.append(_columns(why, what))

    # ---------------- Página 2 ----------------
    story.append(Spacer(1, layout.section_gap) if layout.flow else PageBreak())
    at_top = not layout.flow
    if alternatives and summary:
        for i, item in enumerate(alternatives):
            mark = len(story)
            section(item["title"], None, first=at_top and i == 0)
            story.append(_lineup_table(item, summary, snp, st, layout, first=lineups[0], compact=layout.compact_alts))
            bench = _bench_line(item, st)
            if bench:
                story += [Spacer(1, 2 * mm), bench]
            if not layout.flow:  # con el contenido fluido sí puede partirse
                story[mark:] = [KeepTogether(story[mark:])]  # una alternativa no se parte entre páginas
        at_top = False

    # Precedentes contra el rival
    if prec:
        section(_("Precedentes"), None, first=at_top)
        at_top = False
        rows = [[Paragraph(f"{p['date']:%d/%m/%Y}", st["cell"]), Paragraph(esc(p["venue"]), st["cell_muted"]),
                 Paragraph(f"<b>{esc(p['score'])}</b>", st["cell"]),
                 Paragraph(f"<font color='{HEX_LIME if p['outcome'] == 'V' else HEX_CORAL if p['outcome'] == 'D' else HEX_MUTED}'>"
                           f"{esc(_('Victoria') if p['outcome'] == 'V' else _('Derrota') if p['outcome'] == 'D' else _('Empate'))}</font>",
                           st["cell"])] for p in prec]
        story.append(_flat_table([_("Fecha"), _("Sede"), _("Puntos"), _("Resultado")], rows,
                                 [28 * mm, 40 * mm, 28 * mm, CONTENT_W - 96 * mm], pad))

    # Convocados
    players = sorted(report["players"], key=lambda f: -(_pct(f.wins, f.played) if f.played else -1))
    shown = players[:layout.max_players] if layout.max_players else players
    section(_("Convocados"), _("Cómo llegan los convocados"), first=at_top)
    widths = list(PLAYER_COLS if snp else PLAYER_COLS_NO_SNP)
    venue_at = 3 if snp else 2
    if neutral:
        widths[0] += widths.pop(venue_at)
    usage = report["usage"]
    in_a = {p.id: row["n"] for row in (lineups[0]["rows"] if lineups else []) for p in row["players"]}
    in_b = {p.id: row["n"] for row in (alternatives[0]["rows"] if alternatives else []) for p in row["players"]}

    def tags(player):
        """'A3 B1': partido que juega en cada alineación (vacío si no juega)."""
        return [(f"A{in_a[player.id]}", HEX_LIME) if player.id in in_a else None,
                (f"B{in_b[player.id]}", HEX_MUTED) if player.id in in_b else None]

    def last_played(f):
        """Fecha del último partido disputado por el convocado; vacía si aún no ha jugado."""
        last = usage[f.player.id]["last"]
        return f"{last:%d/%m/%y}" if last else ""

    player_rows, spans = [], []
    for i, f in enumerate(shown, 1):
        mine = [x for x in tags(f.player) if x]
        tag_w = sum(pdfmetrics.stringWidth(x[0], "Archivo-Bold", 6.5) + 5 for x in mine)
        name = _fit(f.player.short_name, widths[0] - CELL_X - tag_w, "Archivo-Bold", cell_size + 0.5)
        label = esc(name) + "".join(f"&nbsp;<font size='6.5' color='{c}'><b>{t}</b></font>" for t, c in mine)
        row = [Paragraph(label, st["name"])]
        if snp:
            row.append(Paragraph(f"{f.snp:g}" if f.snp else "–", st["cell_muted"]))
        if f.played:
            row.append(_record_cell(f.wins, f.played, st, layout.bars))
            if not neutral:
                row.append(_record_cell(f.venue_wins, f.venue_played, st, layout.bars))
            row += [_form(f.form),
                    Paragraph(f"<font color='{HEX_LIME if f.streak[0] == 'V' else HEX_CORAL}'>{_streak(f.streak)}</font>",
                              st["streak"])]
        else:
            first_col = 2 if snp else 1
            last_col = first_col + (3 if neutral else 4) - 1
            row += [Paragraph(esc(_("Sin partidos esta temporada")), st["cell_muted"])] \
                + [""] * (last_col - first_col)
            spans.append(("SPAN", (first_col, i), (last_col, i)))
        row += [Paragraph(f"<b>{usage[f.player.id]['games']}</b>/{usage[f.player.id]['calls']}", st["cell_muted"]),
                Paragraph(last_played(f), st["cell_muted"])]
        player_rows.append(row)
    head = [_("Jugador"), *(["SNP"] if snp else []), _("Global"),
            *([] if neutral else [_("Como %(venue)s") % {"venue": venue}]), _("Forma"), _("Racha"), _("Jug./Conv."), _("Último")]
    story.append(_flat_table(head, player_rows, widths, pad, spans))
    note = _("Jug./Conv.: partidos jugados / convocatorias en las que se apuntó esta temporada, sin contar "
             "esta convocatoria ni este partido. Último: fecha del último partido disputado.")
    if lineups:
        note += " " + _("A·n y B·n: partido que juega en cada alineación.")
    if report["competitive_only"]:
        note += " " + _("Estadísticas calculadas solo con enfrentamientos competitivos.")
    if len(players) > len(shown):
        note += " " + _("%(n)s convocados más no caben en la tabla.") % {"n": len(players) - len(shown)}
    story += [Spacer(1, layout.note_gap), Paragraph(esc(note), st["small"])]

    if report.get("other_competitions"):
        section(_("Otras competiciones"), _("Temporada %(season)s") % {"season": match.season})
        other_rows = [[
            Paragraph(esc(_player_label(r["player"], 70 * mm - CELL_X, "Archivo-Bold", cell_size, upper=False)), st["name"]),
            Paragraph(esc(f"{r['club'].rules.name} · {r['club'].name}"), st["cell_muted"]),
            Paragraph(_record(r["wins"], r["played"]) or "0", st["cell"]),
        ] for r in report["other_competitions"]]
        story.append(_flat_table([_("Jugador"), _("Competición"), _("Partidos")], other_rows,
                                 [70 * mm, CONTENT_W - 110 * mm, 40 * mm], pad))
        story += [Spacer(1, layout.note_gap),
                  Paragraph(esc(_("Solo convocados con cuenta enlazada. Es informativo: no cuenta en las "
                                  "alineaciones recomendadas.")), st["small"])]

    section(_("Parejas"), _("Parejas con historial"))
    if report["pairs"]:
        a_pairs = {_pair_key(r): r["n"] for r in (lineups[0]["rows"] if lineups else [])}
        pair_w = CONTENT_W - (24 + 30 + 20) * mm - (0 if snp else -24 * mm) - (0 if neutral else 28 * mm)
        pair_rows = []
        for p in report["pairs"]:
            n = a_pairs.get(frozenset((p.a.player.id, p.b.player.id)))
            tag = f"&nbsp;<font size='6.5' color='{HEX_LIME}'><b>A{n}</b></font>" if n else ""
            name = _fit(_pair_label(p, pair_w - CELL_X - (14 if n else 0), "Archivo-Bold", cell_size + 0.5, upper=False),
                        pair_w - CELL_X - (14 if n else 0), "Archivo-Bold", cell_size + 0.5)
            pair_rows.append([
                Paragraph(esc(name) + tag, st["name"]),
                *([Paragraph(f"{p.snp_sum:g}", st["cell_muted"])] if snp else []),
                _record_cell(p.wins, p.played, st, layout.bars),
                *([] if neutral else [Paragraph(_wl(p.venue_wins, p.venue_played - p.venue_wins) if p.venue_played else "–",
                                                st["cell"])]),
                Paragraph(f"<font color='{HEX_LIME if p.streak[0] == 'V' else HEX_CORAL}'>{_streak(p.streak)}</font>",
                          st["streak"])])
        head = [_("Pareja"), *([_("Suma SNP")] if snp else []), _("Juntos"),
                *([] if neutral else [_("Como %(venue)s") % {"venue": venue}]), _("Racha")]
        widths = [pair_w, *([24 * mm] if snp else []), 30 * mm, *([] if neutral else [28 * mm]), 20 * mm]
        story.append(_flat_table(head, pair_rows, widths, pad))
    else:
        story.append(Paragraph(esc(_("Ninguna pareja de convocados ha jugado junta todavía.")), st["muted"]))

    # Notas: fiabilidad y formato de la competición
    if snp:
        format_note = _("Formato SNP: 5 partidos; los partidos 1 y 2 valen 3 puntos y los 3, 4 y 5 valen 2. Las parejas se "
                        "ordenan por la suma de puntos SNP de sus jugadores y se necesitan 7 de 12 puntos para ganar la "
                        "eliminatoria. Las estimaciones se basan en el historial del club y son orientativas.")
    else:
        format_note = _("Formato %(competition)s: %(games)s partidos de 1 punto y gana la eliminatoria quien gana "
                        "%(needed)s. Las parejas se cruzan por sorteo, así que no hay orden de juego. Las alineaciones "
                        "se basan en el historial y la afinidad de los convocados y son orientativas.") % {
            "competition": comp.name, "games": comp.games, "needed": comp.total_points // 2 + 1}
    reliability = [x for x in ((summary or {}).get("quality"),
                               (summary or {}).get("mode_text") if (summary or {}).get("mode") != "complete" else "",
                               *((summary or {}).get("warnings") or ())) if x]
    story.append(Spacer(1, layout.section_gap))
    if reliability:
        story.append(_columns([Kicker(_("Fiabilidad de la recomendación"), after=4), Paragraph(esc(" ".join(reliability)), st["small"])],
                              [Kicker(_("Formato"), after=4), Paragraph(esc(format_note), st["small"])]))
    else:
        story += [Kicker(_("Formato"), after=4), Paragraph(esc(format_note), st["small"])]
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
