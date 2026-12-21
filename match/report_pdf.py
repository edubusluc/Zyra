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
import unicodedata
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
    BaseDocTemplate, CondPageBreak, Flowable, Frame, KeepTogether, PageBreak, PageTemplate, Paragraph, Spacer, Table,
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

# Anchos de la tabla de convocados (Jugador, SNP, Global, Como sede, Forma, Racha, Jug./Conv., Último):
# el SNP (hasta «14062.5») y los registros caben en una sola línea; el nombre se abrevia solo
PLAYER_COLS = [32 * mm, 17 * mm, 29 * mm, 29 * mm, 18 * mm, 15 * mm, 24 * mm, 18 * mm]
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
    section_gap: float = 5 * mm
    heading_gap: float = HEADING_GAP
    note_gap: float = 1.5 * mm
    panel_pad: float = 12
    cell_pad: float = 3
    cell_size: float = 8          # cuerpo de letra de las celdas
    body_size: float = 8          # cuerpo de letra del texto corrido
    max_players: int = None       # filas de convocados (None = todos)
    flow: bool = False            # sin salto de página forzado ni bloques indivisibles
    table_pad: float = 2.2        # relleno vertical de las filas de tablas
    bars: bool = True             # barra de porcentaje de victorias bajo cada registro


# Los tamaños de letra siguen el mockup (794 px de ancho de página = 595 pt, o sea 1 px = 0,75 pt):
# celdas de 9,5 px = 7,2 pt (Edu las quiere en 8 pt) y relleno de fila de 2,2 px = 1,7 pt sobre una línea de 1,25.
_BASE = Layout()
_COMPACT = replace(_BASE, section_gap=3.5 * mm, heading_gap=1.5 * mm, note_gap=1.2 * mm, panel_pad=8, cell_pad=2,
                   cell_size=7.4, body_size=7.8, table_pad=1.5, bars=False)
_TIGHT = replace(_COMPACT, section_gap=2.5 * mm, heading_gap=1 * mm, note_gap=1 * mm, panel_pad=5, cell_pad=1,
                 cell_size=7, body_size=7.4, table_pad=1.0, flow=True)
LAYOUTS = (
    _BASE,
    replace(_BASE, bars=False),
    replace(_BASE, bars=False, panel_pad=10, table_pad=1.8, section_gap=4 * mm),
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
    pdfmetrics.registerFontFamily("Archivo", normal="Archivo", bold="Archivo-Bold")  # para que <b> sea negrita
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
        "small_body": ParagraphStyle("small_body", **{**base, "fontSize": 8.5, "leading": 12, "spaceAfter": 3.5}),
        "num": ParagraphStyle("num", fontName="Archivo-Black", fontSize=11, leading=13, textColor=MUTED),
        "hero_title": ParagraphStyle("hero_title", fontName="Archivo-Black", fontSize=10, leading=12, textColor=TEXT),
        "big": ParagraphStyle("big", fontName="Archivo-Black", fontSize=19, leading=21, textColor=LIME, spaceAfter=2),
        "big_label": ParagraphStyle("big_label", fontName="Archivo-Bold", fontSize=5.8, leading=7, textColor=MUTED),
        "card_title": ParagraphStyle("card_title", fontName="Archivo-Bold", fontSize=7, leading=9, textColor=MUTED,
                                     spaceAfter=2 * mm),
        "alt_title": ParagraphStyle("alt_title", fontName="Archivo-Black", fontSize=8.5, leading=10, textColor=TEXT),
        "doc_title": ParagraphStyle("doc_title", fontName="Anton", fontSize=30, leading=33, textColor=TEXT),
        "lineup_title": ParagraphStyle("lineup_title", fontName="Anton", fontSize=11, leading=14,
                                       textColor=LIME, spaceAfter=layout.heading_gap),
    }


