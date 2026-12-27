// Gráficos de Rendimiento (Chart.js + chart-style.js): la curva media de la comparativa, el pulso de un partido con sus sets,
// los puntos de «Partido a partido» y las dos curvas de «Comparar», que cambia sin recargar al marcar otro partido.
(function () {
  if (typeof Chart === 'undefined') return;
  const LIME = '#B4F100';
  const LIGHT = '#D5D8CD';
  const DANGER = '#FF5C63';
  const MUTED = '#B4B7AD';
  const GRID = 'rgba(180, 183, 173, .16)';
  const COLORS = { won: LIME, lost: DANGER, '': LIGHT };
  const read = (id) => JSON.parse(document.getElementById(id)?.textContent || 'null');
  const slot = (name, root = document) => root.querySelector(`[data-chart="${name}"] canvas`);
  const minutes = (n) => `${Math.round(n)} min`;

  const pulseScale = () => ({
    grid: { display: true, color: GRID },
    ticks: { color: MUTED, maxTicksLimit: 6, stepSize: 20, font: { weight: 500, size: 12 } },
  });
  const minuteScale = (max) => ({
    type: 'linear', min: 0, max,
    ticks: { color: MUTED, maxTicksLimit: 6, stepSize: 30, maxRotation: 0, font: { weight: 500, size: 12 }, callback: minutes },
  });
  const line = (label, points, color, extra) => ({
    label, data: points.map(([x, y]) => ({ x, y })), borderColor: color, borderWidth: 2.5, pointRadius: 0, pointHoverRadius: 5,
    tension: 0.25, spanGaps: false, ...extra,
  });
  const base = (extra) => ({
    responsive: true, maintainAspectRatio: false, animation: { duration: 0 }, interaction: { mode: 'nearest', axis: 'x', intersect: false }, ...extra,
  });
  // El relleno es liso: con el degradado común se leería como intensidad.
  const tooltip = (title) => ({
    zAreaGradient: false,
    legend: { display: false },
    tooltip: { callbacks: { title, label: (item) => ` ${item.dataset.label}: ${Math.round(item.parsed.y)}` } },
  });
  const draw = (canvas, config) => new Chart(canvas, config);
  // Un resumen legible para quien no ve el gráfico: con cientos de puntos no sirve leerlos todos.
  function describe(canvas, text) {
    const box = canvas.parentElement;
    box.setAttribute('aria-label', `${box.getAttribute('aria-label')}. ${text}`);
    delete box.dataset.zTitle;
    box.dataset.zSummary = box.getAttribute('aria-label');
  }
  const keepSummary = {
    id: 'zSummary',
    afterUpdate(chart) {
      const box = chart.canvas.parentElement;
      if (box?.dataset.zSummary) box.setAttribute('aria-label', box.dataset.zSummary);
    },
  };

  // Tramos sobre la curva (sets, o inicio, mitad y final): una línea entre ellos y encima su nombre y su pulso medio.
  const segments = (list, strong) => ({
    id: 'zSegments',
    afterDatasetsDraw(chart) {
      const { ctx, chartArea: area, scales: { x } } = chart;
      let start = x.min;
      ctx.save();
      ctx.textAlign = 'center';
      list.forEach((part, i) => {
        const left = x.getPixelForValue(start);
        const right = x.getPixelForValue(Math.min(part.end, x.max));
        const middle = (left + right) / 2;
        ctx.fillStyle = '#F4F5F1';
        ctx.font = "400 20px 'Anton', sans-serif";
        if (part.pulse) ctx.fillText(part.pulse, middle, area.top - 24);
        ctx.fillStyle = MUTED;
        ctx.font = "500 13px 'Archivo', sans-serif";
        if (right - left > 34) ctx.fillText(part.label, middle, area.top - 7);
        if (i < list.length - 1) {
          ctx.fillStyle = strong ? 'rgba(244, 245, 241, .8)' : GRID;
          ctx.fillRect(Math.round(right), area.top, strong ? 1.5 : 1, area.height);
        }
        start = part.end;
      });
      ctx.restore();
    },
  });

  function comparison(data) {
    const lines = slot('lines');
    if (lines) {
      const bins = data.lines.competitive.length;
      const third = bins / 3;
      const phase = (i) => data.phases[Math.min(2, Math.floor(i / third))];
      const points = (values) => values.map((y, i) => [i, y]);
      const parts = data.phases.map((label, i) => ({ label, end: third * (i + 1) }));
      describe(lines, `${gettext('Competitivo')}: ${Math.round(data.means.competitive)}. ${gettext('Amistoso')}: ${Math.round(data.means.friendly)}`);
      draw(lines, {
        type: 'line',
        plugins: [segments(parts, false), keepSummary],
        data: { datasets: [
          line(gettext('Competitivo'), points(data.lines.competitive), LIME, { fill: { target: 1, above: 'rgba(180, 241, 0, .14)', below: 'rgba(213, 216, 205, .12)' } }),
          line(gettext('Amistoso'), points(data.lines.friendly), LIGHT),
        ] },
        options: base({
          layout: { padding: { top: 24 } },
          interaction: { mode: 'index', intersect: false },
          scales: { y: pulseScale(), x: { type: 'linear', min: 0, max: bins - 1, display: false } },
          plugins: tooltip((items) => phase(items[0].parsed.x)),
        }),
      });
    }
    const dots = slot('dots');
    if (dots) dotPlot(dots, data);
  }

  // Los que coinciden en pulso se apilan para que se vean todos.
  function dotPlot(canvas, data) {
    const rows = { competitive: 3, friendly: 1 };
    const stacked = {};
    const points = data.dots.map((dot) => {
      const key = `${dot.side}-${Math.round(dot.pulse / 2)}`;
      stacked[key] = (stacked[key] || 0) + 1;
      return { x: dot.pulse, y: rows[dot.side] + (stacked[key] - 1) * 0.36, dot };
    });
    const averages = {
      id: 'zAverages',
      beforeDatasetsDraw(chart) {
        const { ctx, scales: { x, y } } = chart;
        ctx.save();
        Object.entries(rows).forEach(([side, row]) => {
          if (data.means[side] === null) return;
          ctx.fillStyle = side === 'competitive' ? LIME : LIGHT;
          ctx.fillRect(x.getPixelForValue(data.means[side]) - 1, y.getPixelForValue(row + 1.1), 2, y.getPixelForValue(row - 0.45) - y.getPixelForValue(row + 1.1));
        });
        ctx.restore();
      },
    };
    const names = { won: gettext('Ganado'), lost: gettext('Perdido'), '': gettext('Sin resultado') };
    describe(canvas, data.dots.map((dot) => `${dot.name}: ${dot.pulse}, ${names[dot.outcome]}`).join('. '));
    draw(canvas, {
      type: 'scatter',
      plugins: [averages, keepSummary],
      data: { datasets: [{
        data: points, pointRadius: 7, pointHoverRadius: 9, borderWidth: 2, pointBorderWidth: 2,
        pointBackgroundColor: points.map(({ dot }) => (dot.outcome === 'won' ? LIME : '#171913')),
        pointBorderColor: points.map(({ dot }) => COLORS[dot.outcome]),
      }] },
      options: base({
        interaction: { mode: 'nearest', intersect: true },
        scales: {
          y: { display: false, min: 0.3, max: 4.6 },
          x: { grid: { display: true, color: GRID }, grace: 3, ticks: { color: MUTED, precision: 0, maxTicksLimit: 6, font: { weight: 500, size: 12 } } },
        },
        plugins: { legend: { display: false }, tooltip: { displayColors: false, callbacks: { label: ({ raw }) => `${raw.dot.name}: ${raw.dot.pulse}` } } },
      }),
    });
  }

  function recording(data) {
    const canvas = slot('recording');
    if (!canvas) return;
    const tip = tooltip((items) => (items.length ? minutes(items[0].parsed.x) : ''));
    const highest = data.points.reduce((best, point) => (point[1] > (best?.[1] ?? 0) ? point : best), null);
    describe(canvas, data.segments.filter((s) => s.pulse).map((s) => `${s.label}: ${s.pulse}`).join('. '));
    draw(canvas, {
      type: 'line',
      plugins: [segments(data.segments, true), keepSummary],
      data: { datasets: [
        line(gettext('Pulso'), data.points, LIME, { fill: 'start', backgroundColor: 'rgba(180, 241, 0, .16)' }),
        { label: gettext('Pulso máximo'), data: [{ x: highest[0], y: highest[1] }], pointRadius: 5, pointHoverRadius: 6, borderColor: LIME },
      ] },
      options: base({
        layout: { padding: { top: 48 } },
        scales: { y: pulseScale(), x: minuteScale(data.minutes) },
        plugins: { ...tip, tooltip: { ...tip.tooltip, filter: (item) => item.datasetIndex === 0 } },
      }),
    });
  }

  function pair(data) {
    const canvas = slot('pair');
    if (!canvas) return;
    const [first, second] = data.lines;
    const end = Math.max(...data.lines.flatMap((l) => l.points.map((p) => p[0])));
    describe(canvas, data.lines.map((l) => l.name).join(', '));
    draw(canvas, {
      type: 'line',
      plugins: [keepSummary],
      data: { datasets: [line(first.name, first.points, LIME, { fill: 'start', backgroundColor: 'rgba(180, 241, 0, .16)' }), line(second.name, second.points, LIGHT, { borderDash: [5, 4], borderWidth: 2 })] },
      options: base({ scales: { y: pulseScale(), x: minuteScale(end) }, plugins: tooltip((items) => minutes(items[0].parsed.x)) }),
    });
  }

  // Deja solo los dos últimos marcados; los que vienen de otra página son campos ocultos.
  function keepTwo(order) {
    while (order.length > 2) {
      const dropped = order.shift();
      if (dropped.type === 'hidden') dropped.remove();
      else dropped.checked = false;
    }
  }

  // Marcar un tercer partido suelta el que se marcó antes; la tarjeta se pide de nuevo y se cambia en el sitio.
  function pickTwo(form) {
    const chosen = () => [...form.querySelectorAll('[name="c"]')].filter((input) => input.type === 'hidden' || input.checked);
    let order = chosen();
    let request = 0;
    form.addEventListener('change', async ({ target }) => {
      if (target.name !== 'c') return;
      order = order.filter((input) => input !== target);
      if (target.checked) order.push(target);
      keepTwo(order);
      // Sin ninguno marcado, un valor vacío: si no, el servidor elegiría los dos últimos.
      const query = new URLSearchParams(order.length ? order.map((input) => ['c', input.value]) : [['c', '']]);
      const kind = form.elements.tipo.value;
      if (kind) query.set('tipo', kind);
      if (form.elements.page) query.set('page', form.elements.page.value);
      const url = `${location.pathname}?${query}`;
      const card = document.querySelector('[data-compare]');
      request += 1;
      const mine = request;
      card.setAttribute('aria-busy', 'true');
      try {
        const response = await fetch(url);
        if (!response.ok) throw new Error(String(response.status));
        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        if (mine !== request) return;
        history.replaceState(null, '', url);
        const old = slot('pair');
        if (old) Chart.getChart(old)?.destroy();
        card.replaceWith(page.querySelector('[data-compare]'));
        const pages = document.querySelector('.z-pf .pagination');
        if (pages) pages.replaceWith(page.querySelector('.z-pf .pagination'));
        pair(read('performance-pair'));
      } catch {
        if (mine === request) location.assign(url);
      }
    });
  }

  const compared = read('performance-comparison');
  if (compared) comparison(compared);
  const single = read('performance-recording');
  if (single) recording(single);
  const two = read('performance-pair');
  if (two) pair(two);
  const form = document.querySelector('[data-compare-form]');
  if (form && document.querySelector('[data-compare]')) pickTwo(form);
})();
