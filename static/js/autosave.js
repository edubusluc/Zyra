// Formularios de un solo interruptor (data-autosave): se guardan al cambiarlo, sin pulsar «Guardar».
// El servidor responde {message} a las peticiones de fetch. Si falla, el interruptor vuelve a como estaba y se dice.
// Sin JavaScript queda el botón «Guardar» de siempre.
(function () {
  const gettext = window.gettext || ((s) => s);

  document.querySelectorAll('form[data-autosave]').forEach((form) => {
    const input = form.querySelector('input[type="checkbox"]');
    const status = form.querySelector('[data-autosave-status]');
    let saved = input.checked;
    let saving = false;
    let clearing = 0;
    form.querySelector('[type="submit"]').hidden = true;

    function say(text, failed) {
      clearTimeout(clearing);
      status.textContent = text;
      status.classList.toggle('is-error', Boolean(failed));
      if (text && !failed) clearing = setTimeout(() => say(''), 4000);
    }

    // Si se vuelve a mover mientras guarda, al acabar se envía el último estado.
    async function save() {
      if (saving) return;
      saving = true;
      let message = '';
      try {
        while (input.checked !== saved) {
          const wanted = input.checked;
          const response = await fetch(form.action, {
            method: 'POST',
            body: new FormData(form),
            headers: { Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
          });
          if (!response.ok) throw new Error(String(response.status));
          message = (await response.json()).message;
          saved = wanted;
        }
        say(message);
      } catch {
        input.checked = saved;
        say(gettext('No se ha podido guardar. Vuelve a intentarlo.'), true);
      } finally {
        saving = false;
      }
    }

    input.addEventListener('change', save);
  });
})();
