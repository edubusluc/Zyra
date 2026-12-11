// Menú del back-office: recuerda qué grupos están abiertos (el de la página actual siempre lo está) y,
// en pantallas estrechas, abre y cierra el menú con el botón «Menú».
document.addEventListener('DOMContentLoaded', function () {
  const KEY = 'bo-nav-open';
  let saved = [];
  try { saved = JSON.parse(localStorage.getItem(KEY) || '[]'); } catch (e) { saved = []; }
  const groups = document.querySelectorAll('.bo-nav-section');
  groups.forEach((group) => {
    if (saved.includes(group.dataset.group)) group.open = true;
    group.addEventListener('toggle', () => {
      const open = Array.from(groups).filter((g) => g.open && !g.querySelector('a.is-active')).map((g) => g.dataset.group);
      try { localStorage.setItem(KEY, JSON.stringify(open)); } catch (e) { /* sin almacenamiento: no se recuerda */ }
    });
  });

  const side = document.querySelector('.bo-side');
  const button = document.querySelector('.bo-menu-toggle');
  if (!side || !button) return;
  side.classList.add('is-js');
  button.addEventListener('click', () => {
    const open = side.classList.toggle('is-open');
    button.setAttribute('aria-expanded', String(open));
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && side.classList.contains('is-open')) {
      side.classList.remove('is-open');
      button.setAttribute('aria-expanded', 'false');
      button.focus();
    }
  });
});
