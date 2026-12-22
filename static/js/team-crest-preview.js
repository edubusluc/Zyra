// Escudo 3D del formulario de edición de equipo: se actualiza al escribir el nombre, cambiar las opciones
// (chips) o elegir un escudo nuevo. El logo elegido se lee de la vista previa oculta que mantiene photo-crop.js.
(function () {
  const stage = document.querySelector('[data-team-crest]');
  const form = stage && stage.closest('form');
  if (!form) { return; }
  const nameInput = form.querySelector('[name="name"]');
  const nameEl = stage.querySelector('[data-crest-name]');
  const photoEl = form.querySelector('[data-photo-preview]');

  function logoUrl() {
    return photoEl && !photoEl.hidden && photoEl.getAttribute('src') ? photoEl.getAttribute('src') : '';
  }

  // Redibuja las capas del escudo: canto (silueta o logo oscurecido) y caras (siluetas con siglas o logo).
  function paint() {
    const name = nameInput ? nameInput.value.trim() : '';
    const url = logoUrl();
    stage.querySelectorAll('.z-crest-layer').forEach((layer) => {
      const edge = layer.classList.contains('z-crest-edge');
      layer.classList.toggle('is-photo', edge && Boolean(url));
      layer.replaceChildren(window.ZyraCrest.crest(name, url, edge));
    });
  }
  function paintName() {
    const name = nameInput ? nameInput.value.trim() : '';
    nameEl.textContent = name || nameEl.dataset.empty;
    if (!logoUrl()) { paint(); }
  }
  function chip(key, text) {
    const el = stage.querySelector('[data-chip="' + key + '"]');
    if (el) { el.textContent = text; el.hidden = !text; }
  }
  ['division', 'gender', 'country'].forEach((name) => {
    const radios = form.querySelectorAll('input[name="' + name + '"]');
    const update = () => {
      const chosen = Array.from(radios).find((radio) => radio.checked);
      chip(name, chosen ? chosen.closest('label').textContent.trim() : '');
    };
    radios.forEach((radio) => radio.addEventListener('change', update));
    update();
  });
  const location = form.querySelector('[name="location"]');
  if (location) { location.addEventListener('input', () => chip('location', location.value.trim())); }
  if (nameInput) { nameInput.addEventListener('input', paintName); }
  if (photoEl && 'MutationObserver' in window) {
    new MutationObserver(paint).observe(photoEl, { attributes: true, attributeFilter: ['src', 'hidden'] });
  }

  // El giro se pausa cuando el escudo sale de la pantalla.
  if ('IntersectionObserver' in window) {
    new IntersectionObserver((entries) => {
      const paused = !entries[entries.length - 1].isIntersecting;
      stage.querySelectorAll('.z-crest').forEach((c) => c.classList.toggle('is-paused', paused));
    }).observe(stage);
  }
  paintName();
})();
