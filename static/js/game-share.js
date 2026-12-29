// «Por número de partido» de la ficha (includes/game_share.html): al pasar el ratón o enfocar una fila, o un sector del
// anillo, se resalta ese partido y el centro muestra su recuento y porcentaje.
(function () {
  document.querySelectorAll('[data-game-share]').forEach((box) => {
    const mid = box.querySelector('[data-gs-mid]');
    if (!mid || !box.querySelector('.st-gs-seg')) return;
    const original = Array.from(mid.childNodes);
    const show = (n) => {
      box.classList.toggle('is-dim', n !== null);
      box.querySelectorAll('.st-gs-seg').forEach((s) => s.classList.toggle('is-on', s.dataset.n === n));
      box.querySelectorAll('.z-ch-game').forEach((row) => row.classList.toggle('is-on', n !== null && row.dataset.n === n));
      const row = n === null ? null : box.querySelector(`.z-ch-game[data-n="${n}"]`);
      if (!row) { mid.replaceChildren(...original); return; }
      const count = document.createElement('b');
      count.textContent = row.dataset.center;
      const label = document.createElement('small');
      label.textContent = row.dataset.centerLabel;
      mid.replaceChildren(count, label);
    };
    box.querySelectorAll('.st-gs-seg, .z-ch-game[data-n]').forEach((el) => {
      el.addEventListener('mouseenter', () => show(el.dataset.n));
      el.addEventListener('mouseleave', () => show(null));
      el.addEventListener('focus', () => show(el.dataset.n));
      el.addEventListener('blur', () => show(null));
      // Safari no da el foco a un botón al pulsarlo.
      el.addEventListener('click', () => show(el.dataset.n));
    });
  });
})();
