// «i» de las tarjetas de estadísticas: con el ratón o el foco sale la explicación (CSS, atributo data-tip);
// al pulsar (móvil) se abre y se cierra, y al pulsar fuera se cierra.
(function () {
  const closeAll = () => document.querySelectorAll('.z-tip.is-open').forEach((t) => {
    t.classList.remove('is-open');
    t.setAttribute('aria-expanded', 'false');
  });
  // Una tarjeta animada o con desenfoque pasa a ser la referencia de lo fijo que lleva dentro: se mide dónde queda su cero.
  function fixedOrigin(tip) {
    const probe = document.createElement('span');
    probe.style.cssText = 'position:fixed;top:0;left:0';
    tip.append(probe);
    const { top } = probe.getBoundingClientRect();
    probe.remove();
    return top;
  }
  document.querySelectorAll('.z-tip').forEach((tip) => {
    tip.addEventListener('click', (e) => {
      e.stopPropagation();
      const open = !tip.classList.contains('is-open');
      closeAll();
      // En móvil el globo es fijo y ancho: se coloca justo debajo del «i» pulsado.
      tip.style.setProperty('--tip-y', `${Math.round(tip.getBoundingClientRect().bottom + 8 - fixedOrigin(tip))}px`);
      tip.classList.toggle('is-open', open);
      tip.setAttribute('aria-expanded', String(open));
    });
  });
  document.addEventListener('click', closeAll);
  window.addEventListener('scroll', closeAll, { passive: true });
})();
