/*
 * Poner advertencia ([data-penalty-form]): el detalle sale al elegir el motivo (obligatorio con «Otro»), los
 * jugadores se buscan y filtran, y el botón dice a cuántos se advierte. Lo marcado sigue marcado aunque el
 * filtro lo oculte. Los mensajes de lo que falta los pinta form-errors.js bajo cada campo.
 */
(function () {
  const form = document.querySelector('[data-penalty-form]');
  if (!form) return;
  const normalize = (text) => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
  const detail = form.querySelector('[data-penalty-detail]');
  const reason = form.querySelector('[name="reason"]');
  const optional = form.querySelector('[data-penalty-optional]');
  const search = form.querySelector('[data-penalty-search]');
  const filters = Array.from(form.querySelectorAll('[data-penalty-filter]'));
  const picks = Array.from(form.querySelectorAll('.z-pn-pick'));
  const boxOf = (pick) => pick.querySelector('input');
  const submit = form.querySelector('[data-penalty-submit]');

  function syncKind() {
    const kind = form.querySelector('[name="kind"]:checked');
    detail.hidden = !kind;
    if (!kind) return;
    reason.required = kind.value === 'other';
    optional.hidden = reason.required;
    reason.placeholder = kind.value === 'late' ? reason.dataset.lateExample : '';
  }

  // Sin nadie marcado, el aviso se cuelga del primer jugador a la vista (o del buscador si no hay ninguno).
  function syncPicked() {
    const picked = picks.filter((pick) => boxOf(pick).checked).length;
    submit.textContent = picked
      ? interpolate(ngettext('Advertir a %s jugador', 'Advertir a %s jugadores', picked), [picked])
      : gettext('Advertir');
    const first = picks.find((pick) => !pick.hidden);
    const holder = first ? boxOf(first) : search;
    picks.map(boxOf).concat(search).forEach((field) => {
      field.setCustomValidity(!picked && field === holder ? form.dataset.needPlayer : '');
    });
  }

  // Al buscar se mira en toda la plantilla, no solo en el filtro elegido.
  function refresh() {
    const text = normalize(search.value);
    const filter = filters.find((button) => button.getAttribute('aria-pressed') === 'true').dataset.penaltyFilter;
    picks.forEach((pick) => {
      const inFilter = !filter || (filter === 'called' ? 'called' in pick.dataset : pick.dataset.position === filter);
      pick.hidden = text ? !normalize(pick.dataset.name).includes(text) : !inFilter;
    });
    form.querySelector('[data-penalty-empty]').hidden = !picks.length || picks.some((pick) => !pick.hidden);
    syncPicked();
  }

  form.querySelectorAll('[name="kind"]').forEach((radio) => radio.addEventListener('change', syncKind));
  picks.forEach((pick) => boxOf(pick).addEventListener('change', syncPicked));
  search.addEventListener('input', refresh);
  search.addEventListener('keydown', (event) => { if (event.key === 'Enter') event.preventDefault(); });
  filters.forEach((button) => button.addEventListener('click', () => {
    filters.forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
    refresh();
  }));
  syncKind();
  refresh();
})();
