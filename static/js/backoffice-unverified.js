// Emails sin confirmar: el plazo del aviso se escribe una sola vez arriba y se copia a cada fila al enviar,
// y «Eliminar» abre un único popup donde se escribe el nombre de la cuenta (un solo campo en la página, no uno por fila).
document.addEventListener('DOMContentLoaded', function () {
  const days = document.querySelector('[data-notice-days]');
  if (days) {
    document.addEventListener('submit', (event) => {
      const copy = event.target.querySelector?.('[data-notice-days-copy]');
      if (copy && days.value) copy.value = days.value;
    }, true);
  }
  const modalEl = document.getElementById('deleteAccountModal');
  if (!modalEl || !globalThis.bootstrap) return;
  const form = modalEl.querySelector('form');
  const input = modalEl.querySelector('#delete-typed-target');
  document.addEventListener('click', (event) => {
    const trigger = event.target.closest?.('[data-delete-account]');
    if (!trigger) return;
    form.action = trigger.dataset.action;
    modalEl.querySelector('[data-delete-name]').textContent = trigger.dataset.name;
    input.value = '';
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
  });
  modalEl.addEventListener('shown.bs.modal', () => input.focus());
});