class Kicker(Flowable):
    """Etiqueta en mayúsculas pequeñas con espaciado entre letras (cabeceras de las tablas planas)."""

    def __init__(self, text, color=MUTED, size=5.8, space=0.5):
        """Guarda el texto (en mayúsculas), el color, el cuerpo y el espaciado entre letras."""
        super().__init__()
        self.text, self.color, self.size, self.space = str(text).upper(), color, size, space
        self.hAlign = "LEFT"

    def wrap(self, avail_w, avail_h):
        """Ocupa el ancho disponible y la altura de una línea."""
        return avail_w, self.size + 2

    def draw(self):
        """Dibuja el texto con el espaciado entre letras."""
        t = self.canv.beginText(0, 0)
        t.setFont("Archivo-Bold", self.size)
        t.setCharSpace(self.space)
        t.setFillColor(self.color)
        t.textOut(self.text)
        self.canv.drawText(t)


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


def _panel(content, padding=PANEL_PAD, width=CONTENT_W, fill=SURFACE, border=BORDER, height=None):
    """Tarjeta oscura con borde fino (como .z-card); ``fill`` y ``border`` cambian el color (p. ej. la alineación destacada)."""
    t = Table([[content]], colWidths=[width], rowHeights=None if height is None else [height], hAlign="LEFT")
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), fill),
        ("BOX", (0, 0), (-1, -1), 0.6, border),
        ("ROUNDEDCORNERS", [8, 8, 8, 8]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), padding),
        ("RIGHTPADDING", (0, 0), (-1, -1), padding),
        ("TOPPADDING", (0, 0), (-1, -1), padding),
        ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
    ]))
    return t


def _data_table(header, rows, col_widths, st, highlight_first=False, pad=CELL_PAD, plain=False):
    """Tabla con cabecera y filas al estilo de la web.

    ``highlight_first`` marca con una línea lima las dos primeras filas de datos y
    ``pad`` es el relleno vertical de cada fila.
    """
    data = [[Kicker(h, size=5.8, space=0.5) if plain else Paragraph(h.upper(), st["kpi_label"]) for h in header]] + rows
    t = Table(data, colWidths=col_widths, repeatRows=1, hAlign="LEFT")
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
    if plain:  # como en el mockup: sin tarjeta, solo filetes bajo la cabecera y cada fila
        style = [
            ("LINEBELOW", (0, 0), (-1, 0), 0.6, BORDER), ("LINEBELOW", (0, 1), (-1, -1), 0.4, colors.HexColor("#1C1C1C")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), pad),
            ("BOTTOMPADDING", (0, 0), (-1, -1), pad), ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6), ("LEFTPADDING", (0, 0), (0, -1), 0)]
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


def _player_label(player, width, font="Archivo-Bold", size=8, upper=True):
    """Nombre corto del jugador en una sola línea de ``width`` puntos.

    Si no cabe entero se abrevia el nombre de pila («F. J. FERNÁNDEZ») y, como
    último recurso, se recorta con «…»: así cada jugador ocupa una fila y la
    tabla no crece con los nombres largos.
    """
    full = player.short_name.upper() if upper else player.short_name
    if pdfmetrics.stringWidth(full, font, size) <= width:
        return full
    initials = " ".join(f"{part[0]}." for part in player.name.split() if part)
    label = f"{initials} {player.get_first_last_name()}".strip()
    return _fit(label.upper() if upper else label, width, font, size)


def _pair_label(pair, width, font="Archivo-Bold", size=8, upper=True):
    """'JUGADOR A / JUGADOR B' en una línea de ``width`` puntos (cada nombre en su mitad si no cabe)."""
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


