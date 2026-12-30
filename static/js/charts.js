// Gráficos de Estadísticas e «Inicio»: se elige una columna, un partido o una temporada (ratón, toque o flechas) y su
// detalle sale debajo. La plantilla ya trae todo dibujado: aquí solo se cambia cuál está elegido.
// Contenedor [data-chart] (con «first» empieza por el primero en vez de por el último); dentro, un botón [data-chart-item] por elemento y su [data-chart-detail], en el mismo orden.
(function () {
  const STEP = { ArrowRight: 1, ArrowLeft: -1 };

  function setup(chart) {
    const items = Array.from(chart.querySelectorAll('[data-chart-item]'));
    const details = Array.from(chart.querySelectorAll('[data-chart-detail]'));
    if (!items.length) return;
    let current = -1;

    // Un solo elemento de cada gráfico entra en el orden del tabulador; el resto se recorre con las flechas.
    const choose = (index) => {
      if (index === current) return;
      current = index;
      items.forEach((item, i) => {
        item.setAttribute('aria-pressed', String(i === index));
        item.tabIndex = i === index ? 0 : -1;
      });
      details.forEach((detail, i) => { detail.hidden = i !== index; });
    };

    items.forEach((item, i) => {
      item.addEventListener('click', () => choose(i));
      item.addEventListener('pointerenter', (event) => { if (event.pointerType === 'mouse') choose(i); });
      item.addEventListener('keydown', (event) => {
        const last = items.length - 1;
        let next = i + (STEP[event.key] || 0);
        if (event.key === 'Home') next = 0;
        if (event.key === 'End') next = last;
        if (next === i && !['Home', 'End'].includes(event.key)) return;
        event.preventDefault();
        next = Math.min(Math.max(next, 0), last);
        choose(next);
        items[next].focus();
      });
    });
    choose(chart.dataset.chart === 'first' ? 0 : items.length - 1);
  }

  document.querySelectorAll('[data-chart]').forEach(setup);

  // Botones que cambian lo que se ve en la misma tarjeta: el n.º n enseña el [data-panel] n.º n.
  document.querySelectorAll('[data-switch]').forEach((box) => {
    const buttons = Array.from(box.querySelectorAll('.z-ch-switch button'));
    const panels = Array.from(box.querySelectorAll('[data-panel]'));
    buttons.forEach((button, i) => button.addEventListener('click', () => {
      buttons.forEach((other, k) => other.setAttribute('aria-pressed', String(k === i)));
      panels.forEach((panel, k) => { panel.hidden = k !== i; });
    }));
  });

  // Con muchas temporadas las columnas se deslizan (de derecha a izquierda): el borde se difumina mientras queden anteriores.
  document.querySelectorAll('.z-ch-scroll').forEach((scroller) => {
    const mark = () => {
      const hidden = scroller.scrollWidth - scroller.clientWidth - Math.abs(scroller.scrollLeft);
      scroller.classList.toggle('has-more', hidden > 4);
    };
    scroller.addEventListener('scroll', mark, { passive: true });
    new ResizeObserver(mark).observe(scroller);
  });

  // Listas largas (Compañeros): se ven las primeras y el botón de debajo enseña el resto.
  document.querySelectorAll('[data-chart-more]').forEach((list) => {
    const button = list.parentElement.querySelector('[data-chart-toggle]');
    if (!button) return;
    const extra = Array.from(list.children).slice(Number(list.dataset.chartMore));
    const show = (open) => {
      extra.forEach((row) => { row.hidden = !open; });
      button.setAttribute('aria-expanded', String(open));
      button.textContent = open ? button.dataset.less : button.dataset.more;
    };
    button.hidden = false;
    button.addEventListener('click', () => show(button.getAttribute('aria-expanded') !== 'true'));
    show(false);
  });
})();
