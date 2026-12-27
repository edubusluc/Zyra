// Botones que copian un enlace ([data-copy], junto a su <input>): los del enlace de invitación al equipo y los de Amigos.
document.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-copy]');
  if (!button) return;
  try {
    await navigator.clipboard.writeText(button.dataset.copy);
  } catch {
    // Sin permiso para el portapapeles: queda seleccionado para copiarlo a mano.
    button.parentElement.querySelector('input').select();
    return;
  }
  button.textContent = gettext('Copiado');
});