def _hero_rows(item, summary, snp, width, st, size, same=frozenset(), pad=4):
    """Filas de la alineación destacada: una tarjeta por pareja (partido, valor, nombres, nivel, fiabilidad)."""
    out = []
    level_w, rel_w, num_w, badge_w = 34 * mm, 20 * mm, 9 * mm, 15 * mm
    for row in item["rows"]:
        top = snp and row["value"] == 3
        repeated = frozenset(p.id for p in row["players"]) in same
        name_w = width - 2 * 8 - num_w - level_w - rel_w - (badge_w if snp else 0) - 4 * 6
        sub = [_("Suma SNP") + f" <font color='#B4F100'>{row['snp_sum']:g}</font>"] if snp else []
        sub.append(_together(row["games_together"]))
        if repeated:
            sub.append(f"<font color='#F4F4F4'><b>{_('= MISMA QUE A')}</b></font>")
        if row["dots"] <= 1:
            sub.append(f"<font color='#FFB020'><b>{_('POCOS DATOS')}</b></font>")
        pair = [Paragraph(esc(_pair_label_text(row, name_w, "Archivo-Black", size + 1, upper=False)),
                          ParagraphStyle("hp", parent=st["cell"], fontName="Archivo-Black", fontSize=size + 1, leading=(size + 1) * 1.3)),
                Spacer(1, 1), Paragraph(" · ".join(sub), st["small"])]
        number = Drawing(num_w, 12)  # el número se centra en vertical dentro de su tarjeta
        number.add(String(num_w / 2 - 2, 3, str(row["n"]), fontName="Archivo-Black", fontSize=11, fillColor=MUTED, textAnchor="middle"))
        cells = [number]
        widths = [num_w]
        if snp:
            cells.append(_badge(_("%(n)s PTS") % {"n": row["value"]}, fill=LIME if top else SURFACE_2,
                                fg=INK if top else TEXT, width=badge_w))
            widths.append(badge_w)
        cells += [pair, _level_bar(row["level"], summary["level_range"], level_w), _reliability(row["dots"], rel_w)]
        widths += [width - sum(widths) - level_w - rel_w, level_w, rel_w]  # la fila ocupa justo el ancho interior
        t = Table([cells], colWidths=widths, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), ROW_FILL), ("BOX", (0, 0), (-1, -1), 0.6, HERO_BORDER if top else BORDER),
            ("ROUNDEDCORNERS", [6, 6, 6, 6]), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (0, 0), 10), ("RIGHTPADDING", (-1, 0), (-1, 0), 10),
            ("LEFTPADDING", (-3, 0), (-3, 0), 10), ("TOPPADDING", (0, 0), (-1, -1), pad), ("BOTTOMPADDING", (0, 0), (-1, -1), pad)]))
        out += [t, Spacer(1, 1.6 * mm)]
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
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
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
    block = [head, Spacer(1, 3 * mm), _ladder(item['expected'], summary['total'], inner_w), Spacer(1, 2 * mm),
             *_hero_rows(item, summary, snp, inner_w, st, layout.cell_size, pad=layout.cell_pad + 0.5)]
    if chips:
        block.append(Spacer(1, 1 * mm))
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
    bullet = ParagraphStyle("why_bullet", parent=st["small_body"], leftIndent=10, bulletIndent=0, bulletFontName="Archivo-Black",
                            bulletFontSize=9, bulletColor=LIME)
    left = [Paragraph(_("POR QUÉ ESTA ALINEACIÓN"), st["card_title"])] + [
        Paragraph(esc(reason), bullet, bulletText="•") for reason in item["reasons"]]
    title = _("EQUILIBRIO DEL EQUIPO · SUMA SNP") if snp else _("EQUILIBRIO DEL EQUIPO · NIVEL")
    legend = _("Pareja 1 a %(n)s") % {"n": len(item["rows"])}
    right = [Paragraph(title, st["card_title"]), _balance_chart(item, summary, snp, w - 2 * pad),
             Spacer(1, 1.5 * mm), Paragraph(legend, st["small"])]
    height = max(_panel(side, pad, width=w).wrap(w, 10000)[1] for side in (left, right))  # las dos tarjetas, igual de altas
    t = Table([[_panel(left, pad, width=w, height=height), "", _panel(right, pad, width=w, height=height)]],
              colWidths=[w, gap, w])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _alternative_card(item, first, summary, snp, st, layout):
    """Tarjeta de una alternativa: título, por qué es distinta, puntos esperados, etiqueta de diferencia y parejas."""
    pad = min(layout.panel_pad, 9)  # la página 2 va justa de espacio: la alternativa lleva menos relleno que la A
    inner_w = CONTENT_W - 2 * pad
    if item["equivalent"]:
        tag = _badge("= " + _("IGUAL QUE A"), fill=SURFACE_2, fg=MUTED, width=26 * mm)
    else:
        tag = _badge(f"-{_fmt_points(-item['delta_expected'])} " + _("PTS"), fill=CORAL_DARK, fg=CORAL, width=22 * mm)
    left = [Paragraph(esc(item["title"].upper()), st["hero_title"]), Paragraph(esc(item["explanation"]), st["small"])]
    right = Table([[Paragraph(f"{_fmt_points(item['expected'])}<font size=9 color='#A3A3A3'> / {summary['total']}</font>",
                              ParagraphStyle("alt_big", parent=st["big"], textColor=TEXT)), tag],
                   [Paragraph(_("PUNTOS ESPERADOS"), st["big_label"]), ""]], colWidths=[30 * mm, 28 * mm])
    right.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    head = Table([[left, right]], colWidths=[inner_w - 58 * mm, 58 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    same = frozenset(frozenset(p.id for p in row["players"]) for row in first["rows"])
    block = [head, Spacer(1, 3 * mm), *_hero_rows(item, summary, snp, inner_w, st, layout.cell_size, same, pad=min(layout.table_pad, 2.2))]
    if item["bench"]:
        names = ", ".join(f.short_name for f in item["bench"][:MAX_BENCH_NAMES])
        block.append(Paragraph(esc(_("Descansan: %(names)s") % {"names": names}), st["muted"]))
    return _panel(block, pad)


def _pills(texts, width=CONTENT_W):
    """Etiquetas redondeadas en fila (la primera en lima): informe, temporada y sede."""
    d = Drawing(width, 13)
    x = 0
    for i, text in enumerate(texts):
        w = pdfmetrics.stringWidth(text, "Archivo-Bold", 6.5) + 14
        d.add(Rect(x, 0, w, 12, rx=6, ry=6, fillColor=colors.HexColor("#243300") if i == 0 else SURFACE_2,
                   strokeColor=colors.HexColor("#3B5200") if i == 0 else BORDER, strokeWidth=0.5))
        d.add(String(x + w / 2, 3.6, text, fontName="Archivo-Bold", fontSize=6.5, fillColor=LIME if i == 0 else TEXT,
                     textAnchor="middle"))
        x += w + 4
    return d


def _wl_bar(won, lost, width):
    """Barra fina de victorias (lima) y derrotas (coral)."""
    d = Drawing(width, 4)
    total = won + lost
    d.add(Rect(0, 0, width, 3, rx=1.5, ry=1.5, fillColor=SURFACE_2, strokeColor=None))
    if total:
        w_won = (width - 2) * won / total
        if won:
            d.add(Rect(0, 0, w_won, 3, rx=1.5, ry=1.5, fillColor=LIME, strokeColor=None))
        if lost:
            d.add(Rect(w_won + 2 * bool(won), 0, (width - 2) * lost / total, 3, rx=1.5, ry=1.5, fillColor=CORAL, strokeColor=None))
    return d


def _kpi_row(items, st, pad=10):
    """Fila de indicadores en una tarjeta: etiqueta, valor grande, barra V/D opcional y pie."""
    n = len(items)
    cell_w = CONTENT_W / n
    cells = []
    for label, value, bar, caption in items:
        block = [Paragraph(esc(label.upper()), st["kpi_label"]), Spacer(1, 2 * mm), Paragraph(value, st["kpi_value"]),
                 Spacer(1, 2 * mm)]
        if bar:
            block.append(_wl_bar(bar[0], bar[1], cell_w - 26))
            block.append(Spacer(1, 1.8 * mm))
        block.append(Paragraph(esc(caption), st["small"]))
        cells.append(block)
    t = Table([cells], colWidths=[cell_w] * n)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), SURFACE), ("BOX", (0, 0), (-1, -1), 0.6, BORDER),
        ("LINEAFTER", (0, 0), (-2, -1), 0.6, BORDER), ("ROUNDEDCORNERS", [8, 8, 8, 8]), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), pad), ("BOTTOMPADDING", (0, 0), (-1, -1), pad)]))
    return t


