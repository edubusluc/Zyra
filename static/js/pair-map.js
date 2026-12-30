// «Mapa de parejas» (includes/pair_map.html): al pasar el ratón, pulsar o moverse con las flechas por la cuadrícula, la pareja
// elegida sale debajo con su balance y su enlace. La lista de móvil no lo necesita: la mueve charts.js ([data-switch]).
(function () {
  document.querySelectorAll('[data-pair-map]').forEach((map) => {
    const rows = Array.from(map.querySelectorAll('.z-map-row'));
    const columns = Array.from(map.querySelectorAll('.z-map-col'));
    const cells = Array.from(map.querySelectorAll('.z-map button'));
    const detail = map.querySelector('.z-map-detail');
    const size = rows.length;
    if (!cells.length) return;

    // La diagonal (cada jugador consigo mismo) no tiene botón: cada fila lleva uno menos que columnas hay.
    const place = (cell) => {
      const i = cells.indexOf(cell);
      const row = Math.floor(i / (size - 1));
      const column = i % (size - 1);
      return { row, column: column + (column >= row ? 1 : 0) };
    };
    const inside = (i) => i >= 0 && i < size;
    const at = (row, column) => {
      if (row === column || !inside(row) || !inside(column)) return null;
      return cells[row * (size - 1) + column - (column > row ? 1 : 0)];
    };
    // La siguiente casilla en esa dirección, saltando la diagonal.
    const next = (cell, down, right) => {
      const { row, column } = place(cell);
      return at(row + down, column + right) || at(row + 2 * down, column + 2 * right);
    };

    let current = null;
    const choose = (cell) => {
      if (cell === current) return;
      if (current) { current.setAttribute('aria-pressed', 'false'); current.tabIndex = -1; }
      current = cell;
      cell.setAttribute('aria-pressed', 'true');
      cell.tabIndex = 0;
      const { row, column } = place(cell);
      rows.forEach((name, i) => name.classList.toggle('is-on', i === row));
      columns.forEach((name, i) => name.classList.toggle('is-on', i === column));
      const pair = [rows[row].dataset, rows[column].dataset];
      const balance = cell.textContent;
      detail.querySelector('.z-ch-figure').textContent = balance || '—';
      detail.querySelector('strong').textContent = pair.map((p) => p.name).join(' / ');
      detail.querySelector('small').textContent = [balance ? '' : map.dataset.untried, pair.map((p) => p.position).filter(Boolean).join(' / ')]
        .filter(Boolean).join(' · ');
      const link = detail.querySelector('a');
      link.hidden = !balance;
      link.href = `${map.dataset.url}?p1=${encodeURIComponent(pair[0].id)}&p2=${encodeURIComponent(pair[1].id)}`;
    };

    const STEPS = { ArrowRight: [0, 1], ArrowLeft: [0, -1], ArrowDown: [1, 0], ArrowUp: [-1, 0] };
    cells.forEach((cell) => {
      cell.addEventListener('click', () => choose(cell));
      cell.addEventListener('pointerenter', (event) => { if (event.pointerType === 'mouse') choose(cell); });
      cell.addEventListener('keydown', (event) => {
        if (!STEPS[event.key]) return;
        event.preventDefault();
        const target = next(cell, ...STEPS[event.key]);
        if (!target) return;
        choose(target);
        target.focus();
      });
    });
    choose(cells.find((cell) => cell.textContent) || cells[0]);
    detail.hidden = false;
  });
})();
