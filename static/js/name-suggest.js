/*
 * Sugerencias de nombres en un campo de texto libre: ayudan a escribir, pero vale cualquier nombre.
 *
 * Uso: <input data-suggest-names="id-del-json"> con {{ nombres|json_script:"id-del-json" }} en la página.
 * Los campos que comparten lista dentro de un formulario no se ofrecen el nombre que ya está en otro. Se ve como player-picker.js
 * (mismas clases); allí hay que elegir una opción de un <select>, aquí no. Al elegir se envía un evento «input».
 */
(function () {
  const MAX_SHOWN = 5;
  const normalize = (text) => text.normalize('NFD').replaceAll(/\p{M}/gu, '').toLowerCase().trim();

  function enhance(input) {
    const source = input.dataset.suggestNames;
    const names = JSON.parse(document.getElementById(source).textContent).map((name) => ({ name, key: normalize(name) }));
    if (!names.length) return;
    const wrap = input.parentElement;
    const list = document.createElement('ul');
    list.className = 'z-picker-list';
    list.id = `${input.id}-names`;
    list.setAttribute('role', 'listbox');
    list.setAttribute('aria-label', input.labels[0].textContent);
    wrap.classList.add('z-picker', 'z-name-suggest');
    wrap.append(list);
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', list.id);
    input.setAttribute('aria-expanded', 'false');
    let shown = [];
    let active = -1;

    function setActive(index) {
      active = index;
      [...list.children].forEach((item, i) => {
        item.classList.toggle('is-active', i === index);
        item.setAttribute('aria-selected', String(i === index));
      });
      if (index < 0) { input.removeAttribute('aria-activedescendant'); return; }
      input.setAttribute('aria-activedescendant', list.children[index].id);
      list.children[index].scrollIntoView({ block: 'nearest' });
    }

    function toggle(isOpen) {
      wrap.classList.toggle('is-open', isOpen);
      input.setAttribute('aria-expanded', String(isOpen));
      if (!isOpen) setActive(-1);
    }

    function choose(name) {
      input.value = name;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      toggle(false);
    }

    function option({ name }, i) {
      const item = document.createElement('li');
      item.className = 'z-picker-option';
      item.id = `${list.id}-${i}`;
      item.setAttribute('role', 'option');
      item.textContent = name;
      // Se elige en «click» para que en el móvil el toque no caiga en lo que hay debajo; «mousedown» solo conserva el foco.
      item.addEventListener('mousedown', (event) => event.preventDefault());
      item.addEventListener('click', () => choose(name));
      return item;
    }

    // Primero los nombres con una palabra que empieza por lo escrito; dentro de cada grupo, el orden que trae la página.
    function open() {
      const query = normalize(input.value);
      const others = [...input.form.querySelectorAll(`[data-suggest-names="${source}"]`)].filter((field) => field !== input);
      const taken = new Set(others.map((field) => normalize(field.value)));
      const starts = ({ key }) => ` ${key}`.includes(` ${query}`);
      const found = names.filter(({ key }) => key.includes(query) && key !== query && !taken.has(key));
      shown = [...found.filter(starts), ...found.filter((item) => !starts(item))].slice(0, MAX_SHOWN);
      list.replaceChildren(...shown.map(option));
      toggle(shown.length > 0);
    }

    input.addEventListener('focus', open);
    input.addEventListener('input', open);
    input.addEventListener('blur', () => toggle(false));
    input.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (!wrap.classList.contains('is-open')) open();
        const step = event.key === 'ArrowDown' ? 1 : -1;
        if (shown.length) setActive(Math.min(Math.max(active + step, 0), shown.length - 1));
      } else if (event.key === 'Enter' && active >= 0) {
        event.preventDefault();
        choose(shown[active].name);
      } else if (event.key === 'Escape') toggle(false);
    });
  }

  document.querySelectorAll('[data-suggest-names]').forEach(enhance);
})();
