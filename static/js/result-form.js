// Formularios de resultados: «Poner resultados» (todos los partidos) y el de un solo partido.
// Cada partido es una fila [data-result] (match/templates/includes/result_row.html) y se valida en directo con
// las mismas reglas que match/scoring.py. El marcador, el reparto con parejas no presentadas (match/pair_no_show.py)
// y el botón de cerrar el acta salen del estado de las filas.
(function () {
  const form = document.querySelector('[data-results-form]');
  if (!form) return;

  /* ---- Reglas de un partido ---- */
  const VALID = ['6-0', '6-1', '6-2', '6-3', '6-4', '7-5', '7-6'];
  const validSet = (a, b) => VALID.includes(`${Math.max(a, b)}-${Math.min(a, b)}`);
  function validTieBreak(a, b) {
    const high = Math.max(a, b);
    const gap = Math.abs(a - b);
    return high === 10 ? gap >= 2 : high > 10 && gap === 2;
  }
  const isEmpty = (set) => set[0] === null && set[1] === null;
  const isHalf = (set) => set[0] === null || set[1] === null;
  const winnerOfSet = ([a, b]) => (a > b ? 0 : 1);

  const missing = (i) => ({ pending: true, text: interpolate(gettext('Falta el set %(n)s'), { n: i + 1 }, true) });
  const wrong = (sets, i) => ({
    bad: i, text: interpolate(gettext('Set %(n)s: %(score)s no es un resultado válido'), { n: i + 1, score: sets[i].join('-') }, true),
  });
  const wins = (team, score) => (score
    ? interpolate(gettext('Queda %(score)s. Gana %(team)s'), { score: score, team: team }, true)
    : interpolate(gettext('Gana %(team)s'), { team: team }, true));

  // Sets de un partido acabado por lesión: el primero sin terminar bien antes del último, o null si están bien.
  function firstProblem(sets, last) {
    for (let i = 0; i <= last; i += 1) {
      if (isHalf(sets[i])) return missing(i);
      if (i < last && !validSet(...sets[i])) return wrong(sets, i);
    }
    return null;
  }

  // Lesión sin pareja (reglas sin injury_completes): gana quien iba ganando (scoring.validate_retired_result).
  function judgeRetired(sets, last, names) {
    if (last < 0) return { pending: true, text: gettext('Pon los juegos que se jugaron') };
    const problem = firstProblem(sets, last);
    if (problem) return problem;
    const played = sets.slice(0, last + 1);
    const count = (side) => played.filter((s) => s[side] > s[1 - side]).length;
    const games = (side) => played.reduce((sum, s) => sum + s[side], 0);
    const lead = count(0) - count(1) || games(0) - games(1);
    if (!lead) return { pending: true, text: gettext('No se puede saber quién iba ganando: el resultado está empatado.') };
    const winner = lead > 0 ? 0 : 1;
    return { winner: winner, text: wins(names[winner]) };
  }

  // Lesión: la pareja sana gana y se completan sus juegos (scoring.complete_retired_result).
  function judgeInjured(sets, last, injured, names) {
    const problem = firstProblem(sets, last);
    if (problem) return problem;
    const healthy = 1 - injured;
    const played = sets.slice(0, last + 1).map((s) => [s[injured], s[healthy]]); // (lesionada, sana)
    const open = played.at(-1);
    if (open && !validSet(...open)) {
      const target = open[0] >= 5 ? 7 : 6;
      if (open[1] > target || open[0] > 6) return wrong(sets, last);
      open[1] = target;
    }
    if (played.filter(([hurt, fit]) => hurt > fit).length >= 2) {
      return { bad: last, text: gettext('El partido ya estaba decidido: no puede acabar por lesión.') };
    }
    while (played.filter(([hurt, fit]) => fit > hurt).length < 2) played.push([0, 6]);
    const score = played.map(([hurt, fit]) => (injured === 0 ? `${hurt}-${fit}` : `${fit}-${hurt}`)).join(' / ');
    return { winner: healthy, text: wins(names[healthy], score) };
  }

  function judgePlayed(sets, names) {
    const complete = sets.map((s) => !isHalf(s));
    const badSet = [0, 1].find((i) => complete[i] && !validSet(...sets[i]));
    const decided = complete[0] && complete[1] && badSet === undefined;
    const split = decided && winnerOfSet(sets[0]) !== winnerOfSet(sets[1]);
    // El set 3 solo se ve con un set para cada pareja; si ya tenía juegos sigue ahí mientras se corrigen los otros dos.
    const third = split || (!decided && !isEmpty(sets[2]));
    if (badSet !== undefined) return { ...wrong(sets, badSet), third: third };
    if (sets.every(isEmpty)) return { empty: true, text: '', third: false };
    const half = [0, 1].find((i) => !complete[i]);
    if (half !== undefined) return { ...missing(half), third: third };
    if (!split) {
      const winner = winnerOfSet(sets[0]);
      return { winner: winner, text: wins(names[winner]), third: false, decided: true };
    }
    if (!complete[2]) return { ...missing(2), third: true };
    if (!validSet(...sets[2]) && !validTieBreak(...sets[2])) return { ...wrong(sets, 2), third: true };
    const winner = winnerOfSet(sets[2]);
    return { winner: winner, text: wins(names[winner]), third: true };
  }

  /* ---- Una fila por partido ---- */
  const ABSENT_BOTH = 'both';
  const ICONS = { none: 'fa-flag', injury: 'fa-user-injured', absent: 'fa-user-slash' };

  function createRow(card) {
    const inputs = ['1l', '1v', '2l', '2v', '3l', '3v'].map((k) => card.querySelector(`[data-set="${k[0]}"][data-side="${k[1]}"]`));
    const field = (name) => card.querySelector(`[data-incident-field="${name}"]`);
    const own = card.dataset.ownSide === '' ? -1 : Number(card.dataset.ownSide);
    return {
      card: card, inputs: inputs, own: own, state: {},
      points: Number(String(card.dataset.score).replace(',', '.')) || 0,
      status: card.querySelector('[data-result-status]'),
      dialog: card.querySelector('[data-incident-dialog]'),
      retired: field('retired'), injured: field('injured'), absent: field('absent'),
      incidents: Array.from(card.querySelectorAll('[data-incident]')),
      clear: card.querySelector('[data-clear-result]'),
    };
  }

  const live = document.querySelector('[data-live-score]');
  const rows = Array.from(form.querySelectorAll('[data-result]')).map(createRow);
  const names = [form.dataset.local, form.dataset.visiting];
  let tried = false; // tras intentar guardar, lo que falta también se marca en rojo

  const value = (input) => (input.value.trim() === '' ? null : Number.parseInt(input.value, 10));
  const isIncident = (row) => Boolean(row.retired.value || row.absent?.value);

  function judge(row) {
    if (row.absent?.value) {
      const side = row.absent.value === 'own' ? row.own : 1 - row.own;
      const text = row.absent.value === ABSENT_BOTH ? gettext('No se presentó ninguna de las dos')
        : interpolate(gettext('No se presentó %(team)s'), { team: names[side] }, true);
      return { absent: row.absent.value, text: text };
    }
    const sets = [0, 2, 4].map((i) => [value(row.inputs[i]), value(row.inputs[i + 1])]);
    if (!row.retired.value) return judgePlayed(sets, names);
    const last = sets.findLastIndex((s) => !isEmpty(s));
    if ('needsSide' in row.card.dataset && !row.injured.value) return { pending: true, third: true, text: gettext('Indica qué pareja se lesionó.') };
    const result = !row.injured.value || last < 0 ? judgeRetired(sets, last, names)
      : judgeInjured(sets, last, row.injured.value === 'local' ? 0 : 1, names);
    return { ...result, third: true };
  }

  const isDone = (state) => state.winner !== undefined || Boolean(state.absent);
  const isWrong = (state) => state.bad !== undefined || (tried && Boolean(state.pending));

  function paintBoxes(row) {
    const { state, inputs } = row;
    inputs.forEach((input, i) => {
      const set = Math.floor(i / 2);
      const hidden = Boolean(state.absent) || (set === 2 && !state.third);
      if (set === 2 && state.decided) input.value = '';
      input.disabled = hidden;
      input.classList.toggle('is-off', hidden);
      if (state.bad === set || (tried && state.pending && !hidden && input.value === '')) input.setAttribute('aria-invalid', 'true');
      else input.removeAttribute('aria-invalid');
      const pair = [value(inputs[set * 2]), value(inputs[set * 2 + 1])];
      const known = !isHalf(pair) && (validSet(...pair) || (set === 2 && validTieBreak(...pair)));
      const won = known && winnerOfSet(pair) === i % 2;
      input.classList.toggle('is-won', won && i % 2 === row.own);
      input.classList.toggle('is-lost', known && !won);
    });
  }

  function paintIncident(row) {
    let kind = row.retired.value ? 'injury' : 'none';
    if (row.absent?.value) kind = 'absent';
    const label = row.card.querySelector('[data-incident-label]');
    const opener = label.parentElement;
    label.textContent = label.dataset[kind];
    opener.querySelector('i').className = `fa-solid ${ICONS[kind]}`;
    opener.classList.toggle('is-set', kind !== 'none');
    row.incidents.forEach((option) => {
      const same = (option.dataset.absent || '') === (row.absent?.value || '')
        && (option.dataset.injured || '') === row.injured.value
        && ('retired' in option.dataset || 'injured' in option.dataset) === Boolean(row.retired.value);
      option.setAttribute('aria-pressed', String(same));
    });
  }

  function toneOf({ state, own }) {
    if (isWrong(state)) return 'is-bad';
    if (state.absent) return 'is-absent';
    if (!isDone(state)) return '';
    return state.winner === own ? 'is-win' : 'is-done';
  }

  function paint(row) {
    const { state, card } = row;
    paintBoxes(row);
    paintIncident(row);
    card.classList.toggle('is-absent', Boolean(state.absent));
    card.classList.toggle('is-wrong', isWrong(state));
    card.querySelector('[data-third-label]').classList.toggle('is-off', !state.third);
    if (row.status.textContent !== state.text) row.status.textContent = state.text;
    row.status.className = `z-rs-status ${toneOf(row)}`.trim();
    if (row.clear) row.clear.hidden = !isIncident(row) && row.inputs.every((input) => input.value === '');
  }

  function refresh() {
    rows.forEach((row) => { row.state = judge(row); paint(row); });
    form.querySelector('[data-third-head]').classList.toggle('is-off', !rows.some((row) => row.state.third));
    if (live) paintScore();
    paintActions();
  }

  /* ---- Marcador y reparto de puntos ---- */
  // Reparto con parejas no presentadas (SNP, normativa 20.2): puntos de cada lado y la explicación.
  function noShowSplit(own) {
    const rival = 1 - own;
    const points = live.dataset.points.split(',').map(Number);
    const total = points.reduce((a, b) => a + b, 0);
    const score = [0, 0];
    const absentOf = (who) => rows.map((row, i) => i).filter((i) => [who, ABSENT_BOTH].includes(rows[i].state.absent));
    const mine = absentOf('own');
    const theirs = absentOf('rival');
    const addPlayed = () => rows.forEach((row, i) => { if (row.state.winner !== undefined) score[row.state.winner] += points[i]; });
    if (!mine.length && !theirs.length) return null;
    if (mine.length >= 2 || theirs.length >= 2) {
      if (theirs.length < 2) score[rival] = total;
      else if (mine.length < 2) score[own] = total;
      return { score: score, tip: interpolate(gettext('Dos parejas sin presentarse: el equipo pierde el enfrentamiento 0-%(total)s.'), { total: total }, true) };
    }
    if (rows.some((row) => row.state.absent === ABSENT_BOTH)) {
      addPlayed();
      return { score: score, tip: gettext('La misma pareja falta en los dos equipos: ese partido se anula y el resto puntúa normal.') };
    }
    if (mine.length && theirs.length) {
      score[rival] += points[mine[0]];
      score[own] += points[theirs[0]];
      addPlayed();
      return { score: score, tip: gettext('Cada equipo pierde la pareja que no presentó, con sus puntos normales.') };
    }
    const keeper = mine.length ? rival : own;
    score[keeper] += total / 2;
    const played = rows.filter((row) => !row.state.absent);
    played.forEach((row, i) => { if (row.state.winner !== undefined) score[row.state.winner] += i < 2 ? 2 : 1; });
    let tip = interpolate(gettext('Una pareja sin presentarse: %(keeper)s se lleva 6 puntos por ella y los otros cuatro partidos reparten 2, 2, 1 y 1 (los 2 para las parejas con número más bajo).'), { keeper: names[keeper] }, true);
    if (played.length === 4 && played.every((row) => row.state.winner === 1 - keeper)) {
      tip += ' ' + interpolate(gettext('6-6: gana %(team)s por haber ganado los cuatro partidos jugados.'), { team: names[1 - keeper] }, true);
    }
    return { score: score, tip: tip };
  }

  const format = (n) => String(Math.round(n * 10) / 10).replace('.', ',');

  function paintScore() {
    const own = Number(live.dataset.ownSide);
    const split = noShowSplit(own);
    const score = split ? split.score : [0, 0];
    if (!split) rows.forEach((row) => { if (row.state.winner !== undefined) score[row.state.winner] += row.points; });
    ['local', 'visiting'].forEach((side, i) => {
      const el = live.querySelector(`[data-live-${side}]`);
      el.textContent = format(score[i]);
      el.classList.toggle('is-ahead', i === own && score[own] > score[1 - own]);
    });
    live.querySelectorAll('[data-pip]').forEach((pip, i) => {
      const { state } = rows[i];
      if (state.absent) pip.className = 'is-absent';
      else if (isDone(state)) pip.className = state.winner === own ? 'is-win' : 'is-loss';
      else pip.className = '';
    });
    const note = split ? gettext('Reparto previsto')
      : interpolate(gettext('%(n)s de %(total)s partidos con resultado'), { n: rows.filter((row) => isDone(row.state)).length, total: rows.length }, true);
    const noteEl = live.querySelector('[data-live-note]');
    if (noteEl.textContent !== note) noteEl.textContent = note;
    const preview = live.querySelector('[data-noshow-preview]');
    if (!preview) return;
    preview.hidden = !split;
    const tip = preview.querySelector('.z-tip');
    tip.dataset.tip = split ? split.tip : '';
    tip.setAttribute('aria-label', tip.dataset.tip);
  }

  // Cerrar el acta solo con todos los resultados: entonces pasa a ser el botón principal.
  function paintActions() {
    const close = form.querySelector('[data-close-match]');
    if (!close) return;
    const left = rows.filter((row) => !isDone(row.state)).length;
    close.disabled = left > 0;
    const swap = (button, main) => {
      button.classList.toggle('btn-primary', main);
      button.classList.toggle('btn-secondary', !main);
    };
    swap(close, left === 0);
    swap(form.querySelector('[data-save-results]'), left > 0);
    close.querySelector('[data-close-hint]').textContent = left
      ? interpolate(ngettext('Falta %(n)s resultado', 'Faltan %(n)s resultados', left), { n: left }, true) : '';
  }

  /* ---- Escribir los sets ---- */
  // Siguiente casilla libre: local, visitante, el set siguiente y después el primer set del partido siguiente.
  function nextBox(row, i) {
    const inRow = row.inputs.slice(i + 1).find((input) => !input.disabled);
    if (inRow) return inRow;
    const after = rows.slice(rows.indexOf(row) + 1).find((other) => !other.state.absent);
    return after ? after.inputs[0] : null;
  }

  function wireBox(row, input, i) {
    const third = i >= 4;
    let timer = 0;
    const jump = () => { if (document.activeElement === input) nextBox(row, i)?.focus(); };
    input.addEventListener('focus', () => input.select());
    input.addEventListener('input', () => {
      input.value = input.value.replace(/\D/g, '');
      refresh();
      clearTimeout(timer);
      if (input.value === '') return;
      const visiting = i % 2 === 1;
      if (visiting && row.state.bad === Math.floor(i / 2)) { // un set no válido no deja pasar al siguiente
        if (input.value.length === input.maxLength) input.select(); // para corregirlo escribiendo encima
        return;
      }
      // En el set 3 un «1» puede ser el principio de un 10-12: se espera a la otra cifra (el visitante, solo si el local ya tiene 10).
      if (third && input.value === '1' && (!visiting || value(row.inputs[4]) >= 10)) {
        if (!visiting) timer = setTimeout(jump, 700);
        return;
      }
      jump();
    });
    input.addEventListener('keydown', (event) => {
      if (event.key !== 'Backspace' || input.value !== '' || i === 0) return;
      event.preventDefault();
      row.inputs[i - 1].focus();
    });
  }

  /* ---- Incidencias: lesión y pareja no presentada ---- */
  function wireIncidents(row) {
    const { dialog, card } = row;
    const opener = card.querySelector('[data-incident-open]');
    let closedBy = null;
    let toBoxes = false; // lesión sin juegos puestos: lo siguiente es escribirlos
    dialog.tabIndex = -1;
    opener.addEventListener('click', (event) => {
      closedBy = null;
      toBoxes = false;
      dialog.showModal();
      if (event.detail > 0) dialog.focus(); // con el ratón o el dedo no se marca la primera opción (Safari)
    });
    dialog.addEventListener('click', (event) => {
      const option = event.target.closest('[data-incident]');
      if (option) {
        row.retired.value = 'retired' in option.dataset || 'injured' in option.dataset ? 'on' : '';
        row.injured.value = option.dataset.injured || '';
        if (row.absent) row.absent.value = option.dataset.absent || '';
        refresh();
      }
      toBoxes = Boolean(option && row.retired.value) && row.inputs.every((input) => input.value === '');
      if (!option && event.target !== dialog && !event.target.closest('[data-incident-close]')) return;
      closedBy = event;
      dialog.close();
    });
    dialog.addEventListener('close', () => {
      if (toBoxes) row.inputs[0].focus();
      else window.ZyraForms?.returnFocus(opener, closedBy);
    });
  }

  rows.forEach((row) => {
    row.inputs.forEach((input, i) => wireBox(row, input, i));
    wireIncidents(row);
  });
  // delete-result.js vacía la fila y lo avisa con este evento.
  form.addEventListener('resultcleared', refresh);

  /* ---- Guardar ---- */
  // Antes que submit-lock.js y confirm-modal.js: con algo mal no se envía nada y el foco va a la primera casilla.
  globalThis.addEventListener('submit', (event) => {
    if (event.target !== form) return;
    tried = true;
    refresh();
    const row = rows.find((r) => isWrong(r.state));
    if (row) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const free = row.inputs.filter((input) => !input.disabled);
      (free.find((input) => input.hasAttribute('aria-invalid')) || free[0]).focus();
      return;
    }
    tried = false;
    askFutureDate(event.submitter);
  }, true);

  // Con fecha futura se pregunta al cerrar el acta (popup de confirm-modal.js).
  function askFutureDate(submitter) {
    const field = form.querySelector('[data-confirm-future]');
    if (!field) return;
    const closing = submitter?.value === 'close';
    field.disabled = !closing;
    if (!closing) {
      form.removeAttribute('data-confirm');
      return;
    }
    form.dataset.confirm = submitter.dataset.futureText;
    form.dataset.confirmTitle = submitter.dataset.futureTitle;
    form.dataset.confirmAction = submitter.dataset.futureAction;
  }

  // Al volver con errores del servidor se ven sus mensajes hasta que se toque algo.
  const serverErrors = rows.map((row) => row.status.textContent.trim());
  refresh();
  rows.forEach((row, i) => {
    if (!serverErrors[i] || isWrong(row.state)) return;
    row.status.textContent = serverErrors[i];
    row.status.className = 'z-rs-status is-bad';
    row.card.classList.add('is-wrong');
  });
})();
