// Partidos de Amigos: apuntar o cambiar uno (friends_note.html) y proponer otro resultado (friends_propose.html, solo las casillas).
// Los jugadores se eligen sobre la pista: se toca un puesto y se busca entre mi equipo y mis amigos o se escribe un nombre. A la derecha
// se ve cómo quedará y quién lo tiene que aceptar. Lo elegido viaja en los campos person_N y name_N, que sin JavaScript se escriben.
(function () {
  const resultForm = document.querySelector('[data-friend-result]');
  if (resultForm) globalThis.ZyraSetBoxes(resultForm, () => {});
  const form = document.querySelector('[data-friend-match]');
  if (!form) return;

  const MAX_SHOWN = 5;
  const { people, names, seats: placed, me } = JSON.parse(document.getElementById('friend-choices').textContent);
  const labels = { 1: gettext('Tú'), 2: gettext('Tu pareja'), 3: gettext('Rival 1'), 4: gettext('Rival 2') };
  const show = (name) => form.querySelector(`[data-preview="${name}"]`);
  const normalize = (text) => text.normalize('NFD').replaceAll(/\p{M}/gu, '').toLowerCase().trim();
  const fields = Object.fromEntries([2, 3, 4].map((slot) => [slot, { id: form.elements[`person_${slot}`], name: form.elements[`name_${slot}`] }]));
  const seats = { 1: { ...me, me: true } };
  let active = 0;
  let sets = [];
  let saved = ''; // día y resultado al abrir la página: si cambian, quien ya lo aceptó tiene que aceptarlo otra vez

  function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function icon(name) {
    const el = element('i', name);
    el.setAttribute('aria-hidden', 'true');
    return el;
  }

  // Como el filtro crest_initials: la inicial de las dos primeras palabras o las dos primeras letras.
  function initials(name) {
    const words = name.replaceAll('-', ' ').split(/\s+/).filter((word) => /^[\p{L}\p{N}]/u.test(word));
    return (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || '').slice(0, 2)).toUpperCase();
  }

  function face(person) {
    if (person?.photo) {
      const img = element('img', 'z-avatar z-fr-face');
      img.src = person.photo;
      img.alt = '';
      return img;
    }
    const el = element('span', `z-avatar z-avatar--initials z-fr-face${person?.me ? ' is-me' : ''}${person ? '' : ' is-empty'}`, person ? initials(person.name) : '');
    if (!person) el.append(icon('fa-solid fa-plus'));
    el.setAttribute('aria-hidden', 'true');
    return el;
  }

  /* ---- La pista ---- */
  const holder = form.querySelector('[data-player-names]');
  const court = element('div', 'z-fr-court');
  court.innerHTML = `<svg viewBox="0 0 640 420" preserveAspectRatio="none" aria-hidden="true"><polygon points="155,34 485,34 600,386 40,386"/><path d="M137 74.5H503M58 320.5H582M320 74.5V320.5"/><path class="is-net" d="M88 165H552"/></svg>`;
  const buttons = Object.fromEntries([1, 2, 3, 4].map((slot) => {
    const button = element(slot === 1 ? 'span' : 'button', `z-fr-seat is-${slot}`);
    if (slot > 1) {
      button.type = 'button';
      button.addEventListener('click', () => choose(slot, true));
    }
    court.append(button);
    return [slot, button];
  }));
  const finder = element('div', 'z-fr-finder');
  const line = element('div', 'z-fp-line');
  const input = element('input');
  input.type = 'text';
  input.maxLength = 100;
  input.autocomplete = 'off';
  input.placeholder = gettext('Busca o escribe un nombre');
  input.setAttribute('aria-label', input.placeholder);
  line.append(icon('fa-solid fa-magnifying-glass'), input);
  const list = element('ul', 'z-fr-people');
  finder.append(line, list);
  holder.after(court, finder);
  holder.hidden = true;

  function paintSeats() {
    Object.entries(buttons).forEach(([slot, button]) => {
      const person = seats[slot];
      const isFixed = slot === '1' || person?.locked;
      button.replaceChildren(face(person), element('b', '', slot === '1' ? labels[1] : person?.name || gettext('Elegir')));
      if (slot === '1') return;
      button.disabled = Boolean(isFixed);
      button.setAttribute('aria-pressed', String(Number(slot) === active));
      button.setAttribute('aria-label', `${labels[slot]}: ${person?.name || gettext('Elegir')}`);
    });
    finder.hidden = !active;
  }

  function choose(slot, focus) {
    active = slot;
    input.value = '';
    paintSeats();
    paintList();
    if (focus) input.focus();
  }

  function sit(person) {
    seats[active] = person;
    fields[active].id.value = person?.id || '';
    fields[active].name.value = person && !person.id ? person.name : '';
    const next = [2, 3, 4].find((slot) => !seats[slot]);
    const keepFocus = finder.contains(document.activeElement);
    choose(person ? next || 0 : active, keepFocus && (!person || Boolean(next)));
    paintPreview();
  }

  function option(text, detail, sign, onPick, person) {
    const item = element('li');
    const button = element('button', 'z-fr-pick');
    button.type = 'button';
    const words = element('span');
    words.append(element('strong', '', text), element('small', '', detail));
    if (person) button.append(face(person));
    button.append(words, icon(sign));
    button.addEventListener('click', onPick);
    item.append(button);
    return item;
  }

  // Primero quien tiene cuenta (con quien más se ha jugado, delante); después, nombres ya escritos otras veces y el que se escribe.
  function paintList() {
    const query = normalize(input.value);
    const words = query.split(/\s+/).filter(Boolean);
    const others = [2, 3, 4].filter((slot) => slot !== active).map((slot) => seats[slot]).filter(Boolean);
    const takenIds = new Set(others.map((person) => person.id).filter(Boolean));
    const takenNames = new Set(others.map((person) => normalize(person.name)));
    const fits = (name) => words.every((word) => normalize(name).includes(word));
    const accounts = people.filter((person) => !takenIds.has(person.id) && !takenNames.has(normalize(person.name)) && fits(person.name));
    const written = names.filter((name) => fits(name) && !takenNames.has(normalize(name)) && normalize(name) !== query);
    const rows = [];
    if (active && seats[active] && !query) rows.push(option(interpolate(gettext('Quitar a %s'), [seats[active].name]), labels[active], 'fa-solid fa-xmark', () => sit(null)));
    accounts.slice(0, MAX_SHOWN).forEach((person) => rows.push(option(person.name, person.friend ? gettext('Amigos') : person.team, 'fa-solid fa-plus', () => sit({ ...person }), person)));
    written.slice(0, MAX_SHOWN - Math.min(accounts.length, MAX_SHOWN)).forEach((name) => rows.push(option(name, gettext('Sin cuenta'), 'fa-solid fa-plus', () => sit({ name }), { name })));
    if (query) rows.push(option(interpolate(gettext('Poner «%s»'), [input.value.trim()]), gettext('Sin cuenta'), 'fa-solid fa-plus', () => sit({ name: input.value.trim() })));
    list.replaceChildren(...rows);
  }

  input.addEventListener('input', paintList);
  input.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    if (input.value.trim()) list.querySelector('button')?.click();
  });

  /* ---- Cómo quedará ---- */
  const dayFormat = new Intl.DateTimeFormat(document.documentElement.lang || 'es', { weekday: 'long', day: 'numeric', month: 'long' });

  function paintWhen() {
    const day = form.elements.played_on.value;
    const text = day ? dayFormat.format(new Date(`${day}T12:00:00`)).replace(',', '') : '';
    show('day').textContent = text.charAt(0).toUpperCase() + text.slice(1);
    show('where').textContent = [form.elements.start_time.value, form.elements.place.value.trim()].filter(Boolean).join(' · ');
  }

  const state = () => JSON.stringify([form.elements.played_on.value, sets]);

  function paintPreview() {
    show('board').replaceChildren(...[[1, 2], [3, 4]].map((pair, side) => {
      const row = element('div', 'z-fr-side');
      const players = element('ul');
      players.append(...pair.map((slot) => {
        const item = element('li', seats[slot] ? '' : 'is-empty');
        const text = element('span');
        text.append(element('strong', '', slot === 1 ? labels[1] : seats[slot]?.name || labels[slot]));
        item.append(face(seats[slot]), text);
        return item;
      }));
      const games = element('p', 'z-fr-games');
      globalThis.ZyraSetBoxes.paintRow(games, sets, side);
      row.append(players, games);
      return row;
    }));
    const asked = [2, 3, 4].map((slot) => seats[slot]).filter((person) => person?.id && (!person.locked || saved !== state()));
    show('ask').hidden = !asked.length;
    show('ask').querySelector('ul').replaceChildren(...asked.map((person) => {
      const item = element('li');
      item.append(face(person), element('strong', '', person.name));
      return item;
    }));
  }

  /* ---- Lo que grabó mi reloj ese día (lo pinta Rendimiento) ---- */
  const watch = form.querySelector('[data-watch]');

  function paintWatch() {
    if (!watch) return;
    const day = form.elements.played_on.value;
    const options = [...watch.querySelectorAll('[data-watch-day]')];
    const today = options.filter((item) => item.dataset.watchDay === day);
    options.forEach((item) => {
      item.hidden = !today.includes(item);
      if (item.hidden) item.querySelector('input').checked = false;
    });
    watch.hidden = !today.length;
    if (today.length === 1) today[0].querySelector('input').checked = true;
  }
  // Un partido lleva una sola grabación.
  watch?.addEventListener('change', (event) => watch.querySelectorAll('input').forEach((box) => { if (box !== event.target) box.checked = false; }));

  [2, 3, 4].forEach((slot) => {
    const { id, name } = fields[slot];
    if (placed[slot]) seats[slot] = placed[slot];
    else if (name.value.trim()) seats[slot] = { name: name.value.trim() };
    else id.value = '';
  });
  // El calendario avisa con «change»; lo que se escribe, con «input».
  ['input', 'change'].forEach((type) => form.addEventListener(type, paintWhen));
  form.elements.played_on.addEventListener('change', () => { paintWatch(); paintPreview(); });
  choose([2, 3, 4].find((slot) => !seats[slot]) || 0, false);
  paintWhen();
  paintWatch();
  globalThis.ZyraSetBoxes(form, (played) => {
    sets = played;
    saved = saved || state();
    paintPreview();
  });
})();
