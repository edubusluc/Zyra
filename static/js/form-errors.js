// Errores de formulario accesibles en todas las páginas.
// - Cada campo con error recibe aria-invalid y aria-describedby apuntando a su mensaje.
// - Al abrir una página con errores del servidor, el foco y el scroll van al primer campo erróneo.
// - Lo que el navegador da por no válido sale también bajo su campo, no en su globo.
// - Expone window.ZyraForms para que otros scripts (p. ej. el registro por pasos) pongan y quiten
//   errores con el mismo marcado.
(function () {
  const CONTROL = '.z-select-trigger, select, textarea, input:not([type=hidden]):not([type=radio]):not([type=checkbox]):not([type=submit])';
  let uid = 0;

  // Campo de un bloque de formulario (el botón del desplegable propio cuando lo hay)
  function controlOf(container) {
    const own = Array.from(container.querySelectorAll('[data-field-control]')).find((el) => !el.closest('[hidden]'));
    if (own) return own;
    const radio = container.matches('fieldset[data-field]') && container.querySelector('input[type=radio]');
    if (radio) return radio;
    return container.querySelector('.z-select-trigger') || container.querySelector(CONTROL);
  }

  function describe(control, id) {
    const ids = (control.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
    if (ids.indexOf(id) === -1) ids.push(id);
    control.setAttribute('aria-describedby', ids.join(' '));
  }

  function markServerError(list) {
    const container = list.closest('[data-field]') || list.closest('p, .field, .mb-3, div');
    const control = container && controlOf(container);
    if (!control) return null;
    if (!list.id) list.id = 'z-error-' + (++uid);
    if (control.type !== 'radio') control.setAttribute('aria-invalid', 'true');
    describe(control, list.id);
    return control;
  }

  // Muestra ``message`` bajo el campo (o lo quita si va vacío)
  function setError(control, message) {
    const container = control.closest('[data-field]') || control.closest('p, .field, .mb-3') || control.parentElement;
    let box = container.querySelector('[data-js-error]');
    if (!message) {
      if (box) box.remove();
      control.removeAttribute('aria-invalid');
      const ids = (control.getAttribute('aria-describedby') || '').split(/\s+/).filter((id) => id && !/^z-error-/.test(id));
      if (ids.length) control.setAttribute('aria-describedby', ids.join(' '));
      else control.removeAttribute('aria-describedby');
      return;
    }
    if (!box) {
      box = document.createElement('span');
      box.className = 'errorlist';
      box.dataset.jsError = '';
      box.id = 'z-error-' + (++uid);
      container.appendChild(box);
    }
    // El mensaje nuevo sustituye al que dejó el servidor
    container.querySelectorAll('.errorlist:not([data-js-error])').forEach((list) => list.remove());
    box.textContent = message;
    if (control.type !== 'radio') control.setAttribute('aria-invalid', 'true');
    describe(control, box.id);
  }

  function focusControl(control) {
    if (!control) return;
    control.scrollIntoView({ block: 'center', behavior: 'auto' });
    control.focus({ preventScroll: true });
  }

  // Devuelve el foco a un botón tras cerrar lo que abrió. Si se ha cerrado con el ratón o el dedo no se
  // dibuja el contorno (Safari lo pinta siempre que el foco lo pone un script); con el teclado, sí.
  function returnFocus(control, event) {
    if (event && event.detail > 0) {
      const loud = () => control.classList.remove('is-quiet');
      control.classList.add('is-quiet');
      control.addEventListener('blur', loud, { once: true });
      control.addEventListener('keydown', loud, { once: true });
    }
    control.focus();
  }

  // Texto propio para lo que falta; para el resto (formato, longitud), el del navegador.
  function messageFor(field) {
    if (!field.validity.valueMissing) return field.title && field.validity.patternMismatch ? field.title : field.validationMessage;
    return field.tagName === 'SELECT' || field.type === 'radio' ? gettext('Elige una opción.') : gettext('Rellena este campo.');
  }
  // Control que se ve y recibe el foco (el <select> real va oculto tras su botón; de unos radios, el primero)
  function visibleControl(field) {
    if (field.type === 'radio') return field.form.querySelector(`input[type="radio"][name="${field.name}"]`);
    const select = field.closest('.z-select');
    return (select && select.querySelector('.z-select-trigger')) || field;
  }

  // Un solo tipo de error (UI-27): en lugar del globo del navegador, el mensaje sale bajo su campo,
  // se queda hasta corregirlo y el foco va al primero. El registro por pasos lleva su propia validación.
  let focusing = false;
  document.addEventListener('invalid', (event) => {
    const field = event.target;
    if (!field.form || field.form.matches('[data-wizard]') || !field.closest('main')) return;
    event.preventDefault();
    const control = visibleControl(field);
    setError(control, messageFor(field));
    if (focusing) return;
    focusing = true;
    setTimeout(() => { focusing = false; focusControl(control); }, 0);
  }, true);
  function clearError(event) {
    const field = event.target;
    if (!field.form || !field.closest('main') || field.form.matches('[data-wizard]')) return;
    const container = field.closest('[data-field], p, .field, .mb-3') || field.parentElement;
    if (!container.querySelector('[data-js-error]') || (field.willValidate && !field.validity.valid)) return;
    container.querySelectorAll('[aria-invalid], [aria-describedby*="z-error-"]').forEach((el) => setError(el, ''));
    setError(visibleControl(field), '');
  }
  document.addEventListener('input', clearError);
  document.addEventListener('change', clearError);

  window.ZyraForms = { controlOf, setError, focusControl, returnFocus };

  function init() {
    let first = null;
    let orphan = null;
    document.querySelectorAll('main form .errorlist').forEach((list) => {
      if (list.hasAttribute('data-js-error') || list.closest('[hidden]')) return;
      const control = list.classList.contains('nonfield') ? null : markServerError(list);
      if (control && !first) first = control;
      // Errores del formulario sin campo propio: si no hay otro, el foco va al aviso
      if (!control && !orphan) orphan = list;
    });
    // El registro por pasos decide él mismo a qué paso va el foco
    if (first && !document.querySelector('form[data-wizard]')) focusControl(first);
    else if (orphan && !document.querySelector('form[data-wizard]')) {
      orphan.setAttribute('tabindex', '-1');
      orphan.scrollIntoView({ block: 'center', behavior: 'auto' });
      orphan.focus({ preventScroll: true });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => setTimeout(init, 0));
  else setTimeout(init, 0);
})();
