// Paneles laterales del listado de enfrentamientos («Filtrar y ordenar» y «Pendientes de acción»): se abren con su
// botón, se cierran con la aspa, Escape o pulsando fuera (deslizándose hacia la izquierda) y el foco vuelve al botón.
// En el de filtros, cada opción es un enlace que recarga: se vuelve a abrir tras elegirla.
(function () {
  // Cierra ``dialog`` deslizándolo; ``animationend`` lo cierra y el temporizador cubre navegadores que no lo emiten.
  function slideClose(dialog) {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      dialog.classList.remove('is-closing');
      dialog.close();
    };
    dialog.classList.add('is-closing');
    dialog.addEventListener('animationend', (event) => { if (event.target === dialog) finish(); });
    setTimeout(finish, 400);
  }

  const KEY = 'zyra-match-filters-open';
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  document.querySelectorAll('[data-filters-dialog]').forEach((dialog) => {
    if (typeof dialog.showModal !== 'function') return;
    const trigger = document.querySelector('[data-filters-open="' + dialog.id + '"]');
    const remember = dialog.id === 'match-filters';
    const open = () => { if (!dialog.open) dialog.showModal(); };
    const close = () => {
      if (!dialog.open || dialog.classList.contains('is-closing')) return;
      if (reduced.matches) { dialog.close(); return; }
      slideClose(dialog);
    };
    if (trigger) trigger.addEventListener('click', open);
    dialog.querySelectorAll('[data-filters-close]').forEach((button) => button.addEventListener('click', close));
    // Escape: algunos navegadores cierran el <dialog> sin dejar cancelar «cancel»; se intercepta la tecla para animarlo siempre.
    dialog.addEventListener('keydown', (event) => { if (event.key === 'Escape') { event.preventDefault(); close(); } });
    dialog.addEventListener('cancel', (event) => { event.preventDefault(); close(); });
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) close();
      if (remember && event.target.closest?.('a.z-fchip')) sessionStorage.setItem(KEY, '1');
    });
    if (remember) dialog.querySelectorAll('select').forEach((select) => select.addEventListener('change', () => sessionStorage.setItem(KEY, '1')));
    // Si el panel se cerró con el ratón, el botón recupera el foco sin marco (con Escape o el teclado, con él).
    let byPointer = false;
    dialog.addEventListener('pointerdown', () => { byPointer = true; });
    dialog.addEventListener('keydown', () => { byPointer = false; });
    dialog.addEventListener('close', () => {
      if (remember) sessionStorage.removeItem(KEY);
      if (!trigger) return;
      trigger.classList.toggle('no-ring', byPointer);
      trigger.focus({ preventScroll: true });
      trigger.addEventListener('blur', () => trigger.classList.remove('no-ring'), { once: true });
    });
    if (remember && sessionStorage.getItem(KEY)) { sessionStorage.removeItem(KEY); open(); }
  });
})();
