// Registro de club por pasos (Tu club → Tu cuenta → Tu jugador).
// El formulario es uno solo: los pasos son secciones que se muestran de una en una, así que lo
// escrito se conserva al ir y volver y, sin JavaScript, se ve todo seguido y se envía igual.
// Validación: al salir de cada campo, al pulsar «Siguiente» y al enviar; con errores se muestra
// un resumen («Faltan 3 campos») y el foco va al primer campo erróneo.
(function () {
  const form = document.querySelector('form[data-wizard]');
  if (!form) return;
  const DRAFT_KEY = 'zyra.register.draft';
  // Campos que se guardan como borrador (nunca contraseñas)
  const DRAFT_FIELDS = /^(name|location|gender|country|division|default_time|username|email|player-name|player-last_name)$/;

  function init() {
    // form-errors.js se carga después de este script: se consulta al usarlo, no al arrancar.
    const forms = {
      setError: (...a) => window.ZyraForms.setError(...a),
      focusControl: (...a) => window.ZyraForms.focusControl(...a),
    };
    const steps = Array.from(form.querySelectorAll('[data-wizard-step]'));
    const progress = form.querySelector('[data-wizard-progress]');
    const summary = form.querySelector('[data-wizard-summary]');
    let current = 0;
    let serverErrors = form.querySelectorAll('.errorlist:not([data-js-error])').length;
    let booted = false;

    form.classList.add('is-wizard');
    steps.forEach((step) => step.querySelectorAll('[data-wizard-next], [data-wizard-back]').forEach((b) => { b.hidden = false; }));

    // --- Validación ---------------------------------------------------------------------
    function fieldsOf(scope) {
      return Array.from(scope.querySelectorAll('input, select, textarea')).filter((el) => {
        if (el.type === 'hidden' || el.type === 'radio' || el.type === 'checkbox' || el.type === 'submit') return false;
        return !el.closest('[hidden]') && el.name !== 'csrfmiddlewaretoken';
      });
    }
    function controlFor(el) {
      // El botón del desplegable propio hace de campo visible
      const wrap = el.closest('.z-select');
      return wrap ? wrap.querySelector('.z-select-trigger') : el;
    }
    function messageFor(el) {
      if (el.required && !el.value.trim()) return gettext('Este campo es obligatorio.');
      if (el.type === 'email' && el.value && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(el.value.trim())) return gettext('Escribe un email válido.');
      if (el.name === 'password2') {
        const first = form.querySelector('[name=password1]');
        if (first && el.value && first.value !== el.value) return gettext('Las contraseñas no coinciden.');
      }
      return '';
    }
    function check(el) {
      const message = messageFor(el);
      forms.setError(controlFor(el), message);
      return message;
    }
    function validate(scope) {
      const bad = [];
      let required = 0;
      fieldsOf(scope).forEach((el) => {
        const message = check(el);
        if (message) {
          bad.push(controlFor(el));
          if (message === gettext('Este campo es obligatorio.')) required += 1;
        }
      });
      return { bad, allRequired: bad.length === required };
    }
    function showSummary(result) {
      const n = result.bad.length;
      summary.hidden = n === 0;
      if (!n) { summary.textContent = ''; return; }
      summary.textContent = result.allRequired
        ? interpolate(ngettext('Falta %s campo', 'Faltan %s campos', n), [n])
        : interpolate(ngettext('Revisa %s campo', 'Revisa %s campos', n), [n]);
    }

    // --- Pasos --------------------------------------------------------------------------
    function renderProgress() {
      progress.hidden = false;
      progress.textContent = '';
      const label = document.createElement('p');
      label.className = 'z-wizard-count';
      label.textContent = interpolate(gettext('Paso %s de %s'), [current + 1, steps.length]) + ' · ' + steps[current].dataset.stepTitle;
      const list = document.createElement('ol');
      steps.forEach((step, i) => {
        const li = document.createElement('li');
        li.className = i < current ? 'is-done' : i === current ? 'is-active' : '';
        if (i === current) li.setAttribute('aria-current', 'step');
        li.innerHTML = '<span class="z-wizard-dot" aria-hidden="true"></span>';
        const text = document.createElement('span');
        text.className = 'z-wizard-title';
        text.textContent = step.dataset.stepTitle;
        li.appendChild(text);
        list.appendChild(li);
      });
      progress.append(label, list);
    }
    function go(index, focusTop) {
      current = Math.max(0, Math.min(steps.length - 1, index));
      // El deslizamiento entre pasos solo al navegar, no al abrir la página (ya entra con su fundido)
      if (booted) form.classList.add('is-stepping');
      steps.forEach((step, i) => { step.hidden = i !== current; });
      renderProgress();
      if (focusTop) {
        const heading = steps[current].querySelector('h2');
        if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
        form.closest('.z-auth-card').scrollIntoView({ block: 'start', behavior: 'auto' });
        window.scrollBy(0, -80);
      }
    }
    // Usuario ya cogido: se avisa al pasar de «Tu cuenta» y al salir del campo, antes de llegar a SNP.
    const usernameUrl = form.dataset.usernameCheck;
    const usernameField = form.querySelector('[name=username]');
    const takenCache = {};
    function usernameTaken() {
      const name = usernameField && usernameField.value.trim();
      if (!usernameUrl || !name) return Promise.resolve('');
      if (Object.prototype.hasOwnProperty.call(takenCache, name)) return Promise.resolve(takenCache[name]);
      return fetch(usernameUrl + '?username=' + encodeURIComponent(name), { headers: { Accept: 'application/json' } })
        .then((r) => (r.ok ? r.json() : null))
        .then((res) => {
          const message = res && res.taken ? res.message : '';
          if (res) takenCache[name] = message;
          return message;
        })
        .catch(() => '');
    }
    function next() {
      const result = validate(steps[current]);
      showSummary(result);
      if (result.bad.length) { forms.focusControl(result.bad[0]); return; }
      if (!usernameField || !steps[current].contains(usernameField)) { go(current + 1, true); return; }
      const from = current;
      usernameTaken().then((message) => {
        if (current !== from) return;
        if (message) {
          forms.setError(controlFor(usernameField), message);
          showSummary({ bad: [usernameField], allRequired: false });
          forms.focusControl(controlFor(usernameField));
          return;
        }
        go(current + 1, true);
      });
    }

    form.addEventListener('click', (e) => {
      if (e.target.closest('[data-wizard-next]')) next();
      else if (e.target.closest('[data-wizard-back]')) { summary.hidden = true; go(current - 1, true); }
    });
    // Intro en un campo avanza de paso; solo el último paso envía el formulario
    form.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' || e.target.tagName === 'TEXTAREA' || e.target.tagName === 'BUTTON' || current === steps.length - 1) return;
      e.preventDefault();
      next();
    });
    form.addEventListener('submit', (e) => {
      for (let i = 0; i < steps.length; i += 1) {
        const wasHidden = steps[i].hidden;
        steps[i].hidden = false;
        const result = validate(steps[i]);
        if (result.bad.length) {
          e.preventDefault();
          go(i, false);
          showSummary(result);
          forms.focusControl(result.bad[0]);
          return;
        }
        steps[i].hidden = wasHidden;
      }
      if (snpNeedsCheck()) { e.preventDefault(); verifySnp(e.submitter); return; }
      try { sessionStorage.removeItem(DRAFT_KEY); } catch (err) { /* sin almacenamiento */ }
    });

    // --- Comprobación de la cuenta SNP antes de crear el club --------------------------------
    // Solo ayuda: si SNP no responde o está apagado se puede crear el equipo igualmente.
    const snpBox = form.querySelector('[data-snp-check]');
    const snpPanel = form.querySelector('[data-mode-panel="snp"]');
    const snpUser = form.querySelector('[name=snp-username]');
    const snpPass = form.querySelector('[name=snp-password]');
    let snpRun = 0;
    function snpKey() { return snpUser.value.trim() + '\n' + snpPass.value; }
    function snpNeedsCheck() {
      if (!snpBox || !snpPanel || snpPanel.hidden || !snpUser || !snpPass || !form.dataset.snpCheckUrl) return false;
      return form.dataset.snpChecked !== snpKey() && form.dataset.snpSkip !== snpKey();
    }
    function snpShow(message, skipLabel) {
      snpBox.hidden = !message;
      snpBox.textContent = message || '';
      if (skipLabel) {
        const skip = document.createElement('button');
        skip.type = 'button';
        skip.className = 'btn btn-secondary btn-sm ms-2';
        skip.textContent = skipLabel;
        skip.addEventListener('click', () => {
          form.dataset.snpSkip = snpKey();
          snpShow('');
          form.requestSubmit();
        });
        snpBox.appendChild(skip);
      }
    }
    function snpFinish(submitter, status) {
      const button = submitter || form.querySelector('button[type=submit]');
      if (button) button.disabled = false;
      if (status === 'ok') {
        form.dataset.snpChecked = snpKey();
        snpShow(gettext('Cuenta de SNP correcta. Creando tu equipo…'));
        try { sessionStorage.removeItem(DRAFT_KEY); } catch (err) { /* sin almacenamiento */ }
        form.requestSubmit(button);
      } else if (status === 'rejected') {
        snpShow('');
        forms.setError(snpPass, gettext('El usuario o la contraseña de SNP no son correctos.'));
        showSummary({ bad: [snpPass], allRequired: false });
        forms.focusControl(snpPass);
      } else if (status === 'limited') {
        snpShow(gettext('Has comprobado la cuenta demasiadas veces. Espera unos minutos o crea el equipo sin comprobar.'),
          gettext('Crear el equipo sin comprobar'));
      } else {
        snpShow(gettext('SNP no responde ahora mismo, así que no hemos podido comprobar tus datos. Puedes crear el equipo igualmente y traer tus jugadores más tarde.'),
          gettext('Crear el equipo sin comprobar'));
      }
    }
    function verifySnp(submitter) {
      const run = (snpRun += 1);
      const button = submitter || form.querySelector('button[type=submit]');
      if (button) button.disabled = true;
      snpShow(gettext('Comprobando tu cuenta de SNP… Suele tardar unos segundos.'));
      const body = new FormData();
      body.append('username', snpUser.value.trim());
      body.append('password', snpPass.value);
      const token = form.querySelector('[name=csrfmiddlewaretoken]');
      fetch(form.dataset.snpCheckUrl, { method: 'POST', body, headers: { 'X-CSRFToken': token ? token.value : '' } })
        .then((r) => r.json().catch(() => ({ status: 'down' })))
        .then((res) => {
          if (run !== snpRun) return null;
          if (res.status === 'skipped') { form.dataset.snpSkip = snpKey(); snpShow(''); if (button) button.disabled = false; form.requestSubmit(button); return null; }
          if (res.status === 'ok' || res.status === 'rejected') { snpFinish(button, res.status); return null; }
          if (res.status !== 'pending' || !res.id) { snpFinish(button, res.status === 'limited' ? 'limited' : 'down'); return null; }
          const url = form.dataset.snpCheckStatus.replace('SLC000000000000', res.id);
          const started = Date.now();
          const poll = () => {
            fetch(url, { headers: { Accept: 'application/json' } })
              .then((r) => r.json())
              .then((data) => {
                if (run !== snpRun) return;
                if (data.status === 'pending' && Date.now() - started < 80000) { setTimeout(poll, 1500); return; }
                snpFinish(button, data.status === 'pending' ? 'down' : data.status);
              })
              .catch(() => { if (run === snpRun) snpFinish(button, 'down'); });
          };
          setTimeout(poll, 1500);
          return null;
        })
        .catch(() => { if (run === snpRun) snpFinish(button, 'down'); });
    }

    // Validación al salir de un campo y al corregirlo
    function nativeOf(target) {
      if (target.classList && target.classList.contains('z-select-trigger')) return target.closest('.z-select').querySelector('select');
      return target.matches && target.matches('input, select, textarea') ? target : null;
    }
    form.addEventListener('focusout', (e) => {
      const el = nativeOf(e.target);
      if (el && el.type !== 'radio' && fieldsOf(form).indexOf(el) !== -1 && (el.value || el.dataset.touched)) {
        if (!check(el) && el === usernameField) usernameTaken().then((message) => { if (message && usernameField.value.trim()) forms.setError(controlFor(el), message); });
      }
      if (el) el.dataset.touched = '1';
    });
    form.addEventListener('input', (e) => {
      const el = nativeOf(e.target);
      if (el && controlFor(el).getAttribute('aria-invalid') === 'true') check(el);
      saveDraft();
    });
    form.addEventListener('change', (e) => {
      const el = nativeOf(e.target);
      if (el && el.tagName === 'SELECT') check(el);
      saveDraft();
    });

    // --- Borrador entre recargas (sin contraseñas) ----------------------------------------
    function saveDraft() {
      const data = {};
      Array.from(form.elements).forEach((el) => { if (el.name && DRAFT_FIELDS.test(el.name) && el.type !== 'password') data[el.name] = el.value; });
      try { sessionStorage.setItem(DRAFT_KEY, JSON.stringify(data)); } catch (err) { /* sin almacenamiento */ }
    }
    function restoreDraft() {
      if (serverErrors) return;
      let data = null;
      try { data = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null'); } catch (err) { data = null; }
      if (!data) return;
      Object.keys(data).forEach((name) => {
        const el = form.elements[name];
        if (el && el.type !== 'password' && data[name] !== '' && !(el.type === 'select-one' && el.value && name !== 'division')) {
          el.value = data[name];
          if (el.tagName === 'SELECT') el.dispatchEvent(new Event('change', { bubbles: true }));
        }
      });
    }
    // --- Arranque -----------------------------------------------------------------------
    // La estructura (pasos, progreso, botones) se monta de inmediato, antes del primer pintado, para
    // que el formulario no cambie de forma al cargar; el resto espera a los desplegables propios.
    let startStep = 0;
    if (serverErrors) {
      const firstBad = form.querySelector('.errorlist:not([data-js-error])');
      startStep = Math.max(0, steps.findIndex((s) => s.contains(firstBad)));
    }
    go(startStep, false);
    booted = true;

    setTimeout(() => {
      restoreDraft();
      if (!serverErrors) return;
      const bad = [];
      form.querySelectorAll('[aria-invalid=true]').forEach((c) => bad.push(c));
      showSummary({ bad, allRequired: false });
      const target = steps[startStep].querySelector('[aria-invalid=true]');
      if (target) forms.focusControl(target);
    }, 20);
  }

  // El script va al final del formulario: el DOM necesario ya está, se monta sin esperar.
  init();
})();
