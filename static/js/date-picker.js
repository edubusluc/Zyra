/*
 * Calendario propio con el estilo de Zyra.
 *
 * Uso: <input type="date" name="..." data-datepicker>; con data-datepicker-strip se ven además los
 * próximos días en una tira para elegirlos de un toque, y el calendario queda tras «Otro día».
 * El <input> original pasa a ser oculto pero sigue siendo el que se envía en
 * el formulario, con el valor en formato AAAA-MM-DD. Sin JavaScript se queda
 * el selector de fecha nativo del navegador.
 */
(function () {
  // Nombres de meses y días en el idioma de la página (es/en) vía Intl
  const LANG = document.documentElement.lang || 'es';
  const monthFmt = new Intl.DateTimeFormat(LANG, { month: 'long' });
  const MONTHS = Array.from({ length: 12 }, (_, i) => monthFmt.format(new Date(2024, i, 1)));
  // 1 ene 2024 fue lunes: la semana empieza en lunes
  const weekdayFmt = new Intl.DateTimeFormat(LANG, { weekday: 'narrow' });
  const WEEKDAYS = Array.from({ length: 7 }, (_, i) => weekdayFmt.format(new Date(2024, 0, 1 + i)));
  const longFmt = new Intl.DateTimeFormat(LANG, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });

  const pad = (n) => String(n).padStart(2, '0');
  const toISO = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const sameDay = (a, b) => a && b && toISO(a) === toISO(b);
  const today = () => { const d = new Date(); d.setHours(0, 0, 0, 0); return d; };
  const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
  const addMonths = (d, n) => {
    // Mantiene el día si existe en el mes destino (31 ene + 1 mes -> 28/29 feb)
    const last = new Date(d.getFullYear(), d.getMonth() + n + 1, 0).getDate();
    return new Date(d.getFullYear(), d.getMonth() + n, Math.min(d.getDate(), last));
  };
  const parseISO = (value) => {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || '');
    if (!m) return null;
    const d = new Date(+m[1], +m[2] - 1, +m[3]);
    return d.getMonth() === +m[2] - 1 ? d : null;
  };
  const longLabel = (d) => longFmt.format(d);

  const STRIP_DAYS = 12;
  const dayFmt = new Intl.DateTimeFormat(LANG, { weekday: 'short' });
  const shortMonthFmt = new Intl.DateTimeFormat(LANG, { month: 'short' });

  let counter = 0;

  function enhance(input) {
    if (input.dataset.datepickerReady) return;
    input.dataset.datepickerReady = '1';

    let selected = parseISO(input.value);
    let focused = selected || today();
    const uid = (input.id || 'date') + '-cal-' + (++counter);

    const wrap = document.createElement('div');
    wrap.className = 'z-datepicker';

    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'z-datepicker-trigger';
    trigger.dataset.fieldControl = ''; // recibe el foco y el error del campo (js/form-errors.js)
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.setAttribute('aria-controls', uid);
    const triggerText = document.createElement('span');
    trigger.innerHTML = '<i class="fa-regular fa-calendar" aria-hidden="true"></i>';
    trigger.appendChild(triggerText);
    const strip = 'datepickerStrip' in input.dataset ? document.createElement('div') : null;
    if (strip) {
      strip.className = 'z-fp-days';
      strip.setAttribute('role', 'group');
      strip.setAttribute('aria-label', gettext('Próximos días'));
      wrap.classList.add('is-strip');
      wrap.append(strip);
    }
    // En la tira el botón dice «Otro día»: el <label> pasa a ser un título
    if (strip && input.labels) Array.from(input.labels).forEach((l) => l.removeAttribute('for'));
    if (input.id && !strip) {
      // El <label for="..."> apunta ahora al botón
      trigger.id = input.id + '-trigger';
      document.querySelectorAll(`label[for="${input.id}"]`).forEach((l) => l.setAttribute('for', trigger.id));
    }

    const pop = document.createElement('div');
    pop.className = 'z-datepicker-pop';
    pop.id = uid;
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', gettext('Elegir fecha'));
    pop.innerHTML = `
      <div class="z-datepicker-head">
        <button type="button" class="z-datepicker-nav" data-nav="-1" aria-label="${gettext('Mes anterior')}"><i class="fa-solid fa-chevron-left" aria-hidden="true"></i></button>
        <div class="z-datepicker-title" aria-live="polite"></div>
        <button type="button" class="z-datepicker-nav" data-nav="1" aria-label="${gettext('Mes siguiente')}"><i class="fa-solid fa-chevron-right" aria-hidden="true"></i></button>
      </div>
      <div class="z-datepicker-weekdays" aria-hidden="true">${WEEKDAYS.map((w) => `<span>${w}</span>`).join('')}</div>
      <div class="z-datepicker-grid" role="grid"></div>
      <div class="z-datepicker-foot">
        <button type="button" class="z-datepicker-today">${gettext('Hoy')}</button>
        <button type="button" class="z-datepicker-clear">${gettext('Borrar')}</button>
      </div>`;
    const title = pop.querySelector('.z-datepicker-title');
    const grid = pop.querySelector('.z-datepicker-grid');

    input.parentNode.insertBefore(wrap, input);
    wrap.append(input, trigger, pop);
    const required = input.required;
    input.type = 'hidden';

    // Próximos días; el elegido con el calendario, si no está entre ellos, va delante
    function renderStrip() {
      const days = Array.from({ length: STRIP_DAYS }, (_, i) => addDays(today(), i));
      if (selected && !days.some((d) => sameDay(d, selected))) days.unshift(selected);
      const same = days.map(toISO).join() === Array.from(strip.children, (b) => b.dataset.date).join();
      if (!same) {
        strip.replaceChildren(...days.map((d) => {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'z-fp-day';
          button.dataset.date = toISO(d);
          [['small', dayFmt.format(d)], ['b', d.getDate()], ['small', shortMonthFmt.format(d)]].forEach(([tag, text]) => {
            const el = document.createElement(tag);
            el.textContent = text;
            button.append(el, ' ');
          });
          return button;
        }));
        strip.scrollLeft = 0;
      }
      Array.from(strip.children).forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.date === input.value)));
    }

    function renderTrigger() {
      if (strip) {
        triggerText.textContent = gettext('Otro día');
        renderStrip();
        return;
      }
      const label = selected ? longLabel(selected) : '';
      triggerText.textContent = selected ? label[0].toUpperCase() + label.slice(1) : (input.dataset.placeholder || gettext('Elegir fecha'));
      trigger.classList.toggle('is-empty', !selected);
    }

    function renderGrid() {
      const year = focused.getFullYear();
      const month = focused.getMonth();
      title.textContent = `${MONTHS[month]} ${year}`;
      const first = new Date(year, month, 1);
      const offset = (first.getDay() + 6) % 7; // semana empieza en lunes
      const start = addDays(first, -offset);
      const now = today();
      grid.innerHTML = '';
      for (let i = 0; i < 42; i++) {
        const d = addDays(start, i);
        const cell = document.createElement('button');
        cell.type = 'button';
        cell.className = 'z-datepicker-day';
        cell.textContent = d.getDate();
        cell.dataset.date = toISO(d);
        cell.setAttribute('role', 'gridcell');
        cell.setAttribute('aria-label', longLabel(d));
        cell.tabIndex = sameDay(d, focused) ? 0 : -1;
        if (d.getMonth() !== month) cell.classList.add('is-outside');
        if (sameDay(d, now)) cell.classList.add('is-today');
        if (sameDay(d, selected)) {
          cell.classList.add('is-selected');
          cell.setAttribute('aria-selected', 'true');
        }
        grid.appendChild(cell);
      }
    }

    function focusDay() {
      const cell = grid.querySelector(`[data-date="${toISO(focused)}"]`);
      if (cell) cell.focus({ preventScroll: true });
    }

    function moveTo(date) {
      focused = date;
      renderGrid();
      focusDay();
    }

    function open() {
      focused = selected || today();
      renderGrid();
      wrap.classList.add('is-open');
      trigger.setAttribute('aria-expanded', 'true');
      focusDay();
      // Que el calendario no quede tapado por la barra fija de abajo (móvil)
      const bars = Array.from(document.querySelectorAll('.z-bottom-nav, .z-fp-actions')).filter((bar) => getComputedStyle(bar).position === 'fixed' && bar.offsetHeight);
      const navTop = Math.min(window.innerHeight, ...bars.map((bar) => bar.getBoundingClientRect().top));
      const overflow = pop.getBoundingClientRect().bottom + 12 - navTop;
      if (overflow > 0) window.scrollBy({ top: overflow, behavior: 'smooth' });
    }

    // ``event``: la pulsación que lo cierra, si el foco debe volver al botón
    function close(event) {
      wrap.classList.remove('is-open');
      trigger.setAttribute('aria-expanded', 'false');
      if (event) window.ZyraForms.returnFocus(trigger, event);
    }

    function select(date) {
      selected = date;
      input.value = date ? toISO(date) : '';
      wrap.classList.remove('is-invalid');
      renderTrigger();
      input.dispatchEvent(new Event('change', { bubbles: true }));
    }

    trigger.addEventListener('click', () => (wrap.classList.contains('is-open') ? close() : open()));

    pop.addEventListener('click', (e) => {
      // Lo pulsado dentro del calendario nunca cuenta como «clic fuera»
      e.stopPropagation();
      const nav = e.target.closest('[data-nav]');
      if (nav) {
        focused = addMonths(focused, +nav.dataset.nav);
        renderGrid();
        // El foco se queda en la flecha: al rehacer la cuadrícula el día enfocado desaparece y,
        // sin esto, el foco cae al <body> y el calendario se trata como "fuera".
        nav.focus({ preventScroll: true });
        return;
      }
      const day = e.target.closest('.z-datepicker-day');
      if (day) {
        select(parseISO(day.dataset.date));
        close(e);
        return;
      }
      if (e.target.closest('.z-datepicker-today')) {
        select(today());
        close(e);
      } else if (e.target.closest('.z-datepicker-clear')) {
        select(null);
        close(e);
      }
    });

    grid.addEventListener('keydown', (e) => {
      const moves = {
        ArrowLeft: () => addDays(focused, -1),
        ArrowRight: () => addDays(focused, 1),
        ArrowUp: () => addDays(focused, -7),
        ArrowDown: () => addDays(focused, 7),
        PageUp: () => addMonths(focused, e.shiftKey ? -12 : -1),
        PageDown: () => addMonths(focused, e.shiftKey ? 12 : 1),
        Home: () => addDays(focused, -((focused.getDay() + 6) % 7)),
        End: () => addDays(focused, 6 - ((focused.getDay() + 6) % 7)),
      };
      if (moves[e.key]) {
        e.preventDefault();
        moveTo(moves[e.key]());
      }
    });

    wrap.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && wrap.classList.contains('is-open')) {
        e.preventDefault();
        close(e);
      }
    });

    // Clic fuera: se mira el recorrido del evento y no el nodo pulsado, porque al rehacer la
    // cuadrícula (cambio de mes, selección) el nodo pulsado puede haber salido ya del DOM.
    document.addEventListener('click', (e) => {
      if (!wrap.classList.contains('is-open')) return;
      const inside = e.composedPath ? e.composedPath().includes(wrap) : wrap.contains(e.target);
      if (!inside && e.target.isConnected) close();
    });
    // Tab hacia fuera: solo con el teclado. Con el ratón Safari manda el foco al contenedor de la
    // página (<main>) al pulsar una flecha, así que el foco no sirve para saber si se pulsó fuera.
    wrap.addEventListener('keydown', (e) => {
      if (e.key !== 'Tab') return;
      setTimeout(() => {
        if (wrap.classList.contains('is-open') && !wrap.contains(document.activeElement)) close();
      }, 0);
    });

    // Un input oculto no pasa por la validación del navegador: se comprueba aquí
    if (required && input.form) {
      input.form.addEventListener('submit', (e) => {
        if (!input.value) {
          e.preventDefault();
          wrap.classList.add('is-invalid');
          window.ZyraForms.setError(trigger, gettext('Elige una fecha.'));
          window.ZyraForms.focusControl(trigger);
        }
      });
    }
    if (strip) {
      strip.addEventListener('click', (e) => {
        const day = e.target.closest('.z-fp-day');
        if (day) select(parseISO(day.dataset.date));
      });
    }

    renderTrigger();
  }

  function init() {
    document.querySelectorAll('input[data-datepicker]').forEach(enhance);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
