// Pestañas de la ficha del club: sin JavaScript se ven todos los bloques; con él, uno cada vez.
// Un enlace con ancla (#crm, #suspender…) abre la pestaña que contiene ese bloque y la última pestaña se recuerda en la dirección.
document.addEventListener('DOMContentLoaded', function () {
  const nav = document.getElementById('club-tabs');
  if (!nav) return;
  const buttons = Array.from(nav.querySelectorAll('[role=tab]'));
  const panels = Array.from(document.querySelectorAll('.bo-tabpanel'));
  nav.hidden = false;

  function show(key, focus) {
    buttons.forEach((b) => {
      const on = b.dataset.tab === key;
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      b.tabIndex = on ? 0 : -1;
      if (on && focus) b.focus();
    });
    panels.forEach((p) => { p.hidden = p.dataset.tab !== key; });
  }

  function fromHash() {
    const id = decodeURIComponent(location.hash.slice(1));
    const target = id && document.getElementById(id);
    const panel = target && target.closest('.bo-tabpanel');
    const tab = panel ? panel.dataset.tab : (buttons.some((b) => b.dataset.tab === id) ? id : 'resumen');
    show(tab);
    if (target) target.scrollIntoView();
  }

  buttons.forEach((b, i) => {
    b.addEventListener('click', () => { show(b.dataset.tab); history.replaceState(null, '', '#' + b.dataset.tab); });
    b.addEventListener('keydown', (e) => {
      const step = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
      if (!step) return;
      e.preventDefault();
      show(buttons[(i + step + buttons.length) % buttons.length].dataset.tab, true);
    });
  });
  window.addEventListener('hashchange', fromHash);
  fromHash();
});
