"""Ventanas emergentes de SNP (publicidad, avisos) que tapan los menús: el lector las cierra o las salta."""
import os
from concurrent.futures import ThreadPoolExecutor
from unittest import SkipTest, mock

from django.test import SimpleTestCase

from . import scraper

NO_CHROMIUM = object()
HOME = """<html><body>
<a id="menu" href="#" onclick="document.getElementById('r').textContent='abierto';return false">Series Nacionales</a>
<span id="r"></span>
{overlay}
</body></html>"""
FIXED = "position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,.6);z-index:9999"
OVERLAYS = {
    "boton_x": f'<div role="dialog" style="{FIXED}"><div>Promo<button id="c" onclick="this.closest(\'[role=dialog]\').remove()">×</button></div></div>',
    "bootstrap": f'<div class="modal show" style="{FIXED}"><div><button class="btn-close" onclick="this.closest(\'.modal\').remove()"></button></div></div>',
    "solo_escape": f'<div aria-modal="true" style="{FIXED}"><script>document.addEventListener("keydown",e=>{{if(e.key==="Escape")document.querySelector("[aria-modal]").remove()}})</script></div>',
    "sin_cierre": f'<div id="x" style="{FIXED}">Sin botón</div>',
}


def in_browser(overlay, check):
    """
    Abre la web de prueba con ese anuncio en Chromium real y ejecuta ``check(page)``. Playwright mantiene un bucle
    asíncrono en su hilo y Django no deja tocar la base de datos en él: se usa un hilo propio, como ``SnpBrowser``.
    """
    from playwright.sync_api import Error, sync_playwright

    def work():
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except Error:  # Chromium instalado en otra ruta (entornos de desarrollo) o ausente
                path = "/opt/pw-browsers/chromium"
                if not os.path.exists(path):
                    return NO_CHROMIUM
                browser = pw.chromium.launch(executable_path=path, args=["--no-sandbox"])
            try:
                page = browser.new_page()
                page.set_content(HOME.format(overlay=OVERLAYS[overlay]))
                return check(page)
            finally:
                browser.close()

    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(work).result()
    if result is NO_CHROMIUM:
        raise SkipTest("Chromium no disponible")
    return result


class OverlayTests(SimpleTestCase):
    """Con Chromium real: un anuncio encima de la web no debe impedir pulsar el menú."""

    def test_click_goes_through_every_kind_of_overlay(self):
        def check(page):
            scraper._click(page, page.query_selector("#menu"), lambda m: None)
            return page.inner_text("#r")
        for name in OVERLAYS:
            with self.subTest(name):
                self.assertEqual(in_browser(name, check), "abierto")

    def test_dismiss_closes_dialogs_with_their_close_button_or_escape(self):
        def check(page):
            return scraper._dismiss_overlays(page, lambda m: None), scraper._visible_overlay(page.main_frame)
        for name in ("boton_x", "bootstrap", "solo_escape"):
            with self.subTest(name):
                self.assertEqual(in_browser(name, check), (True, None))

    def test_dismiss_does_nothing_without_overlay(self):
        def check(page):
            page.evaluate("document.querySelector('[role=dialog]').remove()")
            return scraper._dismiss_overlays(page, lambda m: None)
        self.assertFalse(in_browser("boton_x", check))

    def test_dismiss_never_raises_on_broken_page(self):
        self.assertFalse(scraper._dismiss_overlays(mock.Mock(), lambda m: None))