def _ladder(expected, total, width):
    """Escala de 0 al total de puntos con lo esperado en lima y la marca de los necesarios para ganar."""
    need = total // 2 + 1
    d = Drawing(width, 18)
    d.add(Rect(0, 10, width, 5, rx=2.5, ry=2.5, fillColor=SURFACE_2, strokeColor=None))
    d.add(Rect(0, 10, max(3, width * expected / total), 5, rx=2.5, ry=2.5, fillColor=LIME, strokeColor=None))
    x = width * need / total
    d.add(Rect(x - 0.7, 8, 1.4, 9, fillColor=TEXT, strokeColor=None))
    d.add(String(x, 0, _("%(n)s para ganar") % {"n": need}, fontName="Archivo", fontSize=6.5, fillColor=MUTED, textAnchor="middle"))
    return d


def _bar(pct, width=34):
    """Porcentaje de victorias como barra con la marca del 50 % (lima si es al menos la mitad, coral si no)."""
    d = Drawing(width, 4)
    d.add(Rect(0, 0, width, 3.5, rx=1.7, ry=1.7, fillColor=SURFACE_2, strokeColor=None))
    d.add(Rect(0, 0, max(2, width * pct / 100), 3.5, rx=1.7, ry=1.7, fillColor=LIME if pct >= 50 else CORAL, strokeColor=None))
    d.add(Rect(width / 2 - 0.4, -1, 0.8, 5.5, fillColor=MUTED, strokeColor=None))
    return d


