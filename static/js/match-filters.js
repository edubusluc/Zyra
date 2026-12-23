// Listado y calendario de enfrentamientos, plantilla y estadísticas: paneles laterales («Filtrar y ordenar» y «Pendientes de acción») y filtros sin recarga.
// Los paneles se abren con su botón y se cierran con la aspa, Escape o pulsando fuera, deslizándose hacia la izquierda;
// el foco vuelve al botón. Cada opción de «Filtrar y ordenar» es un enlace (o un selector) que sigue funcionando sin
// JavaScript; con él, se pide la página nueva y se sustituye el contenido sin cerrar el panel ni recargar.
// Mientras llega la respuesta el panel lleva aria-busy: style.css atenúa el listado y muestra la línea de carga.
// En las páginas con gráficos (data-filters-reload) la página sí se recarga y el panel se reabre como estaba.
(function () {
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  // Panel de filtros de la página: el que lleva data-filters-main (los demás, como «Pendientes», solo se abren y cierran).
  const filtersDialog = (doc = document) => doc.querySelector('[data-filters-main]');

  // Cierra ``dialog`` deslizándolo; ``animationend`` lo cierra y el temporizador cubre navegadores que no lo emiten.
  function slideClose(dialog) {
    let done = false;
    // Solo cuenta el final del deslizamiento: el fondo y la entrada de la página también emiten «animationend».
    const ended = (event) => {
      if (event.target === dialog && event.animationName === 'z-fdrawer-out' && !event.pseudoElement) finish();
    };
    const finish = () => {
      if (done) return;
      done = true;
      dialog.removeEventListener('animationend', ended);
      dialog.classList.remove('is-closing');
      dialog.close();
    };
    dialog.classList.add('is-closing');
    dialog.addEventListener('animationend', ended);
    setTimeout(finish, 400);
  }

  function closeDialog(dialog) {
    if (!dialog.open || dialog.classList.contains('is-closing')) return;
    if (reduced.matches) dialog.close();
    else slideClose(dialog);
  }

  // Sustituye el contenido de la página por el de ``html`` sin tocar el panel abierto: lo de antes y lo de después
  // del panel se cambia por lo nuevo y, dentro, solo la lista de opciones (con sus acordeones como estaban).
  function swapContent(html) {
    const next = new DOMParser().parseFromString(html, 'text/html');
    const oldDialog = filtersDialog();
    const newDialog = filtersDialog(next);
    if (!oldDialog || !newDialog) return false;
    const oldRoot = oldDialog.parentElement;
    const newRoot = newDialog.parentElement;
    const content = (root, dialog) => {
      const kids = [...root.children].filter((el) => el.tagName !== 'SCRIPT');
      const at = kids.indexOf(dialog);
      return { before: kids.slice(0, at), after: kids.slice(at + 1) };
    };
    const old = content(oldRoot, oldDialog);
    const fresh = content(newRoot, newDialog);
    old.before.forEach((el) => el.remove());
    old.after.forEach((el) => el.remove());
    oldDialog.before(...fresh.before.map((el) => document.importNode(el, true)));
    oldDialog.after(...fresh.after.map((el) => document.importNode(el, true)));
    // Por su título y no por posición: al cambiar de competición puede haber un apartado más o menos.
    const facet = (details) => details.querySelector('summary')?.textContent.trim();
    const opened = new Map([...oldDialog.querySelectorAll('details')].map((d) => [facet(d), d.open]));
    const scroll = oldDialog.querySelector('.z-fdrawer-body')?.scrollTop || 0;
    oldDialog.innerHTML = newDialog.innerHTML;
    oldDialog.querySelectorAll('details').forEach((d) => { d.open = opened.get(facet(d)) ?? d.open; });
    const body = oldDialog.querySelector('.z-fdrawer-body');
    if (body) body.scrollTop = scroll;
    document.title = next.title || document.title;
    window.zyraPicker?.init();
    window.zyraSelector?.init();
    setupDialogs();
    return true;
  }

  // Pide ``url`` y sustituye el contenido; rechaza la promesa si algo falla (quien llama navega con normalidad).
  async function loadView(url, focus) {
    const dialog = filtersDialog();
    dialog?.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(url, { headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' });
      if (!response.ok || !swapContent(await response.text())) throw new Error('swap');
      history.pushState({ zyraList: true }, '', url);
      focus();
    } finally {
      filtersDialog()?.removeAttribute('aria-busy');
    }
  }

  // Tras sustituir el panel, el foco vuelve a la misma opción (por posición) o al mismo selector.
  function focusAgain(link, select) {
    const dialog = filtersDialog();
    if (!dialog) return;
    let target = null;
    if (select?.id) target = dialog.querySelector('#' + select.id);
    else if (link) target = dialog.querySelectorAll('a.z-fchip, a.z-fclear')[link.index] || null;
    // El selector con buscador muestra un campo de texto: ahí va el foco.
    const field = target?.matches('select') ? target.closest('.z-fform')?.querySelector('input') : target;
    field?.focus({ preventScroll: true });
  }

  // Dirección a la que iría el formulario ``form`` (GET) con lo que lleva rellenado.
  function formUrl(form) {
    const path = new URL(form.getAttribute('action') || window.location.pathname, window.location.href).pathname;
    return path + '?' + new URLSearchParams(new FormData(form));
  }

  // Clic con otra tecla o botón: el navegador abre el enlace como siempre (pestaña nueva, etc.).
  const opensElsewhere = (event) => event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey;

  function applyOption(url, link, select) {
    loadView(url, () => focusAgain(link, select)).catch(() => { window.location.href = url; });
  }

  // ---- Páginas con gráficos: recarga y vuelve a abrir el panel ----
  const REOPEN_KEY = 'zyraFiltersReopen';
  const REOPEN_MS = 15000;
  const reloads = (dialog) => dialog.dataset.filtersReload !== undefined;
  const facetName = (details) => details.querySelector('summary')?.textContent.trim();

  // Guarda cómo está el panel ``dialog`` para reabrirlo igual al cargar la página siguiente.
  function rememberPanel(dialog, focus) {
    const state = {
      id: dialog.id, path: window.location.pathname, at: Date.now(), focus,
      scroll: dialog.querySelector('.z-fdrawer-body')?.scrollTop || 0,
      facets: [...dialog.querySelectorAll('details')].map((d) => [facetName(d), d.open]),
    };
    try { sessionStorage.setItem(REOPEN_KEY, JSON.stringify(state)); } catch { /* sin almacenamiento: el panel queda cerrado */ }
  }

  function reopenPanel() {
    let state = null;
    try {
      state = JSON.parse(sessionStorage.getItem(REOPEN_KEY));
      sessionStorage.removeItem(REOPEN_KEY);
    } catch { return; }
    if (state?.path !== window.location.pathname || Date.now() - state.at > REOPEN_MS) return;
    const dialog = document.getElementById(state.id);
    if (!dialog || !reloads(dialog) || typeof dialog.showModal !== 'function') return;
    const facets = new Map(state.facets);
    dialog.querySelectorAll('details').forEach((d) => { d.open = facets.get(facetName(d)) ?? d.open; });
    dialog.classList.add('is-restored');  // ya estaba abierto: sin animación de entrada
    dialog.showModal();
    dialog.addEventListener('close', () => dialog.classList.remove('is-restored'), { once: true });
    const body = dialog.querySelector('.z-fdrawer-body');
    if (body) body.scrollTop = state.scroll;
    const active = [...dialog.querySelectorAll('a.z-fchip')].find((a) => a.textContent.trim() === state.focus);
    (active || dialog.querySelector('[data-filters-close]'))?.focus({ preventScroll: true });
  }

  function setupDialog(dialog) {
    if (dialog.dataset.ready) return;
    dialog.dataset.ready = '1';
    const trigger = () => document.querySelector('[data-filters-open="' + dialog.id + '"]');
    let byPointer = false;
    dialog.addEventListener('pointerdown', () => { byPointer = true; });
    dialog.addEventListener('keydown', (event) => {
      byPointer = false;
      // Escape: algunos navegadores cierran el <dialog> sin dejar cancelar «cancel»; se intercepta la tecla.
      if (event.key === 'Escape') { event.preventDefault(); closeDialog(dialog); }
    });
    dialog.addEventListener('cancel', (event) => { event.preventDefault(); closeDialog(dialog); });
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog || event.target.closest('[data-filters-close]')) { closeDialog(dialog); return; }
      const link = event.target.closest('a.z-fchip, a.z-fclear');
      if (!link || opensElsewhere(event)) return;
      if (reloads(dialog)) {
        rememberPanel(dialog, link.textContent.trim());
        dialog.setAttribute('aria-busy', 'true');
        return;
      }
      if (dialog.dataset.filtersMain === undefined) return;
      event.preventDefault();
      const options = Array.from(dialog.querySelectorAll('a.z-fchip, a.z-fclear'));
      applyOption(link.href, { index: options.indexOf(link) });
    });
    dialog.addEventListener('change', (event) => {
      const select = event.target.closest?.('select[data-filters-submit]');
      if (!select?.form) return;
      if (reloads(dialog)) {
        rememberPanel(dialog, select.value);
        dialog.setAttribute('aria-busy', 'true');
        window.location.href = formUrl(select.form);
      } else applyOption(formUrl(select.form), null, select);
    });
    // Si el panel se cerró con el ratón, el botón recupera el foco sin marco (con Escape o el teclado, con él).
    dialog.addEventListener('close', () => {
      const button = trigger();
      if (!button) return;
      button.classList.toggle('no-ring', byPointer);
      button.focus({ preventScroll: true });
      button.addEventListener('blur', () => button.classList.remove('no-ring'), { once: true });
    });
  }

  function setupDialogs() {
    document.querySelectorAll('[data-filters-dialog]').forEach((dialog) => {
      if (typeof dialog.showModal === 'function') setupDialog(dialog);
    });
  }

  document.addEventListener('click', (event) => {
    const button = event.target.closest?.('[data-filters-open]');
    if (!button) return;
    const dialog = document.getElementById(button.dataset.filtersOpen);
    if (!dialog || typeof dialog.showModal !== 'function' || dialog.open) return;
    dialog.showModal();
    // Con el ratón o el dedo el foco va al propio panel: Safari marcaba en lima la primera opción como si estuviera elegida.
    if (event.detail > 0) {
      dialog.tabIndex = -1;
      dialog.focus();
    }
  });
  // Atrás/adelante tras filtrar sin recarga: se pide la página de esa dirección.
  if (filtersDialog()) {
    window.addEventListener('popstate', (event) => { if (event.state?.zyraList) window.location.reload(); });
    history.replaceState({ zyraList: true }, '');
  }
  // Volver con el botón Atrás a una página guardada en caché: ya no se está cargando nada.
  window.addEventListener('pageshow', () => {
    document.querySelectorAll('[data-filters-dialog]').forEach((dialog) => dialog.removeAttribute('aria-busy'));
  });
  setupDialogs();
  reopenPanel();
})();
