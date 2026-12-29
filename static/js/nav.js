// Cápsula de navegación (cabecera y barra inferior móvil): fija en su sitio, con un indicador lima que se
// desliza de la pestaña anterior a la actual al cambiar de sección.
//
// Cada página guarda en sessionStorage la pestaña activa al salir (pagehide); la siguiente arranca el
// indicador en esa pestaña y lo mueve a la suya. Solo se anima un elemento decorativo (left/top/width/height,
// pointer-events: none): no hay transform, ni hover/active animados, ni preventDefault, ni retraso de la
// navegación, así que un clic rápido nunca se pierde (PR #92). Con prefers-reduced-motion el indicador salta.
(function () {
  const KEY = 'zyraNavPrev';
  const MAX_AGE = 10000;  // ms: la pestaña guardada solo vale si se ha navegado hace poco
  const bars = [];
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');

  function read() {
    try { return JSON.parse(sessionStorage.getItem(KEY)) || {}; } catch (e) { return {}; }
  }

  function place(bar, link) {
    const box = bar.ind;
    box.style.left = link.offsetLeft + 'px';
    box.style.top = link.offsetTop + 'px';
    box.style.width = link.offsetWidth + 'px';
    box.style.height = link.offsetHeight + 'px';
  }

  function settle(bar, immediate) {
    const links = bar.links;
    const active = links[bar.active];
    if (!active || !active.offsetWidth) return;
    bar.list.setAttribute('data-ind', '');
    if (immediate) {
      bar.ind.classList.remove('is-moving');
      place(bar, active);
    }
  }

  function start(bar, prevIndex) {
    const links = bar.links;
    const active = links[bar.active];
    // Antes de leer ninguna medida (lo que obliga al navegador a calcular estilos) se apaga la pastilla propia
    // del enlace y se deja su texto claro si va a haber deslizamiento: así no se ve un fundido lima fantasma
    // sobre la pestaña nueva ni texto a medio cambiar de color.
    const prev = links[prevIndex];
    const slide = !!prev && prevIndex !== bar.active && !reduce.matches;
    bar.list.setAttribute('data-ind', '');
    if (slide) bar.list.classList.add('is-sliding');
    if (!active.offsetWidth) { bar.list.classList.remove('is-sliding'); return; }
    if (!slide) {
      place(bar, active);
      return;
    }
    // Arranca en la pestaña anterior y, en el siguiente fotograma, se desliza a la actual
    place(bar, prev);
    bar.moving = true;
    window.requestAnimationFrame(function () {
      window.requestAnimationFrame(function () {
        bar.ind.classList.add('is-moving');
        place(bar, active);
        // El texto de la pestaña nueva se oscurece (fundido de 0,17 s en el CSS) justo cuando el indicador llega
        // debajo: el deslizamiento dura 0,5 s pero frena al final.
        setTimeout(function () { bar.list.classList.remove('is-sliding'); }, 170);
        setTimeout(function () { bar.moving = false; relayout(); }, 560);
      });
    });
  }

  function init() {
    const saved = read();
    const fresh = saved.t && Date.now() - saved.t < MAX_AGE;
    document.querySelectorAll('.z-header .z-nav, .z-bottom-nav ul').forEach(function (list) {
      if (list.hasAttribute('data-ind-init')) return;  // ya preparada (init se llama dos veces)
      list.setAttribute('data-ind-init', '');
      const links = Array.prototype.slice.call(list.querySelectorAll('a'));
      const active = links.findIndex(function (a) { return a.classList.contains('is-active'); });
      if (active < 0) return;
      const ind = document.createElement('span');
      ind.className = 'z-nav-ind';
      ind.setAttribute('aria-hidden', 'true');
      list.appendChild(ind);
      const bar = { list: list, links: links, ind: ind, active: active, id: list.closest('.z-bottom-nav') ? 'bn' : 'nav' };
      bars.push(bar);
      start(bar, fresh && typeof saved[bar.id] === 'number' ? saved[bar.id] : -1);
    });
  }

  // Al salir se guarda la pestaña activa de cada barra; en la caché de ida y vuelta no se anima
  window.addEventListener('pagehide', function () {
    if (!bars.length) {  // página fuera de las secciones (perfil...): el siguiente salto no se anima
      try { sessionStorage.removeItem(KEY); } catch (e) { /* nada */ }
      return;
    }
    const data = { t: Date.now() };
    bars.forEach(function (bar) { data[bar.id] = bar.active; });
    try { sessionStorage.setItem(KEY, JSON.stringify(data)); } catch (e) { /* sin almacenamiento: no pasa nada */ }
  });

  // Cambios de ancho o de fuente: el indicador se recoloca sin animar
  // (no mientras el indicador se desliza: al cargar la fuente se cortaría la animación)
  function relayout() { bars.forEach(function (bar) { if (!bar.moving) settle(bar, true); }); }
  window.addEventListener('resize', relayout);
  if (document.fonts) document.fonts.ready.then(relayout).catch(function () { /* sin fuentes: se queda como está */ });

  init();
  // nav.js se carga justo tras la cabecera: la barra inferior aún no existe, se prepara al terminar el HTML
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
})();

// En móvil la cápsula superior se esconde al bajar y vuelve al subir; la barra inferior (la navegación principal)
// se queda siempre. En escritorio la cápsula está siempre fija.
(function () {
  const header = document.querySelector('.z-header');
  if (!header) return;
  const mobile = window.matchMedia('(max-width: 991.98px)');
  const root = document.body;
  const TOLERANCE = 8;  // px: ignora los pequeños temblores del scroll táctil
  let lastY = window.scrollY;
  let ticking = false;

  function show() { root.classList.remove('z-nav-hidden'); }

  function update() {
    ticking = false;
    if (!mobile.matches) { show(); return; }
    const y = Math.max(window.scrollY, 0);
    const delta = y - lastY;
    if (Math.abs(delta) < TOLERANCE) return;
    lastY = y;
    // Arriba del todo o con un menú de la cabecera abierto, siempre visible
    if (delta < 0 || y <= 80 || header.querySelector('.dropdown-menu.show')) show();
    else root.classList.add('z-nav-hidden');
  }

  window.addEventListener('scroll', function () {
    if (!ticking) {
      ticking = true;
      window.requestAnimationFrame(update);
    }
  }, { passive: true });
  // Navegando con el teclado, la cápsula que recibe el foco se vuelve a mostrar
  header.addEventListener('focusin', show);
})();

// Al escribir en un campo (teclado abierto en el móvil), la barra inferior se esconde: no tapa
// el campo ni el botón de enviar. Vuelve al salir del campo.
(function () {
  const FIELD = 'input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=hidden]), textarea, select, .z-select-trigger';
  const root = document.body;
  document.addEventListener('focusin', function (event) {
    if (event.target.matches && event.target.matches(FIELD)) root.classList.add('z-typing');
  });
  document.addEventListener('focusout', function (event) {
    if (event.target.matches && event.target.matches(FIELD)) root.classList.remove('z-typing');
  });
})();