def _record_bar(wins, played, st, bars):
    """Registro 'V-D · %' con su barra de porcentaje debajo (sin barra si ``bars`` es falso); vacío sin partidos."""
    if not played:
        return ""
    text = Paragraph(_record(wins, played), st["cell"])
    return [text, _bar(round(wins / played * 100))] if bars else text


def _sort_key(name):
    """Clave para ordenar nombres alfabéticamente sin distinguir mayúsculas ni tildes."""
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().casefold()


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
    cell_size, pad = layout.cell_size, layout.table_pad
    comp = report["competition"]
    snp = comp.has_snp  # sin puntos SNP no hay columnas SNP ni orden de juego
    neutral = match.neutral_venue  # sin local ni visitante no hay columna «Como …»
    story = []

    def section(text):
        """Título de sección; sin saltos forzados no se queda solo al pie de una página."""
        if layout.flow:
            story.append(CondPageBreak(MIN_ROWS_AFTER_HEADING))
        story.append(Paragraph(text, st["section"]))

    # ---------------- Página 1 ----------------
    pills = [_("INFORME DE CONVOCATORIA"), _("TEMPORADA %(season)s") % {"season": match.season}]
    pills.append(venue.upper() if neutral else _("JUGÁIS COMO %(venue)s") % {"venue": venue.upper()})
    story += [_pills(pills), Spacer(1, 3 * mm),
              Paragraph(_("%(own)s VS %(rival)s") % {"own": esc(str(own).upper()), "rival": esc(str(report["rival"]).upper())},
                        st["doc_title"])]
    summary = report["analysis"]
    lineups = report["lineups"]
    meta = _("<b>%(date)s</b> · <b>%(n)s</b> convocados") % {"date": f"{match.start_date:%d/%m/%Y}", "n": len(report["called"])}
    if snp:
        meta += " · " + _("Eliminatoria SNP: %(games)s partidos, %(total)s puntos en juego") % {
            "games": comp.games, "total": comp.total_points}
    story += [Spacer(1, 1.5 * mm), Paragraph(meta, st["subtitle"]), Spacer(1, 4 * mm if layout.section_gap >= SECTION_GAP else 3 * mm)]

    s = report["season"]
    prec = report["precedents"]
    prec_w = sum(p["outcome"] == "V" for p in prec)
    with_history = sum(1 for f in report["players"] if f.played)

    def kpi_value(won, played):
        """'1V / 6D' (en gris la parte de derrotas)."""
        return f"{_streak_label('V', won)}<font size='9' color='#A3A3A3'> / {_streak_label('D', played - won)}</font>"

    def pct_text(won, played):
        """'14 % de victorias' (vacío sin partidos)."""
        return _("%(pct)s %% de victorias") % {"pct": round(won / played * 100)} if played else ""

    story.append(_kpi_row([
        (_("Temporada"), kpi_value(s["won"], s["played"]), (s["won"], s["played"] - s["won"]), pct_text(s["won"], s["played"])),
        (_("Como %(venue)s") % {"venue": venue}, kpi_value(s["venue_won"], s["venue_played"]),
         (s["venue_won"], s["venue_played"] - s["venue_won"]), pct_text(s["venue_won"], s["venue_played"])),
        (_("Contra %(rival)s") % {"rival": report["rival"]},
         kpi_value(prec_w, len(prec)) if prec else _("Primer<br/>enfrentamiento"),
         (prec_w, len(prec) - prec_w) if prec else None, pct_text(prec_w, len(prec)) if prec else _("Sin precedentes")),
        (_("Convocados"), str(len(report["called"])), (with_history, len(report["called"]) - with_history),
         _("%(n)s con partidos esta temporada") % {"n": with_history}),
    ], st, pad=max(5, layout.panel_pad * 0.8)))

    # Alineación recomendada (la A) con su porqué; la alternativa va en la página 2
    alternatives = lineups[1:2]  # la A y una alternativa: con más no cabe en dos páginas
    story.append(Spacer(1, layout.section_gap))
    section(_("ALINEACIÓN RECOMENDADA"))
    if not report["enough_players"]:
        story.append(Paragraph(_("Hacen falta al menos %(n)s convocados para proponer una alineación.")
                               % {"n": comp.players_per_lineup}, st["body"]))
    elif lineups and summary:
        story.append(_hero(lineups[0], summary, report, snp, st, layout))
        story.append(Spacer(1, layout.note_gap + 1 * mm))
        story.append(_why_cards(lineups[0], summary, snp, st, layout))

    # Contexto: precedentes y rachas, en dos columnas
    prec_col_w = CONTENT_W * 0.56 - GUTTER
    prec_title = _("PRECEDENTES CONTRA %(rival)s") % {"rival": esc(str(report['rival']).upper())}
    if prec:
        prec_rows = [[Paragraph(f"{p['date']:%d/%m/%Y}", st["cell"]), Paragraph(p["venue"], st["cell"]),
                      Paragraph(f"<b>{p['score']}</b>", st["cell"]),
                      _badge(_("VICTORIA") if p["outcome"] == "V" else _("DERROTA") if p["outcome"] == "D" else _("EMPATE"),
                             fill=LIME if p["outcome"] == "V" else CORAL if p["outcome"] == "D" else MUTED)]
                     for p in prec]
        prec_block = [Paragraph(prec_title, st["subsection"]),
                      _data_table([_("Fecha"), _("Sede"), _("Puntos"), ""], prec_rows,
                                  [22 * mm, 22 * mm, 18 * mm, prec_col_w - 62 * mm], st, pad=pad, plain=True)]
    else:
        prec_block = [Paragraph(prec_title, st["subsection"]),
                      Paragraph(_("Primer enfrentamiento contra este equipo."), st["muted"])]

    streak_w = CONTENT_W - prec_col_w - GUTTER - 18  # columna derecha menos la etiqueta «3V»

    def streak_lines(items, color):
        """Una línea por jugador en racha, o un aviso si no hay ninguno."""
        if not items:
            return [Paragraph(_("Nadie con 2 o más resultados seguidos."), st["muted"])]
        return [Paragraph(f"<font color='{color}'><b>{_streak_label(f.streak[0], f.streak[1])}</b></font>  "
                          f"{esc(_player_label(f.player, streak_w, 'Archivo', layout.body_size, upper=False))}", st["list"])
                for f in items]

    streak_block = [Paragraph(_("JUGADORES EN RACHA"), st["subsection"]),
                    *streak_lines(report["hot"], "#B4F100"),
                    Spacer(1, 3 * mm if layout.section_gap >= SECTION_GAP else 2 * mm),
                    Paragraph(_("EN MALA RACHA"), st["subsection"]),
                    *streak_lines(report["cold"], "#FF5C63")]
    story.append(Spacer(1, layout.section_gap))
    section(_("CONTEXTO"))
    story.append(_columns(prec_block, streak_block, prec_col_w))

    # ---------------- Página 2 ----------------
    if layout.flow:
        story.append(Spacer(1, layout.section_gap))
    else:
        story.append(PageBreak())
    if alternatives and summary:
        story.append(_alternative_card(alternatives[0], lineups[0], summary, snp, st, layout))
        story.append(Spacer(1, layout.section_gap))

    # Convocados
    players = sorted(report["players"], key=lambda f: _sort_key(f.player.short_name))
    shown = players[:layout.max_players] if layout.max_players else players
    section(_("CONVOCADOS · RENDIMIENTO") if neutral else _("CONVOCADOS · RENDIMIENTO COMO %(venue)s") % {"venue": venue.upper()})
    widths = list(PLAYER_COLS if snp else PLAYER_COLS_NO_SNP)
    venue_at = 3 if snp else 2
    if neutral:
        widths[0] += widths.pop(venue_at)
    name_w = widths[0] - CELL_X_PAD
    usage = report["usage"]
    def last_played(f):
        """Fecha del último partido disputado por el convocado; vacía si aún no ha jugado."""
        last = usage[f.player.id]["last"]
        return f"{last:%d/%m/%y}" if last else ""

    def player_row(f):
        """Fila de un convocado: nombre, SNP, registros con barra, forma, racha, jugados/convocados y último partido."""
        return [
            Paragraph(f"<b>{esc(_player_label(f.player, name_w, size=cell_size, upper=False))}</b>", st["cell"]),
            *([Paragraph(f"{f.snp:g}" if f.snp else "", st["cell"])] if snp else []),
            _record_bar(f.wins, f.played, st, layout.bars),
            *([] if neutral else [_record_bar(f.venue_wins, f.venue_played, st, layout.bars)]),
            _pips(f.form),
            Paragraph(f"<font color='{'#B4F100' if f.streak[0] == 'V' else '#FF5C63'}'><b>{_streak(f.streak)}</b></font>", st["cell"]),
            Paragraph(f"<b>{usage[f.player.id]['games']}</b>/{usage[f.player.id]['calls']}", st["cell"]),
            Paragraph(last_played(f), st["cell"]),
        ]

    story.append(_data_table(
        [_("Jugador"), *(["SNP"] if snp else []), _("Global"),
         *([] if neutral else [_("Como %(venue)s") % {"venue": venue}]), _("Forma"), _("Racha"), _("Jug./Conv."), _("Último")],
        [player_row(f) for f in shown], widths, st, pad=pad, plain=True))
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
            Paragraph(f"<b>{esc(_player_label(r['player'], 70 * mm - CELL_X_PAD, size=cell_size, upper=False))}</b>", st["cell"]),
            Paragraph(esc(f"{r['club'].rules.name} · {r['club'].name}"), st["cell"]),
            Paragraph(_record(r["wins"], r["played"]) or "0", st["cell"]),
        ] for r in report["other_competitions"]]
        story.append(_data_table([_("Jugador"), _("Competición"), _("Partidos")], other_rows,
                                 [70 * mm, CONTENT_W - 110 * mm, 40 * mm], st, pad=pad, plain=True))
        story.append(Spacer(1, layout.note_gap))
        story.append(Paragraph(_("Solo convocados con cuenta enlazada. Es informativo: no cuenta en las "
                                 "alineaciones recomendadas."), st["muted"]))

    story.append(Spacer(1, layout.section_gap))
    section(_("PAREJAS CON HISTORIAL ENTRE LOS CONVOCADOS"))
    if report["pairs"]:
        fixed = [*([22 * mm] if snp else []), 30 * mm, *([] if neutral else [30 * mm]), 15 * mm, 20 * mm]
        pair_widths = [CONTENT_W - sum(fixed), *fixed]  # ocupa todo el ancho, como el resto de tablas
        pair_name_w = pair_widths[0] - CELL_X_PAD
        a_pairs = {frozenset(p.id for p in row["players"]): row["n"] for row in (lineups[0]["rows"] if lineups else [])}
        pair_rows = []
        for p in report["pairs"]:
            n = a_pairs.get(frozenset((p.a.player.id, p.b.player.id)))
            tag = f"&nbsp;<font size='6.5' color='#B4F100'><b>A·{n}</b></font>" if n else ""
            pct = round(p.wins / p.played * 100) if p.played else 0
            verdict = (_("POSITIVO"), "#243300", LIME) if pct >= 60 else (_("NEGATIVO"), "#3A1D1F", CORAL) if pct <= 0 \
                else (_("MIXTO"), "#3A2A08", AMBER)
            pair_rows.append([
                Paragraph(f"<b>{esc(_pair_label(p, pair_name_w - (22 if n else 0), size=cell_size, upper=False))}</b>{tag}", st["cell"]),
                *([Paragraph(f"{p.snp_sum:g}", st["cell"])] if snp else []),
                _record_bar(p.wins, p.played, st, layout.bars),
                *([] if neutral else [_record_bar(p.venue_wins, p.venue_played, st, layout.bars)]),
                Paragraph(_streak(p.streak), st["cell"]),
                _badge(verdict[0], fill=colors.HexColor(verdict[1]), fg=verdict[2], width=17 * mm),
            ])
        story.append(_data_table([_("Pareja"), *([_("Suma SNP")] if snp else []), _("Juntos"),
                                  *([] if neutral else [_("Como %(venue)s") % {"venue": venue}]), _("Racha"), ""],
                                 pair_rows, pair_widths, st, pad=pad, plain=True))
    else:
        story.append(Paragraph(_("Ninguna pareja de convocados ha jugado junta todavía."), st["muted"]))

    # Notas: fiabilidad de la recomendación y formato
    if snp:
        format_note = _("5 partidos: los dos primeros valen 3 puntos y los otros tres, 2. Se necesitan <b>7 de 12</b> para ganar. "
                        "Las parejas se ordenan por la suma de puntos SNP. Nivel: mezcla de SNP y rendimiento real (50 = medio). "
                        "Estimaciones orientativas, basadas en el historial del club.")
        format_title = _("Formato SNP")
    else:
        format_note = _("%(games)s partidos de 1 punto y gana la eliminatoria quien gana <b>%(needed)s</b>. Las parejas se cruzan "
                        "por sorteo, así que no hay orden de juego. Las alineaciones se basan en el historial y la afinidad de los "
                        "convocados y son orientativas.") % {"games": comp.games, "needed": comp.total_points // 2 + 1}
        format_title = _("Formato %(competition)s") % {"competition": comp.name}
    left = [Paragraph(esc(_("FIABILIDAD DE LA RECOMENDACIÓN")), st["subsection"])]
    if summary:
        for text, color in ((summary["robust"], "#B4F100"), (summary["quality"], "#B4F100")):
            if text:
                left.append(Paragraph(f"<font color='{color}'><b>+</b></font> {esc(text)}", st["small"]))
        warnings = [summary["mode_text"] if summary["mode"] != "complete" else "", *summary["warnings"]]
        for text in warnings:
            if text:
                left.append(Paragraph(f"<font color='#FFB020'><b>!</b></font> {esc(text)}", st["small"]))
    right = [Paragraph(esc(format_title.upper()), st["subsection"]), Paragraph(format_note, st["small"])]
    story.append(Spacer(1, layout.section_gap))
    story.append(_columns(left, right, (CONTENT_W - GUTTER) / 2))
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
