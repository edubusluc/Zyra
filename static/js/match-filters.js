// Panel «Filtrar y ordenar» del listado de enfrentamientos: se abre con el botón, se cierra con la aspa, el botón
// final, Escape o pulsando fuera, y vuelve a abrirse tras elegir una opción (cada opción es un enlace que recarga).
(function () {
  const dialog = document.querySelector('[data-filters-dialog]');
  if (!dialog || typeof dialog.showModal !== 'function') return;
  const KEY = 'zyra-match-filters-open';
  const trigger = document.querySelector('[data-filters-open]');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  const open = () => { if (!dialog.open) dialog.showModal(); };
  // Se cierra deslizando hacia la izquierda; al terminar, el foco vuelve al botón (si no, la página queda enmarcada).
  const close = () => {
    if (!dialog.open || dialog.classList.contains('is-closing')) return;
    if (reduced.matches) { dialog.close(); return; }
    dialog.classList.add('is-closing');
    dialog.addEventListener('animationend', () => { dialog.classList.remove('is-closing'); dialog.close(); }, { once: true });
  };
  document.querySelectorAll('[data-filters-open]').forEach((button) => button.addEventListener('click', open));
  dialog.querySelectorAll('[data-filters-close]').forEach((button) => button.addEventListener('click', close));
  dialog.addEventListener('cancel', (event) => { event.preventDefault(); close(); });
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) close();
    if (event.target.closest && event.target.closest('a.z-fchip')) sessionStorage.setItem(KEY, '1');
  });
  dialog.querySelectorAll('select').forEach((select) => select.addEventListener('change', () => sessionStorage.setItem(KEY, '1')));
  dialog.addEventListener('close', () => { sessionStorage.removeItem(KEY); if (trigger) trigger.focus({ preventScroll: true }); });
  if (sessionStorage.getItem(KEY)) { sessionStorage.removeItem(KEY); open(); }
})();
