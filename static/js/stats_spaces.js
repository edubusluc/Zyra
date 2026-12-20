// «Mis estadísticas · Todas» (stats_mine.html): cada gráfico pone las competiciones una al lado de la otra,
// con su color (dorado SNP, turquesa LAPI; en los gráficos que comparan, el color es lo que separa las series). Nunca suma puntos de una competición con otra.
(function () {
  const source = document.getElementById('spaces-chart-data');
  if (!source || typeof Chart === 'undefined') return;
  const data = JSON.parse(source.textContent);
  const COLORS = { snp: '#DBA400', lapi: '#61E2C9' };
  const color = (code) => COLORS[code] || '#A3A3A3';
  const comps = data.comps;

  Chart.defaults.font.family = "'Archivo', system-ui, sans-serif";
  Chart.defaults.color = '#A3A3A3';
  Chart.defaults.plugins.legend.labels.usePointStyle = true;
  Chart.defaults.plugins.legend.labels.boxWidth = 8;

  // % de victorias en casa y fuera de cada competición: barras redondeadas con su cifra dentro,
  // sin ejes ni cuadrícula (la leyenda va sobre los gráficos).
  const sidesCanvas = document.getElementById('spacesSidesChart');
  if (sidesCanvas) {
    new Chart(sidesCanvas, {
      type: 'bar',
      data: {
        labels: [gettext('En casa'), gettext('Fuera')],
        datasets: comps.map((c, i) => ({
          label: c.name, data: [data.totals[i].pct_local, data.totals[i].pct_visiting], backgroundColor: color(c.code), maxBarThickness: 96,
          borderRadius: 14, minBarLength: 32, borderColor: '#151515', borderWidth: 2,
        })),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        datasets: { bar: { barPercentage: 1, categoryPercentage: 0.8 } },
        plugins: {
          legend: { display: false },
          tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${c.parsed.y} %` } },
        },
        scales: { x: { grid: { display: false } }, y: { display: false, beginAtZero: true, max: 100, grace: '8%' } },
      },
    });
  }

  // % de victorias por temporada: una barra por competición (agrupadas), con su cifra encima; el tooltip dice
  // en cuántos partidos se apoya. Una competición sin partidos esa temporada no dibuja barra.
  const yearsCanvas = document.getElementById('spacesYearsChart');
  if (yearsCanvas) {
    const labels = data.years.labels;
    const narrow = () => yearsCanvas.parentElement.clientWidth < 520;
    const seasonLabel = (y) => {
      const text = narrow() ? y.replace(/^\d{2}(\d{2})-\d{2}(\d{2})$/, '$1-$2') : y;
      return y === data.currentSeason ? [text, gettext('en curso')] : text;
    };
    const valueOnTop = {
      id: 'valueOnTop',
      afterDatasetsDraw(chart) {
        const { ctx } = chart;
        ctx.save();
        ctx.font = `600 12px ${Chart.defaults.font.family}`;
        ctx.fillStyle = '#FFFFFF';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'bottom';
        chart.data.datasets.forEach((ds, i) => {
          chart.getDatasetMeta(i).data.forEach((bar, j) => {
            if (ds.data[j] === null || ds.data[j] === undefined) return;
            ctx.font = `600 12px ${Chart.defaults.font.family}`;
            ctx.fillStyle = '#FFFFFF';
            ctx.fillText(`${ds.data[j]}%`, bar.x, bar.y - 3);
            // Los partidos en que se apoya el %, en pequeño sobre la cifra.
            ctx.font = `400 10px ${Chart.defaults.font.family}`;
            ctx.fillStyle = '#A8A8A8';
            ctx.fillText(interpolate(gettext('%(n)s part.'), { n: data.years.played[i][j] }, true), bar.x, bar.y - 17);
          });
        });
        ctx.restore();
      },
    };
    // Si una temporada solo tiene barra de una competición, Chart.js deja hueco para la otra y el grupo queda
    // descentrado: en cada dibujado (Chart.js recoloca las barras al animar) se recoloca cada grupo (solo las barras que existen) justo bajo la etiqueta de su temporada.
    const centerGroups = {
      id: 'centerGroups',
      beforeDatasetsDraw(chart) {
        const metas = chart.data.datasets.map((_, i) => chart.getDatasetMeta(i));
        const first = metas.find((m) => m.data.length);
        if (!first) return;
        first.data.forEach((_, j) => {
          const bars = metas.map((m, i) => ({ bar: m.data[j], v: chart.data.datasets[i].data[j] }))
            .filter((b) => b.bar && b.v !== null && b.v !== undefined).map((b) => b.bar);
          if (!bars.length) return;
          const left = Math.min(...bars.map((b) => b.x - b.width / 2));
          const right = Math.max(...bars.map((b) => b.x + b.width / 2));
          const shift = chart.scales.x.getPixelForTick(j) - (left + right) / 2;
          bars.forEach((b) => { b.x += shift; });
        });
      },
    };
    const chart = new Chart(yearsCanvas, {
      type: 'bar',
      plugins: [centerGroups, valueOnTop],
      data: {
        labels: labels.map(seasonLabel),
        datasets: comps.map((c, i) => ({ label: c.name, data: data.years.pct[i], backgroundColor: color(c.code), maxBarThickness: 48, borderRadius: 10, minBarLength: 6, borderColor: '#151515', borderWidth: 2 })),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        datasets: { bar: { barPercentage: 1, categoryPercentage: 0.8 } },
        layout: { padding: { top: 18 } },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (c) => `${c.dataset.label}: ${c.parsed.y} % (${interpolate(gettext('%(n)s partidos'), { n: data.years.played[c.datasetIndex][c.dataIndex] }, true)})`,
            },
          },
        },
        scales: {
          x: { grid: { display: false }, ticks: { autoSkip: false, maxRotation: 0, font: { size: 12 } } },
          y: { display: false, beginAtZero: true, max: 100, grace: '22%' },
        },
      },
    });
    window.addEventListener('resize', () => {
      chart.data.labels = labels.map(seasonLabel);
      chart.update('none');
    });
  }

  // Convocatorias en las que te apuntas: una línea por competición, por temporada.
  const attCanvas = document.getElementById('spacesAttendanceChart');
  if (attCanvas) {
    // Con una sola temporada una línea no dibuja nada: barras, una por competición.
    const single = data.attendance.labels.length === 1;
    // El último valor de cada línea, en Anton junto a su final (diseño aprobado: sin ejes).
    const endLabels = {
      id: 'endLabels',
      afterDatasetsDraw(chart) {
        if (single) return;
        const { ctx, chartArea } = chart;
        ctx.save();
        ctx.font = "400 18px 'Anton', 'Archivo', sans-serif";
        ctx.fillStyle = '#FFFFFF';
        ctx.textAlign = 'right';
        ctx.textBaseline = 'bottom';
        const placed = [];
        const items = [];
        chart.data.datasets.forEach((ds, i) => {
          const points = chart.getDatasetMeta(i).data;
          for (let j = points.length - 1; j >= 0; j--) {
            if (ds.data[j] === null || ds.data[j] === undefined) continue;
            const key = `${Math.round(points[j].x)}-${ds.data[j]}`;
            if (!placed.includes(key)) {
              placed.push(key);
              items.push({ text: `${ds.data[j]}%`, x: Math.min(points[j].x, chartArea.right), y: points[j].y - 10 });
            }
            break;
          }
        });
        // Etiquetas casi a la misma altura: se separan (la más alta arriba) para que no se pisen.
        const gap = 22;
        items.sort((p, q) => p.y - q.y);
        for (let k = 1; k < items.length; k++) {
          if (items[k].y - items[k - 1].y < gap && Math.abs(items[k].x - items[k - 1].x) < 70) items[k].y = items[k - 1].y + gap;
        }
        // Si el desplazamiento se sale por abajo, se sube el conjunto.
        const bottom = items.length ? items[items.length - 1].y : 0;
        if (bottom > chartArea.bottom) items.forEach((it) => { it.y -= bottom - chartArea.bottom; });
        items.forEach((it) => ctx.fillText(it.text, it.x, it.y));
        ctx.restore();
      },
    };
    new Chart(attCanvas, {
      type: single ? 'bar' : 'line',
      plugins: [endLabels],
      data: {
        labels: data.attendance.labels,
        datasets: comps.map((c, i) => ({
          label: c.name,
          data: data.attendance.series[i],
          // Líneas: su color y 4 px; barras (una sola temporada): borde del fondo como hueco entre ellas.
          borderColor: single ? '#151515' : color(c.code),
          backgroundColor: color(c.code),
          spanGaps: true,
          tension: 0.3,
          borderWidth: single ? 2 : 4,
          // Una competición con una sola temporada no dibuja línea: se marca con un punto.
          pointRadius: (c) => {
            const d = c.dataset.data, i = c.dataIndex;
            return (d[i - 1] ?? null) === null && (d[i + 1] ?? null) === null ? 5 : 0;
          },
          pointHoverRadius: 6,
          pointBackgroundColor: color(c.code),
          pointBorderWidth: 0,
          maxBarThickness: 48,
          borderRadius: 12,
        })),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        layout: { padding: { top: 26, right: 8 } },
        datasets: { bar: { barPercentage: 1, categoryPercentage: 0.8 } },
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: { display: false },
          tooltip: { callbacks: { label: (c) => (c.parsed.y === null ? null : `${c.dataset.label}: ${c.parsed.y} %`) } },
        },
        scales: {
          x: { grid: { display: false }, ticks: { maxRotation: 45, font: { size: 11 } } },
          y: { display: false, min: 0, max: 105 },
        },
      },
    });
  }
})();
