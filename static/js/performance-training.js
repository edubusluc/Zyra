// Entrenamiento (performance_training.html): al escribir el resultado (js/set-boxes.js), la ficha de la derecha enseña el marcador y
// las cifras del reloj frente a la media.
(function () {
  const form = document.querySelector('[data-training-form]');
  if (!form) return;
  const show = (name) => form.querySelector(`[data-preview="${name}"]`);
  const averages = JSON.parse(document.getElementById('training-figures').textContent);

  // El marcador de la ficha: una fila por pareja y una columna por set.
  function paintScore(played) {
    ['own', 'rival'].forEach((side, i) => globalThis.ZyraSetBoxes.paintRow(show(`${side}-sets`), played, i));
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
    paintNames();
    paintRecording();
  }

  form.addEventListener('input', refresh);
  form.addEventListener('change', refresh);
  refresh();
  globalThis.ZyraSetBoxes(form, paintScore);
})();
