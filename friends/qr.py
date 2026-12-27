"""Código QR de un enlace, dibujado en SVG. Se genera en el servidor: el enlace no pasa por ninguna web de terceros."""
from reportlab.graphics.barcode import qrencoder

# Margen blanco que piden los lectores, en módulos.
QUIET = 4


def qr_path(text):
    """``{"size", "path"}`` del QR de ``text``: el lado del lienzo y los módulos negros en un solo trazo."""
    code = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    code.addData(text)
    code.make()
    count = code.getModuleCount()
    cells = [f"M{x + QUIET} {y + QUIET}h1v1h-1z" for y in range(count) for x in range(count) if code.isDark(y, x)]
    return {"size": count + 2 * QUIET, "path": "".join(cells)}
