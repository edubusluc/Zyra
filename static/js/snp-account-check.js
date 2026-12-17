// Cuenta SNP del capitán (página «Cuenta SNP», también la que abre la app): al guardar un usuario y una contraseña
// nuevos se comprueba antes con SNP (mismas rutas que el registro: snp_login_check y su estado) para no guardar una
// cuenta que fallará. Es solo una ayuda: si SNP no responde se puede guardar sin comprobar. Con la contraseña vacía
// (se mantiene la guardada) no hay nada que comprobar.
(function () {
  'use strict';
  const form = document.querySelector('form[data-snp-account-check]');
  if (!form) return;
  const user = form.querySelector('[name=username]');
  const pass = form.querySelector('[name=password]');
  const box = form.querySelector('[data-snp-check]');
  if (!user || !pass || !box || !form.dataset.snpCheckUrl) return;
  const text = (s) => (typeof globalThis.gettext === 'function' ? globalThis.gettext(s) : s);
  const key = () => user.value.trim() + '\n' + pass.value;
  let busy = null;

  function show(message, options = {}) {
    box.hidden = !message;
    box.replaceChildren();
    box.className = 'alert small mb-3 ' + (options.error ? 'alert-danger' : 'alert-info');
    if (!message) return;
    if (options.busy) {
      const spinner = document.createElement('span');
      spinner.className = 'spinner-border spinner-border-sm me-2';
      spinner.setAttribute('aria-hidden', 'true');
      box.append(spinner);
    }
    box.append(message);
    if (options.skipLabel) {
      const skip = document.createElement('button');
      skip.type = 'button';
      skip.className = 'btn btn-secondary btn-sm ms-2';
      skip.textContent = options.skipLabel;
      skip.addEventListener('click', () => {
        form.dataset.snpSkip = key();
        show('');
        form.requestSubmit();
      });
      box.append(skip);
    }
  }
  function idle() {
    if (!busy) return;
    busy.button.innerHTML = busy.html;
    busy.button.disabled = false;
    busy = null;
  }
  function working(button) {
    show(text('Comprobando tu cuenta de SNP… Suele tardar unos segundos.'), { busy: true });
    if (!button) return;
    busy = { button, html: button.innerHTML };
    button.disabled = true;
    button.textContent = text('Comprobando tu cuenta de SNP…');
  }
  const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
  async function post() {
    const body = new FormData();
    body.append('username', user.value.trim());
    body.append('password', pass.value);
    const token = form.querySelector('[name=csrfmiddlewaretoken]');
    const response = await fetch(form.dataset.snpCheckUrl, { method: 'POST', body, headers: { 'X-CSRFToken': token ? token.value : '' } });
    return response.json().catch(() => ({ status: 'down' }));
  }
  async function poll(id) {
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
  async function status() {
    const res = await post();
    if (res.status === 'pending' && res.id) return poll(res.id);
    return ['ok', 'rejected', 'skipped', 'limited'].includes(res.status) ? res.status : 'down';
  }
  function clearError() {
    pass.classList.remove('is-invalid');
    pass.removeAttribute('aria-invalid');
  }

  form.addEventListener('input', (e) => {
    if (e.target === user || e.target === pass) { clearError(); show(''); }
  });
  form.addEventListener('submit', (event) => {
    if (!user.value.trim() || !pass.value) return;
    const current = key();
    if (form.dataset.snpChecked === current || form.dataset.snpSkip === current || busy) {
      if (busy) event.preventDefault();
      return;
    }
    event.preventDefault();
    const submitter = event.submitter || form.querySelector('button[type=submit]');
    working(submitter);
    status().catch(() => 'down').then((result) => {
      idle();
      if (current !== key()) return; // lo escrito cambió mientras tanto
      if (result === 'ok' || result === 'skipped') {
        form.dataset[result === 'ok' ? 'snpChecked' : 'snpSkip'] = current;
        show(result === 'ok' ? text('Cuenta de SNP correcta.') : '');
        form.requestSubmit(submitter);
      } else if (result === 'rejected') {
        show(text('El usuario o la contraseña de SNP no son correctos.'), { error: true });
        pass.classList.add('is-invalid');
        pass.setAttribute('aria-invalid', 'true');
        pass.focus();
      } else {
        show(result === 'limited'
          ? text('Has comprobado la cuenta demasiadas veces. Espera unos minutos o guárdala sin comprobar.')
          : text('SNP no responde ahora mismo, así que no hemos podido comprobar tus datos. Puedes guardarla igualmente.'),
        { skipLabel: text('Guardar sin comprobar') });
      }
    }).catch(() => idle());
  });
}());
