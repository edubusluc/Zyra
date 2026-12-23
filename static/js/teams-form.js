/*
 * Gestionar equipos ([data-teams]): una fila por rival con sus datos en campos ocultos. Pulsar una fila abre el
 * panel para cambiarlos; con varias marcadas, el panel los cambia todos a la vez. Nada se guarda hasta «Guardar».
 */
(function () {
  const root = document.querySelector('[data-teams]');
  const panel = document.querySelector('[data-team-panel]');
  if (!root || !panel || !root.querySelector('[data-team-row]')) return;
  const normalize = (text) => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
  const FIELDS = ['gender', 'division', 'country'];
  const rows = Array.from(root.querySelectorAll('[data-team-row]'));
  const field = (row, key) => row.querySelector(`[data-field="${key}"]`);
  const pick = (row) => row.querySelector('[data-teams-pick]');
  const group = (row) => field(row, 'in_group');
  const isChanged = (row) => (group(row).checked ? '1' : '0') !== group(row).dataset.initial
    || FIELDS.some((key) => field(row, key).value !== field(row, key).dataset.initial);
  const q = (selector) => root.querySelector(selector);
  const search = q('[data-teams-search]');
  const all = q('[data-teams-all]');
  const save = q('[data-teams-save]');
  const bulk = q('[data-teams-bulk]');
  const filters = Array.from(root.querySelectorAll('[data-teams-filter]'));
  const list = new Intl.ListFormat(document.documentElement.lang || 'es', { type: 'conjunction' });

  // Nombre de cada dato y de cada opción, tal como salen en el panel
  const names = {};
  const labels = {};
  FIELDS.forEach((key) => {
    const box = panel.querySelector(`[data-panel-field="${key}"]`);
    names[key] = box.dataset.label.toLowerCase();
    labels[key] = {};
    box.querySelectorAll('input').forEach((radio) => { labels[key][radio.value] = radio.closest('label').textContent.trim(); });
  });
  const missing = (row) => FIELDS.filter((key) => !field(row, key).value);

  // El filtro de grupo mira lo guardado: al mover el interruptor, la fila no desaparece de debajo del dedo.
  const matches = {
    '': () => true,
    in: (row) => group(row).dataset.initial === '1',
    out: (row) => group(row).dataset.initial === '0',
    missing: (row) => missing(row).length > 0,
  };

  function paintRow(row) {
    row.querySelector('[data-team-data]').textContent = FIELDS.map((key) => labels[key][field(row, key).value]).filter(Boolean).join(' · ');
    const gaps = missing(row).map((key) => names[key]);
    const note = row.querySelector('[data-team-missing]');
    note.hidden = !gaps.length;
    note.textContent = gaps.length ? interpolate(gettext('Falta %s'), [list.format(gaps)]) : '';
    row.classList.toggle('is-changed', isChanged(row));
  }

  function paintActions(marked, changes) {
    const many = marked > 0;
    save.hidden = many;
    q('[data-teams-cancel]').hidden = many;
    bulk.hidden = !many;
    q('[data-teams-unmark]').hidden = !many;
    save.disabled = !changes;
    save.textContent = changes ? interpolate(ngettext('Guardar %s cambio', 'Guardar %s cambios', changes), [changes]) : gettext('Sin cambios');
    bulk.textContent = interpolate(ngettext('Cambiar %s equipo', 'Cambiar %s equipos', marked), [marked]);
    q('[data-teams-selected]').textContent = many
      ? interpolate(ngettext('%s marcado', '%s marcados', marked), [marked]) : gettext('Marcar todos');
  }

  function refresh() {
    const text = normalize(search.value);
    const filter = filters.find((button) => button.getAttribute('aria-pressed') === 'true').dataset.teamsFilter;
    rows.forEach((row) => {
      paintRow(row);
      row.hidden = !normalize(row.dataset.name).includes(text) || !matches[filter](row);
    });
    filters.forEach((button) => { button.querySelector('span').textContent = rows.filter(matches[button.dataset.teamsFilter]).length; });
    const visible = rows.filter((row) => !row.hidden);
    const visibleMarked = visible.filter((row) => pick(row).checked).length;
    all.checked = visible.length > 0 && visibleMarked === visible.length;
    all.indeterminate = visibleMarked > 0 && !all.checked;
    all.closest('label').hidden = !visible.length;
    q('[data-teams-empty]').hidden = visible.length > 0;
    paintActions(rows.filter((row) => pick(row).checked).length, rows.filter(isChanged).length);
  }

  // --- Panel: un equipo o los marcados ---------------------------------------------------
  let editing = [];
  let opener = null;
  function openPanel(targets, button) {
    editing = targets;
    opener = button;
    const single = targets.length === 1;
    panel.querySelector('[data-panel-title]').textContent = single
      ? targets[0].dataset.name : interpolate(gettext('%s equipos'), [targets.length]);
    FIELDS.forEach((key) => {
      const box = panel.querySelector(`[data-panel-field="${key}"]`);
      const { value } = field(targets[0], key);
      const same = targets.every((row) => field(row, key).value === value);
      box.querySelector('[data-panel-mixed]').hidden = same;
      box.querySelectorAll('input').forEach((radio) => { radio.checked = same && radio.value === value; });
    });
    panel.querySelector('[data-panel-group]').hidden = single;
    panel.querySelectorAll('[name="panel-in_group"]').forEach((radio) => { radio.checked = false; });
    panel.showModal();
  }
  function closePanel(event) {
    panel.close();
    const target = opener && !opener.hidden ? opener : save;
    window.ZyraForms.returnFocus(target.disabled ? search : target, event);
  }
  function applyPanel(event) {
    const chosen = (key) => panel.querySelector(`[name="panel-${key}"]:checked`)?.value;
    editing.forEach((row) => {
      FIELDS.forEach((key) => { if (chosen(key)) field(row, key).value = chosen(key); });
      if (chosen('in_group')) group(row).checked = chosen('in_group') === '1';
      if (isChanged(row)) row.classList.remove('has-error');
      pick(row).checked = false;
    });
    refresh();
    closePanel(event);
  }
  panel.querySelector('[data-panel-apply]').addEventListener('click', applyPanel);
  panel.querySelector('[data-panel-close]').addEventListener('click', closePanel);
  panel.addEventListener('click', (event) => { if (event.target === panel) closePanel(event); });

  rows.forEach((row) => {
    pick(row).addEventListener('change', refresh);
    group(row).addEventListener('change', refresh);
    const button = row.querySelector('[data-team-edit]');
    button.addEventListener('click', () => openPanel([row], button));
  });
  bulk.addEventListener('click', () => openPanel(rows.filter((row) => pick(row).checked), bulk));
  q('[data-teams-unmark]').addEventListener('click', (event) => {
    rows.forEach((row) => { pick(row).checked = false; });
    refresh();
    window.ZyraForms.returnFocus(all, event);
  });
  all.addEventListener('change', () => {
    rows.forEach((row) => { if (!row.hidden) pick(row).checked = all.checked; });
    refresh();
  });
  search.addEventListener('input', refresh);
  search.addEventListener('keydown', (event) => { if (event.key === 'Enter') event.preventDefault(); });
  filters.forEach((button) => button.addEventListener('click', () => {
    filters.forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
    refresh();
  }));
  window.addEventListener('beforeunload', (event) => {
    if (!save.disabled && !root.dataset.submitting) { event.preventDefault(); event.returnValue = ''; }
  });
  root.addEventListener('submit', () => { root.dataset.submitting = '1'; });
  refresh();
})();
