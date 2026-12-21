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
    if (!active || !active.offsetWidth) return;
    bar.list.setAttribute('data-ind', '');
    const prev = links[prevIndex];
    if (!prev || prevIndex === bar.active || reduce.matches) {
      place(bar, active);
      return;
    }
    // Arranca en la pestaña anterior y, en el siguiente fotograma, se desliza a la actual
    place(bar, prev);
    bar.list.classList.add('is-sliding');
    window.requestAnimationFrame(function () {
      window.requestAnimationFrame(function () {
        bar.ind.classList.add('is-moving');
        place(bar, active);
        const done = function () { bar.list.classList.remove('is-sliding'); };
        bar.ind.addEventListener('transitionend', done, { once: true });
        setTimeout(done, 700);
      });
    });
  }

  function init() {
    const saved = read();
    const fresh = saved.t && Date.now() - saved.t < MAX_AGE;
    document.querySelectorAll('.z-header .z-nav, .z-bottom-nav ul').forEach(function (list) {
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
  function relayout() { bars.forEach(function (bar) { settle(bar, true); }); }
  window.addEventListener('resize', relayout);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(relayout);

  init();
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
