/*
 * Alineación de parejas ([data-lineup]): se toca a un convocado y ocupa el hueco marcado; tocar un puesto ocupado lo
 * vacía. Con data-lineup-ordered (SNP) cada pareja completa dice qué partido juega y cuánto vale, por la suma de
 * puntos, y al completarse su tarjeta se desliza hasta su puesto. Una pareja con resultado (data-result) no se toca y conserva su número de partido. Solo se puede guardar con
 * todas las parejas completas. En las competiciones sin puntos (LAPI) se guardan en el orden de la pantalla.
 */
(function () {
  const form = document.querySelector('[data-lineup]');
  if (!form) return;
  const ordered = form.hasAttribute('data-lineup-ordered');
  const values = form.dataset.points.split(',').map(Number);
  const required = Number(form.dataset.requiredPairs);
  const pairsBox = form.querySelector('[data-lineup-pairs]');
  const pool = form.querySelector('[data-lineup-pool]');
  const list = form.querySelector('[data-lineup-players]');
  const search = form.querySelector('[data-lineup-search]');
  const empty = form.querySelector('[data-lineup-empty]');
  const save = form.querySelector('[data-lineup-save]');
  const saveLabel = save.textContent;
  const status = document.querySelector('[data-lineup-status]');
  const say = (text, vars) => { status.textContent = interpolate(text, vars, true); };
  const normalize = (text) => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
  // Puntos SNP enteros con el separador de miles del idioma, igual que en el resto de Zyra («68 500»).
  const separator = typeof get_format === 'function' ? get_format('THOUSAND_SEPARATOR') : ' ';
  const thousands = (n) => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, separator);

  const buttons = Array.from(list.querySelectorAll('[data-player]'));
  if (ordered) {
    buttons.sort((a, b) => Number(b.dataset.points) - Number(a.dataset.points));
    list.append(...buttons);
  }
  const players = new Map(buttons.map((button) => [button.dataset.player, button]));

  // Las parejas que se pueden rellenar; las que sobran con una convocatoria corta ya vienen como «no presentada».
  const pairs = Array.from(pairsBox.querySelectorAll('[data-slot]')).slice(0, required).map((box, index) => ({
    box,
    index,
    game: box.dataset.gameId || null,
    result: box.dataset.result || '',
    ids: [box.dataset.player1, box.dataset.player2].map((id) => (players.has(id) ? id : null)),
  }));
  const isFull = (pair) => Boolean(pair.ids[0] && pair.ids[1]);
  const total = (pair) => pair.ids.reduce((sum, id) => sum + Number(players.get(id).dataset.points), 0);
  // Hueco marcado: { pair, side } o null con todo completo
  function firstFree() {
    const pair = shown.find((item) => !item.result && !isFull(item));
    return pair ? { pair, side: pair.ids[0] ? 1 : 0 } : null;
  }
  // Orden de las tarjetas en pantalla: cambia al completar una pareja, no al vaciar un puesto (se rellena donde estaba).
  let shown = [...pairs];
  const numberOf = (pair) => shown.indexOf(pair) + 1;
  let target = firstFree();

  // Número de partido (desde 0) de cada pareja completa: las que tienen resultado conservan el suyo.
  function positions() {
    const place = new Map();
    pairs.filter((pair) => pair.result).forEach((pair) => place.set(pair, pair.index));
    const free = pairs.map((pair) => pair.index).filter((index) => !pairs[index].result);
    const rest = pairs.filter((pair) => !pair.result && isFull(pair));
    if (ordered) rest.sort((a, b) => total(b) - total(a));
    rest.forEach((pair, i) => place.set(pair, ordered ? free[i] : pair.index));
    return place;
  }

  // --- Pintado ---------------------------------------------------------------------------
  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }
  function icon(name) {
    const node = element('i', 'fa-solid ' + name);
    node.setAttribute('aria-hidden', 'true');
    return node;
  }
  function paintSlot(pair, side) {
    const id = pair.ids[side];
    const player = id && players.get(id);
    const slot = element(pair.result ? 'span' : 'button', 'z-ln-slot');
    if (player) {
      const text = element('span');
      text.append(element('strong', '', player.dataset.short));
      if (ordered) text.append(element('b', 'z-ln-points', thousands(player.dataset.points)));
      slot.append(player.querySelector('.z-avatar').cloneNode(true), text);
    }
    if (pair.result) return slot;
    slot.type = 'button';
    const vars = { pair: numberOf(pair), player: player ? player.dataset.short : side + 1 };
    if (player) {
      slot.append(icon('fa-xmark'));
      slot.setAttribute('aria-label', interpolate(gettext('Quitar a %(player)s de la pareja %(pair)s'), vars, true));
      slot.addEventListener('click', (event) => clear(pair, side, event));
      return slot;
    }
    const marked = Boolean(target && target.pair === pair && target.side === side);
    slot.classList.add('is-free');
    slot.classList.toggle('is-target', marked);
    slot.setAttribute('aria-pressed', String(marked));
    slot.setAttribute('aria-label', interpolate(gettext('Pareja %(pair)s, jugador %(player)s: elegir este hueco'), vars, true));
    slot.append(icon('fa-plus'), element('span', '', marked ? gettext('Elige jugador') : gettext('Libre')));
    slot.addEventListener('click', (event) => { target = { pair, side }; render(); focusSlot(pair, side, event); });
    return slot;
  }
  function paintPair(pair, place) {
    const top = element('p', 'z-ln-top');
    const placed = ordered && place.has(pair);
    const label = placed ? gettext('Partido %s') : gettext('Pareja %s');
    top.append(element('b', '', interpolate(label, [placed ? place.get(pair) + 1 : numberOf(pair)])));
    if (pair.result) {
      const note = element('span', '', interpolate(gettext('Con resultado %s'), [pair.result]));
      note.prepend(icon('fa-lock'), ' ');
      top.append(note);
    } else if (placed) {
      const points = values[place.get(pair)];
      top.append(element('span', points === Math.max(...values) ? 'is-high' : '', interpolate(ngettext('%s punto', '%s puntos', points), [points])));
      const sum = element('span', 'z-ln-sum', ' SNP');
      sum.prepend(element('b', 'z-ln-points', thousands(total(pair))));
      top.append(sum);
    }
    const slots = element('div', 'z-ln-slots');
    slots.append(paintSlot(pair, 0), paintSlot(pair, 1));
    pair.box.replaceChildren(pair.box.querySelector('legend'), top, slots);
    pair.box.classList.toggle('is-full', isFull(pair));
    pair.box.classList.toggle('is-locked', Boolean(pair.result));
  }
  function paintPool() {
    const used = new Set(pairs.flatMap((pair) => pair.ids));
    const text = normalize(search.value);
    const free = buttons.filter((button) => !used.has(button.dataset.player));
    buttons.forEach((button) => {
      button.hidden = used.has(button.dataset.player) || !normalize(button.dataset.name).includes(text);
      button.disabled = !target;
    });
    form.querySelector('[data-lineup-left]').textContent = free.length;
    empty.hidden = buttons.some((button) => !button.hidden);
    empty.textContent = free.length ? gettext('Ningún jugador coincide con la búsqueda.') : gettext('Todos están en una pareja.');
  }
  function render() {
    const place = positions();
    const full = pairs.filter(isFull);
    const complete = full.length === pairs.length;
    pairs.forEach((pair) => paintPair(pair, place));
    paintPool();
    form.classList.toggle('is-complete', complete);
    save.disabled = !complete;
    save.textContent = complete ? saveLabel : interpolate(gettext('%s de %s parejas'), [full.length, pairs.length]);
    form.querySelector('[data-lineup-output]').value = JSON.stringify(
      [...full].sort((a, b) => place.get(a) - place.get(b)).map((pair) => ({ gameId: pair.game, player1Id: pair.ids[0], player2Id: pair.ids[1] })),
    );
  }

  // Las completas, en el orden en que se juegan; detrás, las que faltan. Las tarjetas que cambian de sitio se deslizan
  // desde donde estaban. ``settled`` se llama con todo ya colocado, antes de empezar a moverlas.
  function arrange(settled) {
    const tops = new Map(pairs.map((pair) => [pair, pair.box.getBoundingClientRect().top]));
    pairs.forEach((pair) => pair.box.getAnimations().forEach((animation) => animation.cancel()));
    const place = positions();
    const rank = (pair) => (place.has(pair) ? place.get(pair) : pairs.length);
    shown = [...shown].sort((a, b) => rank(a) - rank(b));
    target = firstFree();
    pairsBox.prepend(...shown.map((pair) => pair.box));
    render();
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const moves = pairs.map((pair) => [pair.box, tops.get(pair) - pair.box.getBoundingClientRect().top]);
    if (settled) settled();
    if (calm) return;
    moves.filter(([, distance]) => distance).forEach(([box, distance]) => {
      // La que sube pasa por encima de las que bajan
      box.animate([
        { transform: `translateY(${distance}px)`, zIndex: distance > 0 ? 2 : 1 },
        { transform: 'none', zIndex: distance > 0 ? 2 : 1 },
      ], { duration: 550, easing: 'cubic-bezier(.3, .7, .2, 1)' });
    });
  }

  // --- Elegir y quitar -------------------------------------------------------------------
  function focusSlot(pair, side, event) {
    window.ZyraForms.returnFocus(pair.box.querySelectorAll('.z-ln-slot')[side], event);
  }
  // En móvil los convocados van fijos abajo: el hueco marcado queda siempre a la vista por encima.
  function showTarget() {
    const slot = pairsBox.querySelector('.is-target');
    if (!slot) return;
    const box = slot.getBoundingClientRect();
    const floor = getComputedStyle(pool).position === 'fixed' ? pool.getBoundingClientRect().top : window.innerHeight - 100;
    if (box.bottom <= floor - 10 && box.top >= 90) return;
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.scrollBy({ top: box.bottom - floor + 80, behavior: calm ? 'auto' : 'smooth' });
  }
  function clear(pair, side, event) {
    const name = players.get(pair.ids[side]).dataset.short;
    pair.ids[side] = null;
    target = { pair, side };
    render();
    focusSlot(pair, side, event);
    say(gettext('%(player)s vuelve a los convocados'), { player: name });
  }
  function choose(button, event) {
    if (!target) return;
    const visible = buttons.filter((other) => !other.hidden);
    const next = visible[visible.indexOf(button) + 1] || visible[visible.indexOf(button) - 1];
    const { pair, side } = target;
    pair.ids[side] = button.dataset.player;
    target = isFull(pair) ? firstFree() : { pair, side: 1 - side };
    search.value = '';
    if (isFull(pair) && ordered) arrange(showTarget);
    else { render(); showTarget(); }
    say(gettext('%(player)s, pareja %(pair)s'), { player: button.dataset.short, pair: numberOf(pair) });
    window.ZyraForms.returnFocus(target && next ? next : save, event);
  }
  buttons.forEach((button) => button.addEventListener('click', (event) => choose(button, event)));
  search.addEventListener('input', paintPool);
  search.addEventListener('keydown', (event) => { if (event.key === 'Enter') event.preventDefault(); });

  // --- Alineación sugerida ---------------------------------------------------------------
  // Pide al servidor las alineaciones recomendadas (A y, si la hay, B) y rellena las parejas; luego se pueden cambiar.
  const suggest = document.querySelector('[data-suggest]');
  const info = document.querySelector('[data-suggest-info]');
  const suggestLabel = suggest.querySelector('span');
  const firstLabel = suggestLabel.textContent;
  let lineups = null;
  let shownLineup = -1;

  // Las parejas con resultado se respetan: las sugeridas que no comparten jugador con ellas van tal cual y con los
  // jugadores que quedan sueltos se completan las demás.
  function fill(suggested) {
    const locked = new Set(pairs.filter((pair) => pair.result).flatMap((pair) => pair.ids));
    const whole = suggested.filter((ids) => !ids.some((id) => locked.has(id)));
    const spare = suggested.filter((ids) => !whole.includes(ids)).flat().filter((id) => !locked.has(id));
    const used = new Set([...locked, ...whole.flat(), ...spare]);
    spare.push(...buttons.map((button) => button.dataset.player).filter((id) => !used.has(id)));
    pairs.filter((pair) => !pair.result).forEach((pair) => {
      const ids = whole.shift() || spare.splice(0, 2);
      pair.ids = [ids[0] || null, ids[1] || null];
    });
    target = firstFree();
  }
  // Una línea con el dato clave; el porqué, plegado.
  function explain(lineup) {
    const number = (n) => Number(n).toLocaleString(document.documentElement.lang || undefined, { maximumFractionDigits: 1 });
    const gain = lineup.gain > 0 ? interpolate(gettext(' (%(gain)s más que un reparto medio)'), { gain: number(lineup.gain) }, true) : '';
    const text = lineup.history < 5
      ? gettext('%(title)s: %(exp)s de %(total)s puntos esperados%(gain)s, con poca información (%(n)s enfrentamientos de historial). ')
      : gettext('%(title)s: %(exp)s de %(total)s puntos esperados%(gain)s (según %(n)s enfrentamientos de historial). ');
    info.textContent = interpolate(text, { title: lineup.title, exp: number(lineup.expected), total: lineup.total, gain, n: lineup.history }, true);
    const why = element('details', 'z-suggest-why');
    why.append(element('summary', '', gettext('Ver por qué')), element('span', '',
      interpolate(gettext('%(explanation)s Puedes cambiar cualquier pareja antes de guardar.'), { explanation: lineup.explanation }, true)));
    info.append(why);
  }
  function applyNext() {
    shownLineup = (shownLineup + 1) % lineups.length;
    fill(lineups[shownLineup].pairs.map((ids) => ids.map(String)));
    arrange();
    explain(lineups[shownLineup]);
    suggestLabel.textContent = lineups.length > 1 && shownLineup === 0 ? suggest.dataset.alternative : firstLabel;
  }
  async function loadLineups() {
    const response = await fetch(form.dataset.suggestUrl, { headers: { 'X-Requested-With': 'XMLHttpRequest' } });
    const data = await response.json();
    if (!response.ok || !data.lineups) throw new Error(data.error || '');
    return data.lineups;
  }
  suggest.addEventListener('click', async () => {
    if (lineups) { applyNext(); return; }
    suggest.disabled = true;
    info.textContent = gettext('Calculando la mejor alineación…');
    try {
      lineups = await loadLineups();
      applyNext();
    } catch (error) {
      info.textContent = (error instanceof SyntaxError || error instanceof TypeError ? '' : error.message)
        || gettext('No se ha podido calcular la alineación. Inténtalo de nuevo.');
    } finally {
      suggest.disabled = false;
    }
  });

  arrange();
})();
