// Foto de mi perfil de Amigos: al terminar de encuadrarla (js/photo-crop.js) se guarda sola. Sin JavaScript queda «Guardar foto».
(function () {
  const form = document.querySelector('[data-friend-photo]');
  const input = form?.querySelector('input[type="file"]');
  if (!input || !globalThis.bootstrap || !globalThis.DataTransfer) return;
  const save = form.querySelector('[type="submit"]');
  save.hidden = true;
  input.addEventListener('change', () => { save.hidden = !input.files.length; });
  // Al cancelar el encuadre photo-crop.js vacía el campo, así que solo se envía la foto recortada.
  document.addEventListener('hidden.bs.modal', (event) => {
    if (!event.target.classList.contains('z-crop-modal')) return;
    if (input.files.length) form.requestSubmit(); else save.hidden = true;
  });
})();
