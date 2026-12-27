// Entrenamiento (performance_training.html): la ficha se completa al escribir y los sets se añaden de uno en uno.
(function () {
  const form = document.querySelector('[data-training-form]');
  if (!form) return;
  const show = (name) => form.querySelector(`[data-preview="${name}"]`);
  const rows = [...form.querySelectorAll('[data-set]')];
  const add = form.querySelector('[data-add-set]');

  function sets() {
    return rows.map((row) => [...row.querySelectorAll('input')].map((input) => input.value.trim()))
      .filter((pair) => pair.every((value) => /^\d+$/.test(value))).map((pair) => pair.map(Number));
  }

  function refresh() {
    const picked = form.querySelector('[name="grabacion"]:checked');
    if (picked) ['day', 'time', 'calories', 'pulse'].forEach((name) => { show(name).textContent = picked.dataset[name]; });
    const partner = form.elements.partner.value.trim();
    const rivals = form.elements.rivals.value.trim();
    const against = interpolate(gettext('Ante %(name)s'), { name: rivals }, true);
    if (partner) show('partner').textContent = interpolate(gettext('Con %(name)s'), { name: partner }, true);
    else show('partner').textContent = rivals ? against : gettext('Entrenamiento');
    show('rivals').hidden = !(partner && rivals);
    show('rivals').textContent = against;
    const played = sets();
    const own = played.filter(([a, b]) => a > b).length;
    const rival = played.filter(([a, b]) => b > a).length;
    const [score, detail] = show('result').children;
    show('result').hidden = !played.length;
    score.textContent = `${own}-${rival}`;
    score.classList.toggle('is-won', own > rival);
    score.classList.toggle('is-lost', rival > own);
    detail.textContent = played.map((pair) => pair.join('-')).join(' ');
    add.hidden = rows.every((row) => !row.hidden);
  }

  rows.forEach((row) => { row.hidden = row.hasAttribute('data-extra'); });
  add.addEventListener('click', () => {
    const next = rows.find((row) => row.hidden);
    next.hidden = false;
    next.querySelector('input').focus();
    refresh();
  });
  form.addEventListener('input', refresh);
  form.addEventListener('change', refresh);
  refresh();
})();
