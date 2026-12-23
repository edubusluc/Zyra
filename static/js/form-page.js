/*
 * Formularios de crear y editar (z-form-page):
 *  - [data-stepper]: botones [data-step] a los lados de un desplegable (cambian de opción), un número o una
 *    hora HH:MM (de media en media hora). Sin JavaScript se quedan ocultos y el campo se usa igual.
 *  - Radios [data-optional]: pulsar la opción ya elegida la quita (vale el campo oculto que va antes).
 *  - [data-group-toggle]: con el interruptor marcado se ocultan y desactivan los campos [data-group-field].
 *  - [data-form-card]: ficha que se completa con lo que se va rellenando (nombre, línea, etiquetas y siglas).
 *    Con data-card-text vacío el nombre y la línea vienen escritos del servidor y no se tocan.
 */
(function () {
  const HALF_HOUR = 30;
  const DAY = 24 * 60;

  function fire(el) {
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }
  function moveTime(value, step) {
    const match = /^(\d{1,2}):(\d{2})$/.exec(value);
    if (!match) return '20:30';
    const total = (Number(match[1]) * 60 + Number(match[2]) + step * HALF_HOUR + DAY) % DAY;
    return [Math.floor(total / 60), total % 60].map((n) => String(n).padStart(2, '0')).join(':');
  }
  document.querySelectorAll('[data-stepper]').forEach((box) => {
    const field = box.querySelector('select, input');
    const buttons = box.querySelectorAll('[data-step]');
    if (!field) return;
    const isSelect = field.tagName === 'SELECT';
    function sync() {
      buttons.forEach((button) => {
        const next = field.selectedIndex + Number(button.dataset.step);
        button.disabled = isSelect && (next < 0 || next >= field.options.length);
      });
    }
    buttons.forEach((button) => {
      button.hidden = false;
      button.addEventListener('click', () => {
        const step = Number(button.dataset.step);
        if (isSelect) field.selectedIndex += step;
        else if (field.hasAttribute('data-time-24h')) field.value = moveTime(field.value, step);
        else field.value = Math.min(Math.max(Number(field.value || 0) + step, Number(field.min || 0)), Number(field.max || Infinity));
        fire(field);
      });
    });
    field.addEventListener('change', sync);
    sync();
  });

  document.querySelectorAll('input[type="radio"][data-optional]').forEach((radio) => {
    radio.addEventListener('click', () => {
      if ('was' in radio.dataset) {
        radio.checked = false;
        delete radio.dataset.was;
        fire(radio);
        return;
      }
      radio.form.querySelectorAll(`[name="${radio.name}"][data-optional]`).forEach((other) => delete other.dataset.was);
      radio.dataset.was = '';
    });
    if (radio.checked) radio.dataset.was = '';
  });

  const toggle = document.querySelector('[data-group-toggle]');
  if (toggle) {
    const sync = () => document.querySelectorAll('[data-group-field]').forEach((el) => {
      el.hidden = toggle.checked;
      el.disabled = toggle.checked;
    });
    toggle.addEventListener('change', sync);
    sync();
  }

  const card = document.querySelector('[data-form-card]');
  const form = card && card.closest('form');
  if (!form) return;
  const names = (value) => (value || '').split(' ').filter(Boolean);
  const list = (attr) => card.querySelector(`[data-card-${attr}]`);

  // Texto de un campo: lo escrito, la opción elegida o la etiqueta del radio; vacío si está desactivado.
  function textOf(name) {
    const fields = Array.from(form.querySelectorAll(`[name="${name}"]:not([type="hidden"])`));
    const field = fields.find((el) => el.type !== 'radio' || el.checked);
    if (!field || field.closest('fieldset:disabled, [hidden]')) return '';
    if (field.type === 'radio') return field.closest('label').textContent.trim();
    if (field.type === 'checkbox') return field.checked ? field.dataset.cardLabel || '' : '';
    if (field.options) return field.options[field.selectedIndex].textContent.trim();
    return field.value.trim();
  }
  const nameEl = list('text');
  const fixedName = nameEl.dataset.cardText ? '' : nameEl.textContent.trim();
  const lineEl = list('line');
  const tagsEl = list('tags');
  const initialsEl = list('initials');
  const emptyEl = list('empty');
  const photo = card.querySelector('[data-photo-preview]');

  function render() {
    const name = fixedName || names(nameEl.dataset.cardText).map(textOf).filter(Boolean).join(' ');
    if (!fixedName) {
      nameEl.textContent = name || nameEl.dataset.empty;
      nameEl.classList.toggle('is-empty', !name);
      const line = names(lineEl.dataset.cardLine).map(textOf).filter(Boolean).join(' · ');
      lineEl.textContent = line && [card.dataset.linePrefix, line].filter(Boolean).join(' ');
    }
    tagsEl.replaceChildren(...names(tagsEl.dataset.cardTags).map(textOf).filter(Boolean).map((text) => {
      const tag = document.createElement('span');
      tag.textContent = text;
      return tag;
    }));
    const hasPhoto = Boolean(photo && !photo.hidden);
    initialsEl.textContent = window.ZyraCrest.initials(name);
    initialsEl.hidden = hasPhoto || !name;
    if (emptyEl) emptyEl.hidden = hasPhoto || Boolean(name);
    card.classList.toggle('has-photo', hasPhoto);
  }
  form.addEventListener('input', render);
  form.addEventListener('change', render);
  if (photo) new MutationObserver(render).observe(photo, { attributes: true, attributeFilter: ['src', 'hidden'] });
  render();
})();
