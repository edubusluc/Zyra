/*
 * Crear enfrentamiento, sobre la pista (match/templates/create_match.html):
 *  - Tipo: un solo juego de opciones que fija el modo (competitivo o amistoso) y el tipo de los campos
 *    originales, que sin JavaScript se ven tal cual. La jornada solo sale en la liga de la competición (LAPI).
 *  - Rival: un equipo del grupo, elegido con buscador en un diálogo que se llena con las opciones del
 *    desplegable, o un nombre escrito a mano (amistosos y sedes neutrales).
 *  - «Jugáis en casa / fuera» cambia los equipos de lado; lugar y hora se proponen según quién es local.
 *  - Abajo de la pista se van leyendo la fecha, la hora y el lugar.
 */
(function () {
  const form = document.querySelector('[data-match-form]');
  if (!form) return;

  const field = (name) => form.querySelector(`[name="${name}"]`);
  const checkedValue = (name) => form.querySelector(`input[name="${name}"]:checked`)?.value || '';
  const typeSelect = field('match_type');
  const rivalSelect = field('rival');
  const rivalName = field('rival_name');
  const place = field('location');
  const startTime = field('start_time');
  const startDate = field('start_date');
  const groupRival = form.querySelector('[data-group-rival]');
  const manualRival = form.querySelector('[data-manual-rival]');
  const placeRow = form.querySelector('[data-place-row]');
  const roundRow = form.querySelector('[data-round-row]');
  const kindRow = form.querySelector('[data-kind-row]');
  const stage = form.querySelector('[data-match-stage]');
  const swap = stage.querySelector('[data-swap]');
  const opener = stage.querySelector('[data-rival-open]');
  const picker = document.querySelector('[data-rival-picker]');
  // Tipos que siempre se juegan en sede neutral (Play Off de la SNP): sin local ni visitante y con rival escrito.
  const neutralTypes = (form.dataset.neutralTypes || '').split(',').filter(Boolean);

  const isFriendly = () => checkedValue('mode') === 'amistoso';
  const isNeutral = () => !isFriendly() && neutralTypes.includes(typeSelect.value);
  const isManual = () => isFriendly() || isNeutral();
  const isAway = () => !isNeutral() && checkedValue('own_side') === 'visiting';
  const chosenRival = () => (rivalSelect.value ? rivalSelect.options[rivalSelect.selectedIndex] : null);

  // Lugar y hora por defecto: los del equipo propio si juega en casa y, fuera, el lugar del rival y la hora en
  // blanco. En sede neutral se escriben a mano. Lo que ya ha escrito la persona no se pisa.
  let placeEdited = place.value !== '' && place.value !== form.dataset.ownLocation;
  let timeEdited = startTime.value !== '' && startTime.value !== form.dataset.ownTime;
  function defaultPlace() {
    if (isNeutral()) return '';
    if (!isAway()) return form.dataset.ownLocation;
    return (!isManual() && chosenRival()?.dataset.location) || '';
  }
  place.addEventListener('input', () => { placeEdited = true; });
  startTime.addEventListener('input', () => { timeEdited = true; });

  // El equipo local va a la izquierda
  function syncSides() {
    const away = isAway();
    const mid = stage.querySelector('[data-side-mid]');
    const own = stage.querySelector('[data-side-own]');
    const rival = stage.querySelector('[data-side-rival]');
    const first = away ? rival : own;
    if (mid.previousElementSibling !== first) {
      mid.before(first);
      mid.after(away ? own : rival);
    }
    [first, away ? own : rival].forEach((side, i) => {
      const label = i ? gettext('Visitante') : gettext('Local');
      side.querySelector('[data-side-label]').textContent = isNeutral() ? '' : label;
    });
    swap.hidden = isNeutral();
    swap.querySelector('[data-swap-text]').textContent = away ? gettext('Jugáis fuera') : gettext('Jugáis en casa');
  }
  function syncRival() {
    const option = chosenRival();
    const name = opener.querySelector('[data-rival-name]');
    name.textContent = option ? option.textContent.trim() : name.dataset.empty;
    name.classList.toggle('is-empty', !option);
    const crest = opener.querySelector('[data-rival-crest]');
    crest.classList.toggle('is-new', !option);
    if (option) crest.replaceChildren(window.ZyraCrest.crest(name.textContent, option.dataset.photo));
    else crest.replaceChildren(document.querySelector('.z-rival-picker .is-new svg').cloneNode(true));
    const typed = rivalName.value.trim();
    stage.querySelector('[data-typed-crest]').replaceChildren(window.ZyraCrest.crest(typed || '?', ''));
  }
  function setLive(attr, text) {
    const el = stage.querySelector(`[data-live-${attr}]`);
    el.classList.toggle('is-empty', !text);
    el.querySelector('span').textContent = text || el.dataset.empty;
  }
  function syncLive() {
    const iso = /^\d{4}-\d{2}-\d{2}$/.test(startDate.value) ? new Date(startDate.value + 'T12:00:00') : null;
    const day = iso ? iso.toLocaleDateString(document.documentElement.lang || 'es', { weekday: 'long', day: 'numeric', month: 'long' }) : '';
    setLive('when', day && [day[0].toUpperCase() + day.slice(1), startTime.value].filter(Boolean).join(' · '));
    setLive('where', place.value.trim());
  }
  function sync() {
    const manual = isManual();
    manualRival.hidden = !manual;
    opener.hidden = manual;
    rivalSelect.disabled = manual; // un desplegable que no se ve no debe enviarse
    // Amistoso en casa: no se pregunta el lugar (es el del equipo propio).
    placeRow.hidden = isFriendly() && !isAway();
    if (roundRow) roundRow.hidden = isFriendly() || typeSelect.value !== roundRow.dataset.leagueType;
    if (!placeEdited) place.value = defaultPlace();
    if (!timeEdited) startTime.value = isNeutral() || isAway() ? '' : form.dataset.ownTime;
    syncSides();
    syncRival();
    syncLive();
  }

  const kind = isFriendly() ? 'amistoso' : typeSelect.value;
  kindRow.querySelectorAll('input[name="kind"]').forEach((radio) => {
    radio.checked = radio.value === kind;
    radio.addEventListener('change', () => {
      const friendly = radio.value === 'amistoso';
      form.querySelector(`input[name="mode"][value="${friendly ? 'amistoso' : 'competitivo'}"]`).checked = true;
      if (!friendly) typeSelect.value = radio.value;
    });
  });
  kindRow.hidden = false;
  form.querySelector('[data-kind-legacy]').hidden = true;
  form.querySelector('[data-own-side-row]').hidden = true;
  groupRival.hidden = true;
  stage.querySelector('[data-live]').hidden = false;
  form.addEventListener('input', sync);
  form.addEventListener('change', sync);
  sync();

  swap.addEventListener('click', () => {
    const side = form.querySelector(`input[name="own_side"][value="${isAway() ? 'local' : 'visiting'}"]`);
    side.checked = true;
    side.dispatchEvent(new Event('change', { bubbles: true }));
    const court = swap.closest('.z-fp-vs');
    court.classList.remove('is-swapped');
    court.getBoundingClientRect(); // reinicia la animación
    court.classList.add('is-swapped');
  });

  // Diálogo para elegir rival: un botón por cada opción del desplegable
  const search = picker.querySelector('[data-picker-search]');
  function closePicker(event) {
    picker.close();
    window.ZyraForms.returnFocus(opener, event);
  }
  const plain = (text) => text.normalize('NFD').replaceAll(/\p{M}/gu, '').toLowerCase();
  const buttons = Array.from(rivalSelect.options).filter((option) => option.value).map((option) => {
    const button = document.createElement('button');
    const crest = document.createElement('span');
    const name = option.textContent.trim();
    button.type = 'button';
    button.dataset.search = plain(name);
    crest.className = 'z-fp-crest';
    crest.setAttribute('aria-hidden', 'true');
    crest.append(window.ZyraCrest.crest(name, option.dataset.photo));
    button.append(crest, name);
    button.addEventListener('click', (event) => {
      rivalSelect.value = option.value;
      closePicker(event);
      rivalSelect.dispatchEvent(new Event('change', { bubbles: true }));
    });
    return button;
  });
  picker.querySelector('[data-picker-grid]').prepend(...buttons);
  function filter() {
    buttons.forEach((button) => { button.hidden = !button.dataset.search.includes(plain(search.value.trim())); });
  }
  search.addEventListener('input', filter);
  picker.tabIndex = -1;
  opener.addEventListener('click', (event) => {
    search.value = '';
    filter();
    picker.showModal();
    // Con el ratón o el dedo el foco va al propio panel: Safari marcaba en lima la primera opción como si estuviera elegida.
    if (event.detail > 0) picker.focus();
  });
  picker.querySelector('[data-picker-close]').addEventListener('click', closePicker);
  picker.addEventListener('click', (event) => { if (event.target === picker) closePicker(event); });

  // Sin rival no se envía: el aviso sale bajo la pista. El resto lo comprueban js/date-picker.js y el servidor.
  form.addEventListener('submit', (event) => {
    const control = isManual() ? rivalName : opener;
    if (event.submitter?.name === 'rival_link' || (isManual() ? rivalName.value.trim() : rivalSelect.value)) return;
    event.preventDefault();
    window.ZyraForms.setError(control, isManual() ? gettext('Escribe el nombre del rival.') : gettext('Elige el rival.'));
    window.ZyraForms.focusControl(control);
  });

  // Aviso de coincidencia del rival: se abre solo al volver del servidor.
  const matchModal = document.getElementById('rivalMatchModal');
  if (matchModal && window.bootstrap) window.bootstrap.Modal.getOrCreateInstance(matchModal).show();
})();
