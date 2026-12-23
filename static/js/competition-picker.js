// Alta de equipo: del país salen las competiciones que se pueden elegir, y la elegida decide las divisiones y si se
// pide la cuenta de SNP. La ficha (escudo, nombre del equipo, «SNP · España · Masculino · 500» y datos) se va
// completando con lo escrito.
// Las competiciones en las que la cuenta ya tiene equipo llegan bloqueadas desde el servidor (is-locked).
// Los datos salen de core/competition_picker.py (json_script «competition-picker»).
(function () {
  const dataEl = document.getElementById('competition-picker');
  const root = document.querySelector('[data-register]');
  const stage = document.querySelector('[data-competition-stage]');
  const form = document.querySelector('form[data-wizard]');
  if (!dataEl || !root || !stage || !form) return;

  const entries = {};
  JSON.parse(dataEl.textContent).forEach((e) => { entries[e.code] = e; });
  const q = (sel) => stage.querySelector(sel);
  const radios = (name) => Array.from(form.querySelectorAll(`input[type=radio][name="${name}"]`));
  const picked = (name) => radios(name).find((r) => r.checked);
  const labelOf = (name) => picked(name)?.closest('label').textContent.trim() || '';
  let shown = null;
  let mode = picked('snp-mode')?.value || 'snp'; // lo último que eligió la persona, por si vuelve a la SNP

  // Deja solo las opciones de ``allowed`` y quita la marca de la que ya no vale
  function limit(name, allowed) {
    radios(name).forEach((radio) => {
      const fits = allowed.includes(radio.value);
      radio.closest('label').hidden = !fits;
      radio.disabled = !fits;
      if (!fits) radio.checked = false;
    });
  }
  function syncMode() {
    const current = picked('snp-mode')?.value || 'snp';
    form.querySelectorAll('[data-mode-panel]').forEach((panel) => { panel.hidden = panel.dataset.modePanel !== current; });
  }
  function syncCompetition(entry) {
    limit('division', entry.divisions);
    // Sin divisiones (competición que no las usa) el campo ni se muestra ni se pide.
    form.querySelector('[data-division-field]').hidden = !entry.divisions.length;
    form.querySelectorAll('[data-snp-only]').forEach((el) => { el.hidden = !entry.snp; });
    form.querySelectorAll('[data-no-snp]').forEach((el) => { el.hidden = entry.snp; });
    // Fuera de la SNP no hay cuenta que conectar: el nombre se escribe a mano.
    radios('snp-mode').forEach((r) => { r.checked = r.value === (entry.snp ? mode : 'manual'); });
    syncMode();
  }

  // Lo que cambia con cada tecla o cada paso: el nombre del equipo y su línea de datos
  function paintTeam(entry) {
    const first = root.dataset.step === '0';
    const name = form.elements.name.value.trim();
    const title = q('[data-stage-name]');
    title.textContent = name || (first ? entry.full_name : title.dataset.empty);
    q('[data-stage-line]').textContent = [entry.name, labelOf('country'), first ? '' : labelOf('gender'), labelOf('division')]
      .filter(Boolean).join(' · ');
  }
  function paintStage(entry) {
    stage.style.setProperty('--stage-rgb', entry.rgb);
    stage.querySelectorAll('[data-crest-for]').forEach((el) => { el.hidden = el.dataset.crestFor !== entry.code; });
    stage.querySelectorAll('[data-facts-for]').forEach((el) => { el.hidden = el.dataset.factsFor !== entry.code; });
    // Con escudo en imagen (lo sube el personal desde el back-office) no hay 3D genérico.
    stage.classList.toggle('has-crest', Boolean(entry.crest));
    if (window.ZyraStage && !entry.crest) window.ZyraStage.show(entry);
  }
  const playedIn = (entry, country) => !entry.countries.length || entry.countries.includes(country);
  function syncCountry() {
    const country = picked('country')?.value;
    form.querySelectorAll('[data-comp-card]').forEach((card) => {
      const fits = playedIn(entries[card.dataset.compCard], country);
      card.hidden = !fits;
      const radio = card.querySelector('[name="competition"]');
      if (radio) radio.disabled = !fits;
    });
  }
  // Solo los países en los que se juega alguna competición que la cuenta pueda elegir
  function setupCountries() {
    const free = radios('competition').map((r) => entries[r.value]);
    limit('country', radios('country').map((r) => r.value).filter((code) => free.some((entry) => playedIn(entry, code))));
    if (!picked('country')) radios('country').filter((r) => !r.disabled).slice(0, 1).forEach((r) => { r.checked = true; });
  }
  function sync() {
    syncCountry();
    const free = radios('competition').filter((r) => !r.disabled);
    const radio = free.find((r) => r.checked) || free[0];
    if (!radio) return;
    radio.checked = true;
    const entry = entries[radio.value];
    if (shown !== entry.code) {
      shown = entry.code;
      syncCompetition(entry);
      paintStage(entry);
    }
    paintTeam(entry);
  }

  // Escudo propio del equipo: si lo sube, sustituye al de la competición.
  const crest = form.querySelector('[data-photo-preview]');
  function syncCrest() {
    const src = crest.hidden ? '' : crest.getAttribute('src');
    if (src) q('[data-stage-photo]').setAttribute('src', src); else q('[data-stage-photo]').removeAttribute('src');
    stage.classList.toggle('has-photo', Boolean(src));
  }
  new MutationObserver(syncCrest).observe(crest, { attributes: true, attributeFilter: ['src', 'hidden'] });
  syncCrest();

  form.addEventListener('change', (e) => { if (e.target.name === 'snp-mode') { mode = e.target.value; syncMode(); } sync(); });
  form.addEventListener('input', sync);
  form.addEventListener('wizard:step', sync);
  setupCountries();
  sync();
})();
