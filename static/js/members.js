// Miembros e invitaciones: pestañas, buscador y filtros del listado, menú de cada persona, panel «Invitar» y copiar el enlace.
// La pestaña va en la dirección (#invitaciones), así que recargar o volver tras una acción abre la misma.
(function () {
  const root = document.querySelector('[data-members]');
  if (!root) return;

  /* ---- Pestañas ---- */
  const tabs = [...root.querySelectorAll('[role="tab"]')];
  function showTab(tab) {
    tabs.forEach((item) => {
      const on = item === tab;
      item.setAttribute('aria-selected', String(on));
      item.tabIndex = on ? 0 : -1;
      document.getElementById(item.getAttribute('aria-controls')).hidden = !on;
    });
  }
  function chooseTab(tab) {
    showTab(tab);
    history.replaceState(history.state, '', '#' + tab.getAttribute('aria-controls'));
  }
  function tabFromAddress() {
    const tab = tabs.find((item) => '#' + item.getAttribute('aria-controls') === window.location.hash);
    if (tab) showTab(tab);
  }
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => chooseTab(tab));
    tab.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      const step = event.key === 'ArrowRight' ? 1 : -1;
      const next = tabs[(index + step + tabs.length) % tabs.length];
      chooseTab(next);
      next.focus();
    });
  });
  window.addEventListener('hashchange', tabFromAddress);
  tabFromAddress();

  /* ---- Buscador y filtros ---- */
  const field = root.querySelector('[data-member-search]');
  const filters = [...root.querySelectorAll('input[name="member-filter"]')];
  const plain = (text) => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const rows = [...root.querySelectorAll('[data-member]')].map((el) => ({ el, text: plain(el.dataset.search) }));
  function filterMembers() {
    const words = plain(field.value).split(/\s+/).filter(Boolean);
    const only = filters.find((input) => input.checked)?.value || 'all';
    let shown = 0;
    rows.forEach(({ el, text }) => {
      const inFilter = only === 'all' || (only === 'unlinked' ? 'unlinked' in el.dataset : el.dataset.role === only);
      el.hidden = !inFilter || !words.every((word) => text.includes(word));
      if (!el.hidden) shown += 1;
    });
    root.querySelectorAll('[data-member-group]').forEach((group) => {
      const count = group.querySelectorAll('[data-member]:not([hidden])').length;
      group.hidden = !count;
      group.querySelector('[data-member-count]').textContent = count;
    });
    root.querySelector('[data-member-empty]').hidden = shown > 0;
    root.querySelector('[data-member-status]').textContent = interpolate(ngettext('%s miembro', '%s miembros', shown), [shown]);
  }
  field.addEventListener('input', filterMembers);
  filters.forEach((input) => input.addEventListener('change', () => {
    filterMembers();
    input.parentElement.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }));
  root.querySelector('[data-member-clear]').addEventListener('click', () => {
    field.value = '';
    filters[0].checked = true;
    filterMembers();
    field.focus();
  });
  // Al volver atrás el navegador puede conservar lo escrito o el filtro elegido.
  if (field.value || !filters[0].checked) filterMembers();

  // La barra solo lleva fondo cuando queda fija sobre las filas, bajo la cabecera (o arriba si está escondida).
  const tools = root.querySelector('[data-member-tools]');
  const headerHeight = Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--z-header-h')) || 0;
  window.addEventListener('scroll', () => tools.classList.toggle('is-stuck', tools.getBoundingClientRect().top <= headerHeight + 1), { passive: true });

  /* ---- Menú de cada persona y panel «Invitar» ---- */
  const GAP = 6;
  const EDGE = 8;
  // En escritorio el menú sale junto a su botón, hacia arriba si no cabe; en móvil es una hoja inferior (CSS).
  function placeMenu(dialog, opener) {
    const button = opener.getBoundingClientRect();
    const height = dialog.offsetHeight;
    const below = button.bottom + GAP;
    const top = below + height + EDGE > window.innerHeight ? button.top - height - GAP : below;
    dialog.style.setProperty('--menu-top', Math.max(EDGE, top) + 'px');
    dialog.style.setProperty('--menu-right', Math.max(EDGE, document.documentElement.clientWidth - button.right) + 'px');
  }
  function outside(dialog, event) {
    const box = dialog.getBoundingClientRect();
    return event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom;
  }
  root.querySelectorAll('[data-dialog-open]').forEach((opener) => {
    const dialog = document.getElementById(opener.dataset.dialogOpen);
    let closedBy = null;
    dialog.tabIndex = -1;
    opener.addEventListener('click', (event) => {
      closedBy = null;
      dialog.showModal();
      // Con el ratón o el dedo el foco va al propio panel: Safari marcaba en lima la primera opción como si estuviera elegida.
      if (event.detail > 0) dialog.focus();
      if ('dialogAnchored' in dialog.dataset) placeMenu(dialog, opener);
    });
    dialog.addEventListener('click', (event) => {
      if (!event.target.closest('[data-dialog-close]') && !(event.target === dialog && outside(dialog, event))) return;
      closedBy = event;
      dialog.close();
    });
    dialog.addEventListener('close', () => window.ZyraForms?.returnFocus(opener, closedBy));
    // El popup de confirmación y el bloqueo del envío quedan debajo de un diálogo abierto: se cierra antes.
    dialog.addEventListener('submit', (event) => {
      if ('confirm' in event.target.dataset) dialog.close();
    }, true);
  });
  window.addEventListener('resize', () => root.querySelectorAll('[data-dialog-anchored][open]').forEach((dialog) => dialog.close()));
  // El servidor ha rechazado el email: el panel vuelve abierto, con el error bajo el campo.
  root.querySelector('[data-dialog-autoopen]')?.showModal();

  /* ---- Copiar el enlace ---- */
  root.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-copy]');
    if (!button) return;
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
    } catch {
      // Sin permiso para el portapapeles: queda seleccionado para copiarlo a mano.
      button.parentElement.querySelector('input').select();
      return;
    }
    button.textContent = gettext('Copiado');
  });
})();
