// Entrenamiento (performance_training.html): se escribe el resultado seguido, como en «Poner resultados», y la ficha de la derecha
// enseña el marcador y las cifras del reloj frente a la media.
(function () {
  const form = document.querySelector('[data-training-form]');
  if (!form) return;
  const { validSet, validTieBreak } = globalThis.ZyraPadel;
  const show = (name) => form.querySelector(`[data-preview="${name}"]`);
  const rows = [...form.querySelectorAll('[data-set]')];
  const boxes = rows.flatMap((row) => [...row.querySelectorAll('input')]);
  const status = form.querySelector('[data-set-status]');
  const averages = JSON.parse(document.getElementById('training-figures').textContent);
  let tried = false; // tras intentar guardar, lo que falta también se marca

  const value = (input) => (input.value.trim() === '' ? null : Number.parseInt(input.value, 10));
  const isEmpty = (set) => set[0] === null && set[1] === null;
  const isHalf = (set) => set[0] === null || set[1] === null;
  const isValid = (set, i) => !isHalf(set) && (validSet(...set) || (i === 2 && validTieBreak(...set)));
  const read = () => rows.map((_row, i) => [value(boxes[i * 2]), value(boxes[i * 2 + 1])]);

  // Qué le pasa al resultado: el set mal escrito (bad) o a medias (half) y si toca el tercero.
  function judge(sets) {
    const known = [0, 1].every((i) => isValid(sets[i], i));
    const split = known && (sets[0][0] > sets[0][1]) !== (sets[1][0] > sets[1][1]);
    const third = split || (!known && !isEmpty(sets[2]));
    const last = sets.findLastIndex((set, i) => !isEmpty(set) && (i < 2 || third));
    const bad = sets.findIndex((set, i) => i <= last && !isHalf(set) && !isValid(set, i));
    const half = sets.findIndex((set, i) => i <= last && isHalf(set));
    return { third, decided: known && !split, last, bad, half };
  }

  function paintBoxes(sets, state) {
    rows[2].hidden = !state.third;
    boxes.forEach((input, i) => {
      const set = Math.floor(i / 2);
      input.disabled = set === 2 && !state.third;
      if (state.bad === set || (tried && state.half === set && input.value === '')) input.setAttribute('aria-invalid', 'true');
      else input.removeAttribute('aria-invalid');
      input.classList.toggle('is-won', i % 2 === 0 && isValid(sets[set], set) && sets[set][0] > sets[set][1]);
    });
    let text = '';
    if (state.bad >= 0) text = interpolate(gettext('Set %(n)s: %(score)s no es un resultado válido'), { n: state.bad + 1, score: sets[state.bad].join('-') }, true);
    else if (tried && state.half >= 0) text = interpolate(gettext('Falta el set %(n)s'), { n: state.half + 1 }, true);
    if (status.textContent !== text) status.textContent = text;
  }

  // El marcador de la ficha: una fila por pareja y una columna por set, con el ganado en lima.
  function paintScore(sets) {
    const played = sets.filter(isValid);
    ['own', 'rival'].forEach((side, own) => {
      show(`${side}-sets`).replaceChildren(...played.map((set) => {
        const box = document.createElement('b');
        box.textContent = set[own];
        box.classList.toggle('is-won', set[own] > set[1 - own]);
        return box;
      }));
    });
    const won = played.filter(([a, b]) => a > b).length;
    const lost = played.length - won;
    let word = gettext('Empate');
    if (won !== lost) word = won > lost ? gettext('Ganado') : gettext('Perdido');
    const outcome = show('outcome');
    outcome.hidden = !played.length;
    outcome.textContent = `${word} ${won}-${lost}`;
    outcome.classList.toggle('is-won', won > lost);
    outcome.classList.toggle('is-lost', lost > won);
  }

  function paintNames() {
    const names = (...fields) => fields.map((name) => form.elements[name].value.trim()).filter(Boolean);
    show('own').textContent = [gettext('Tú'), ...names('partner')].join(' / ');
    show('rival').textContent = names('rival_a', 'rival_b').join(' / ') || gettext('Rivales');
  }

  function paintRecording() {
    const picked = form.querySelector('[name="grabacion"]:checked');
    if (!picked) return;
    show('day').textContent = picked.dataset.day;
    show('figures').querySelectorAll('[data-figure]').forEach((item, i) => {
      const { value: figure, diff } = averages[picked.value][i];
      item.querySelector('b').textContent = figure;
      const badge = item.querySelector('.z-pf-diff');
      badge.textContent = diff;
      badge.hidden = !diff;
    });
  }

  function refresh() {
    let sets = read();
    const state = judge(sets);
    if (state.decided && !isEmpty(sets[2])) {
      boxes[4].value = '';
      boxes[5].value = '';
      sets = read();
    }
    paintBoxes(sets, state);
    paintScore(sets.map((set, i) => (i === 2 && !state.third ? [null, null] : set)));
    paintNames();
    paintRecording();
    return state;
  }

  // Igual que en «Poner resultados»: al escribir pasa a la casilla siguiente, y un set no válido no deja avanzar.
  boxes.forEach((input, i) => {
    const third = i >= 4;
    const rival = i % 2 === 1;
    let timer = 0;
    const jump = () => { if (document.activeElement === input) boxes.slice(i + 1).find((box) => !box.disabled)?.focus(); };
    input.addEventListener('focus', () => input.select());
    input.addEventListener('input', () => {
      input.value = input.value.replace(/\D/g, '');
      const state = refresh();
      clearTimeout(timer);
      if (input.value === '') return;
      if (rival && state.bad === Math.floor(i / 2)) {
        if (input.value.length === input.maxLength) input.select();
        return;
      }
      // En el set 3 un «1» puede ser el principio de un 10-12: se espera a la otra cifra.
      if (third && input.value === '1' && (!rival || value(boxes[4]) >= 10)) {
        if (!rival) timer = setTimeout(jump, 700);
        return;
      }
      jump();
    });
    input.addEventListener('keydown', (event) => {
      if (event.key !== 'Backspace' || input.value !== '' || i === 0) return;
      event.preventDefault();
      boxes[i - 1].focus();
    });
  });

  // Antes que submit-lock.js: con un set mal o a medias no se envía y el foco va a la casilla.
  globalThis.addEventListener('submit', (event) => {
    if (event.target !== form) return;
    tried = true;
    const state = refresh();
    if (state.bad < 0 && state.half < 0) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    boxes.find((box) => box.hasAttribute('aria-invalid'))?.focus();
  }, true);
  form.addEventListener('input', refresh);
  form.addEventListener('change', refresh);
  refresh();
})();
