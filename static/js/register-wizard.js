// Registro de club por pasos (Competición, Tu equipo, Tu cuenta y Tu jugador).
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
    const root = form.closest('[data-register]');
    const steps = Array.from(form.querySelectorAll('[data-wizard-step]'));
    const progress = form.querySelector('[data-wizard-progress]');
    const summary = form.querySelector('[data-wizard-summary]');
    let current = 0;
    let serverErrors = form.querySelectorAll('.errorlist:not([data-js-error])').length;
    let booted = false;

    form.classList.add('is-wizard');
    steps.forEach((step) => step.querySelectorAll('[data-wizard-next], [data-wizard-back]').forEach((b) => { b.hidden = false; }));

    // --- Validación ---------------------------------------------------------------------
    const radiosOf = (name) => Array.from(form.querySelectorAll(`input[type=radio][name="${name}"]`)).filter((el) => !el.disabled);
    // Los campos de texto y, de cada grupo de opciones obligatorio, la primera que se puede elegir
    function fieldsOf(scope) {
      return Array.from(scope.querySelectorAll('input, select, textarea')).filter((el) => {
        if (el.type === 'hidden' || el.type === 'checkbox' || el.type === 'submit' || el.closest('[hidden]')) return false;
        return el.type !== 'radio' || (el.required && radiosOf(el.name)[0] === el);
      });
    }
    function messageFor(el) {
      if (el.type === 'radio') return radiosOf(el.name).some((option) => option.checked) ? '' : gettext('Elige una opción.');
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
      forms.setError(el, message);
      return message;
    }
    // Contraseña: la lista de requisitos ya no es solo informativa. Longitud, «no solo números» y coincidencia se leen
    // aquí; «no se parece a tu usuario» y «no es común» los responde el servidor (si aún no ha contestado, no bloquea:
    // el servidor lo vuelve a comprobar al crear la cuenta).
    function passwordFailsRules(scope) {
      const rules = scope.querySelector('.z-password-rules');
      const field = scope.querySelector('[name=password1]');
      if (!rules || !field || !field.value) return null;
      const local = ['length', 'numeric', 'match'];
      const failing = Array.from(rules.querySelectorAll('[data-rule]')).some((li) => (
        local.includes(li.dataset.rule) ? !li.classList.contains('is-ok') : li.classList.contains('is-bad')));
      return failing ? field : null;
    }
    function validate(scope) {
      const bad = [];
      let required = 0;
      fieldsOf(scope).forEach((el) => {
        const message = check(el);
        if (message) {
          bad.push(el);
          if (message === gettext('Este campo es obligatorio.') || el.type === 'radio') required += 1;
        }
      });
      const weak = passwordFailsRules(scope);
      if (weak && !bad.includes(weak)) {
        forms.setError(weak, gettext('La contraseña no cumple todos los requisitos de la lista.'));
        bad.push(weak);
      }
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
    // Un paso ya hecho es un botón para volver a él
    function renderProgress() {
      progress.hidden = false;
      const list = document.createElement('ol');
      steps.forEach((step, i) => {
        const button = document.createElement('button');
        const number = document.createElement('span');
        const title = document.createElement('b');
        button.type = 'button';
        button.disabled = i >= current;
        button.className = i < current ? 'is-done' : '';
        if (i === current) button.setAttribute('aria-current', 'step');
        if (i < current) number.innerHTML = '<i class="fa-solid fa-check" aria-hidden="true"></i>';
        else number.textContent = i + 1;
        title.textContent = step.dataset.stepTitle;
        button.append(number, title);
        button.addEventListener('click', () => { summary.hidden = true; go(i, true); });
        const li = document.createElement('li');
        li.append(button);
        list.append(li);
      });
      const count = document.createElement('p');
      count.className = 'visually-hidden';
      count.textContent = interpolate(gettext('Paso %s de %s'), [current + 1, steps.length]);
      progress.replaceChildren(count, list);
    }
    // «Siguiente: Tu cuenta»: el botón nombra el paso al que lleva (el destino se oculta en móvil estrecho con CSS).
    steps.forEach((step, i) => {
      const nextButton = step.querySelector('[data-wizard-next]');
      if (!nextButton || !steps[i + 1]) return;
      const label = document.createElement('span');
      label.textContent = nextButton.textContent.trim();
      const destination = document.createElement('span');
      destination.className = 'z-next-dest';
      destination.textContent = ': ' + steps[i + 1].dataset.stepTitle;
      nextButton.replaceChildren(label, destination);
    });
    // El resumen de errores vive en la barra de acciones del paso actual: así se ve aunque el paso sea largo
    // y el botón pulsado esté abajo (WCAG 4.1.3: sigue siendo role="alert").
    function placeSummary() {
      const bar = steps[current].querySelector('.z-wizard-actions');
      if (bar && summary.parentNode !== bar) bar.prepend(summary);
    }
    function go(index, focusTop) {
      current = Math.max(0, Math.min(steps.length - 1, index));
      // El deslizamiento entre pasos solo al navegar, no al abrir la página (ya entra con su fundido)
      if (booted) form.classList.add('is-stepping');
      steps.forEach((step, i) => { step.hidden = i !== current; });
      root.dataset.step = current;
      form.dispatchEvent(new CustomEvent('wizard:step'));
      placeSummary();
      renderProgress();
      if (focusTop) {
        // Arriba del todo y con el cursor en el primer campo del paso, listo para escribir.
        window.scrollTo(0, 0);
        const first = [...steps[current].querySelectorAll('input, textarea')]
          .find((el) => !['hidden', 'radio', 'checkbox', 'file', 'button', 'submit'].includes(el.type) && el.offsetParent !== null);
        const heading = steps[current].querySelector('h2');
        if (first) first.focus({ preventScroll: true });
        else if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
      }
    }
    // Usuario o email ya cogidos: se avisa al pasar de «Tu cuenta» y al salir del campo, antes de llegar a SNP.
    const usernameUrl = form.dataset.usernameCheck;
    const usernameField = form.querySelector('[name=username]');
    const emailField = form.querySelector('[name=email]');
    const takenCache = {};
    // Devuelve {username, email}: el aviso de cada campo (vacío si está libre).
    function accountTaken() {
      const name = usernameField?.value.trim() || '';
      const email = emailField?.value.trim() || '';
      const none = { username: '', email: '' };
      if (!usernameUrl || (!name && !email)) return Promise.resolve(none);
      const key = name + '\n' + email;
      if (Object.hasOwn(takenCache, key)) return Promise.resolve(takenCache[key]);
      return fetch(usernameUrl + '?username=' + encodeURIComponent(name) + '&email=' + encodeURIComponent(email), { headers: { Accept: 'application/json' } })
        .then((r) => (r.ok ? r.json() : null))
        .then((res) => {
          if (!res) return none;
          const result = { username: res.taken ? res.message : '', email: res.email_taken ? res.email_message : '' };
          takenCache[key] = result;
          return result;
        })
        .catch(() => none);
    }
    // Pinta los avisos de ``taken`` y devuelve el primer campo con aviso (o null).
    function showTaken(taken) {
      const fields = [[usernameField, taken.username], [emailField, taken.email]].filter(([field, message]) => field && message);
      fields.forEach(([field, message]) => forms.setError(field, message));
      if (!fields.length) return null;
      showSummary({ bad: fields.map(([field]) => field), allRequired: false });
      return fields[0][0];
    }
    function warnIfTaken() {
      accountTaken().then((taken) => {
        if (usernameField?.value.trim() && taken.username) forms.setError(usernameField, taken.username);
        if (emailField?.value.trim() && taken.email) forms.setError(emailField, taken.email);
      }).catch(() => {});
    }
    // «No se parece a tu usuario» y «no es común» los responde el servidor: se espera su respuesta antes de dejar avanzar
    // (si no contesta, no se bloquea: se vuelve a comprobar al crear la cuenta).
    function serverPasswordProblem() {
      const rules = steps[current].querySelector('.z-password-rules');
      const field = steps[current].querySelector('[name=password1]');
      if (!rules || !field || !field.value || !rules.dataset.passwordCheck) return Promise.resolve(null);
      const data = new FormData();
      data.append('password', field.value);
      ['username', 'email'].forEach((name) => {
        const input = form.querySelector(`[name=${name}]`);
        if (input && input.value) data.append(name, input.value);
      });
      const token = form.querySelector('[name=csrfmiddlewaretoken]');
      return fetch(rules.dataset.passwordCheck, { method: 'POST', body: data, headers: { 'X-CSRFToken': token ? token.value : '' } })
        .then((r) => (r.ok ? r.json() : null))
        .then((res) => {
          if (!res) return null;
          [['similar', res.similar], ['common', res.common]].forEach(([rule, ok]) => {
            const li = rules.querySelector(`[data-rule="${rule}"]`);
            if (!li) return;
            li.classList.toggle('is-ok', ok === true);
            li.classList.toggle('is-bad', ok === false);
          });
          return res.similar === false || res.common === false ? field : null;
        })
        .catch(() => null);
    }
    function next() {
      const result = validate(steps[current]);
      showSummary(result);
      if (result.bad.length) { forms.focusControl(result.bad[0]); return; }
      if (!usernameField || !steps[current].contains(usernameField)) { go(current + 1, true); return; }
      const from = current;
      Promise.all([accountTaken(), serverPasswordProblem()]).then(([taken, weak]) => {
        if (current !== from) return;
        const first = showTaken(taken);
        if (weak) {
          // Se avisa aquí, en el paso de la contraseña, y no al crear el equipo tres pasos después.
          forms.setError(weak, gettext('La contraseña no cumple todos los requisitos de la lista.'));
          showSummary({ bad: [weak].concat(first ? [first] : []), allRequired: false });
        }
        const target = first || weak;
        if (target) { forms.focusControl(target); return; }
        go(current + 1, true);
      }).catch(() => {});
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
      if (usernameUrl && usernameField) {
        const key = (usernameField.value.trim() || '') + '\n' + (emailField?.value.trim() || '');
        if (!Object.hasOwn(takenCache, key)) {
          e.preventDefault();
          const submitter = e.submitter;
          accountTaken().then(() => form.requestSubmit(submitter)).catch(() => {});
          return;
        }
        const first = showTaken(takenCache[key]);
        if (first) {
          e.preventDefault();
          go(steps.findIndex((step) => step.contains(first)), false);
          forms.focusControl(first);
          return;
        }
      }
      if (snpNeedsCheck()) { e.preventDefault(); verifySnp(e.submitter); return; }
      try { sessionStorage.removeItem(DRAFT_KEY); } catch (err) { /* sin almacenamiento */ }
    });

    // --- Comprobación de la cuenta SNP antes de crear el club --------------------------------
    // Empieza al salir de los campos de SNP (así suele estar lista al pulsar «Crear equipo») o al enviar. El
    // formulario sigue editable mientras tanto; solo es una ayuda: sin comprobar se puede crear el equipo igualmente.
    const snpBox = form.querySelector('[data-snp-check]');
    const snpPanel = form.querySelector('[data-mode-panel="snp"]');
    const snpUser = form.querySelector('[name=snp-username]');
    const snpPass = form.querySelector('[name=snp-password]');
    let snpState = null;
    let snpBusyButton = null;
    function snpActive() {
      return Boolean(snpBox && snpPanel && !snpPanel.hidden && snpUser && snpPass && form.dataset.snpCheckUrl);
    }
    function snpKey() { return snpUser.value.trim() + '\n' + snpPass.value; }
    function snpNeedsCheck() {
      return snpActive() && form.dataset.snpChecked !== snpKey() && form.dataset.snpSkip !== snpKey();
    }
    function snpShow(message, options = {}) {
      snpBox.hidden = !message;
      snpBox.replaceChildren();
      if (!message) return;
      if (options.busy) {
        const spinner = document.createElement('span');
        spinner.className = 'spinner-border spinner-border-sm me-2';
        spinner.setAttribute('aria-hidden', 'true');
        snpBox.append(spinner);
      }
      snpBox.append(message);
      if (options.skipLabel) {
        const skip = document.createElement('button');
        skip.type = 'button';
        skip.className = 'btn btn-secondary btn-sm ms-2';
        skip.textContent = options.skipLabel;
        skip.addEventListener('click', () => {
          form.dataset.snpSkip = snpKey();
          snpShow('');
          form.requestSubmit();
        });
        snpBox.append(skip);
      }
    }
    function snpButtonBusy(button) {
      snpButtonIdle();
      if (!button) return;
      snpBusyButton = { button, html: button.innerHTML };
      button.disabled = true;
      button.textContent = gettext('Comprobando tu cuenta de SNP…');
    }
    function snpButtonIdle() {
      if (!snpBusyButton) return;
      snpBusyButton.button.innerHTML = snpBusyButton.html;
      snpBusyButton.button.disabled = false;
      snpBusyButton = null;
    }
    function pause(ms) { return new Promise((resolve) => { setTimeout(resolve, ms); }); }
    async function postSnpCheck() {
      const body = new FormData();
      body.append('username', snpUser.value.trim());
      body.append('password', snpPass.value);
      const token = form.querySelector('[name=csrfmiddlewaretoken]');
      const response = await fetch(form.dataset.snpCheckUrl, { method: 'POST', body, headers: { 'X-CSRFToken': token ? token.value : '' } });
      return response.json().catch(() => ({ status: 'down' }));
    }
    async function pollSnpCheck(id) {
      const url = form.dataset.snpCheckStatus.replace('SLC000000000000', id);
      const started = Date.now();
      while (Date.now() - started < 80000) {
        await pause(1500);
        const response = await fetch(url, { headers: { Accept: 'application/json' } });
        const data = await response.json();
        if (data.status !== 'pending') return data.status;
      }
      return 'down';
    }
    // Resultado de la comprobación: ok, rejected, skipped, limited o down (cualquier otra cosa o fallo).
    async function snpStatus() {
      const res = await postSnpCheck();
      if (res.status === 'pending' && res.id) return pollSnpCheck(res.id);
      return ['ok', 'rejected', 'skipped', 'limited'].includes(res.status) ? res.status : 'down';
    }
    // Pinta el resultado de ``state`` (si sigue siendo la comprobación vigente); ``submitting``: se pidió al enviar.
    function snpSettled(state, submitting) {
      if (state !== snpState) return;
      snpButtonIdle();
      const { status } = state;
      if (status === 'ok' || status === 'skipped') {
        form.dataset[status === 'ok' ? 'snpChecked' : 'snpSkip'] = state.key;
        snpShow(status === 'ok' ? gettext('Cuenta de SNP correcta.') : '');
        if (submitting) form.requestSubmit();
      } else if (status === 'rejected') {
        snpShow('');
        forms.setError(snpPass, gettext('El usuario o la contraseña de SNP no son correctos.'));
        showSummary({ bad: [snpPass], allRequired: false });
        if (submitting) forms.focusControl(snpPass);
      } else {
        const limited = status === 'limited';
        snpShow(limited
          ? gettext('Has comprobado la cuenta demasiadas veces. Espera unos minutos o crea el equipo sin comprobar.')
          : gettext('SNP no responde ahora mismo, así que no hemos podido comprobar tus datos. Puedes crear el equipo igualmente y traer tus jugadores más tarde.'),
        { skipLabel: gettext('Crear el equipo sin comprobar') });
      }
    }
    // La comprobación vigente para lo escrito (se reutiliza si ya se pidió con los mismos datos).
    function snpCheckFor() {
      if (snpState?.key === snpKey()) return snpState;
      const state = { key: snpKey(), status: 'pending' };
      snpState = state;
      state.promise = snpStatus().catch(() => 'down').then((status) => {
        state.status = status;
        state.settled = true;
        return state;
      });
      state.promise.then((done) => snpSettled(done, Boolean(done.submitting)));
      return state;
    }
    function snpWorking() { snpShow(gettext('Comprobando tu cuenta de SNP… Suele tardar unos segundos.'), { busy: true }); }
    function verifySnp(submitter) {
      const state = snpCheckFor();
      if (state.settled) { state.submitting = true; snpSettled(state, true); return; }
      state.submitting = true;
      snpWorking();
      snpButtonBusy(submitter || form.querySelector('button[type=submit]'));
    }
    // Al salir de los campos de SNP con los dos rellenos se empieza a comprobar sin esperar al envío.
    form.addEventListener('focusout', (e) => {
      if (![snpUser, snpPass].includes(e.target) || !snpUser.value.trim() || !snpPass.value || !snpNeedsCheck()) return;
      if (snpState?.key !== snpKey()) { snpCheckFor(); snpWorking(); }
    });
    // Si cambian los datos, la comprobación anterior ya no vale y el botón vuelve a estar disponible.
    form.addEventListener('input', (e) => {
      if (![snpUser, snpPass].includes(e.target) || !snpState || snpState.key === snpKey()) return;
      snpState = null;
      snpButtonIdle();
      snpShow('');
    });

    // Validación al salir de un campo y al corregirlo
    function nativeOf(target) {
      return target.matches && target.matches('input, select, textarea') ? target : null;
    }
    form.addEventListener('focusout', (e) => {
      const el = nativeOf(e.target);
      if (el && el.type !== 'radio' && fieldsOf(form).includes(el) && (el.value || el.dataset.touched)) {
        if (!check(el) && (el === usernameField || el === emailField)) warnIfTaken();
      }
      if (el) el.dataset.touched = '1';
    });
    // El aviso de la barra se quita al corregir el último campo
    function clearSummary() {
      if (!steps[current].querySelector('.errorlist')) summary.hidden = true;
    }
    form.addEventListener('input', (e) => {
      const el = nativeOf(e.target);
      if (el && el.getAttribute('aria-invalid') === 'true') check(el);
      clearSummary();
      saveDraft();
    });
    form.addEventListener('change', (e) => {
      const el = nativeOf(e.target);
      if (el && el.type === 'radio' && el.required) check(radiosOf(el.name)[0]);
      clearSummary();
      saveDraft();
    });

    // --- Borrador entre recargas (sin contraseñas) ----------------------------------------
    function saveDraft() {
      const data = {};
      Array.from(form.elements).forEach((el) => { if (DRAFT_FIELDS.test(el.name) && el.type !== 'password' && (el.type !== 'radio' || el.checked)) data[el.name] = el.value; });
      try { sessionStorage.setItem(DRAFT_KEY, JSON.stringify(data)); } catch (err) { /* sin almacenamiento */ }
    }
    function restoreDraft() {
      if (serverErrors) return;
      let data = null;
      try { data = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null'); } catch (err) { data = null; }
      if (!data) return;
      Object.keys(data).forEach((name) => {
        const option = radiosOf(name).find((radio) => radio.value === data[name]);
        const el = form.elements[name];
        if (option) option.checked = true;
        else if (el instanceof HTMLInputElement && el.type !== 'password' && data[name] !== '') el.value = data[name];
      });
      form.dispatchEvent(new Event('change'));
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
