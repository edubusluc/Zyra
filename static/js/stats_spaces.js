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

  // % de victorias por temporada. Con varias temporadas, una línea por competición con un punto grande por temporada
  // (% arriba, récord ganados-perdidos debajo; una competición sin partidos esa temporada no dibuja punto). Con una sola
  // temporada una línea no dibuja nada: una barra apilada por competición (ganados en lima, perdidos en gris) con su récord dentro.
  const yearsCanvas = document.getElementById('spacesYearsChart');
  if (yearsCanvas) {
    const labels = data.years.labels;
    const won = (i, j) => data.years.won[i][j];
    const played = (i, j) => data.years.played[i][j];
    const record = (i, j) => `${won(i, j)}-${played(i, j) - won(i, j)}`;
    if (labels.length === 1) {
      const rows = document.getElementById('spacesYearsRows');
      yearsCanvas.parentElement.hidden = true;
      rows.hidden = false;
      comps.forEach((c, i) => {
        if (!played(i, 0)) return;
        const w = won(i, 0);
        const l = played(i, 0) - w;
        const row = document.createElement('div');
        row.className = 'z-yr-row';
        const name = document.createElement('span');
        name.className = 'z-yr-comp';
        const dot = document.createElement('i');
        dot.className = `z-dot z-dot--${c.code}`;
        dot.setAttribute('aria-hidden', 'true');
        name.append(dot, c.name);
        const bar = document.createElement('div');
        bar.className = 'z-yr-bar';
        bar.setAttribute('role', 'img');
        bar.setAttribute('aria-label', `${c.name}: ${w} ${gettext('Ganados')} · ${l} ${gettext('Perdidos')}`);
        bar.title = bar.getAttribute('aria-label');
        [[w, 'z-yr-w'], [l, 'z-yr-l']].forEach(([n, cls]) => {
          if (!n) return;
          const seg = document.createElement('span');
          seg.className = `z-yr-seg ${cls}`;
          seg.style.flexGrow = n;
          seg.textContent = n;
          bar.append(seg);
        });
        const value = document.createElement('span');
        value.className = 'z-yr-pct';
        const pct = document.createElement('b');
        pct.textContent = `${data.years.pct[i][0]}%`;
        const small = document.createElement('small');
        small.textContent = interpolate(gettext('%(n)s part.'), { n: played(i, 0) }, true);
        value.append(pct, small);
        row.append(name, bar, value);
        rows.append(row);
      });
    } else {
      const narrow = () => yearsCanvas.parentElement.clientWidth < 520;
      const seasonLabel = (y) => {
        const text = narrow() ? y.replace(/^\d{2}(\d{2})-\d{2}(\d{2})$/, '$1-$2') : y;
        return y === data.currentSeason ? [text, gettext('en curso')] : text;
      };
      // % encima de cada punto y récord (ganados-perdidos) debajo, en el color de texto (no en el de la serie).
      const pointLabels = {
        id: 'pointLabels',
        afterDatasetsDraw(chart) {
          const { ctx } = chart;
          ctx.save();
          ctx.textAlign = 'center';
          chart.data.datasets.forEach((ds, i) => {
            chart.getDatasetMeta(i).data.forEach((pt, j) => {
              if (ds.data[j] === null || ds.data[j] === undefined) return;
              ctx.font = `800 13px ${Chart.defaults.font.family}`;
              ctx.fillStyle = '#FFFFFF';
              ctx.textBaseline = 'bottom';
              ctx.fillText(`${ds.data[j]}%`, pt.x, pt.y - 13);
              ctx.font = `400 11px ${Chart.defaults.font.family}`;
              ctx.fillStyle = '#A8A8A8';
              ctx.textBaseline = 'top';
              ctx.fillText(record(i, j), pt.x, pt.y + 13);
            });
          });
          ctx.restore();
        },
      };
      const chart = new Chart(yearsCanvas, {
        type: 'line',
        plugins: [pointLabels],
        data: {
          labels: labels.map(seasonLabel),
          datasets: comps.map((c, i) => ({
            label: c.name, data: data.years.pct[i], borderColor: color(c.code), backgroundColor: color(c.code),
            borderWidth: 2, tension: 0, spanGaps: true, pointRadius: 8, pointHoverRadius: 10, pointBorderColor: '#151515', pointBorderWidth: 2, pointHitRadius: 16,
          })),
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          layout: { padding: { top: 34, bottom: 4, left: 8, right: 16 } },
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                label: (c) => `${c.dataset.label}: ${c.parsed.y} % · ${won(c.datasetIndex, c.dataIndex)} ${gettext('Ganados')} · ${played(c.datasetIndex, c.dataIndex) - won(c.datasetIndex, c.dataIndex)} ${gettext('Perdidos')} (${interpolate(gettext('%(n)s partidos'), { n: played(c.datasetIndex, c.dataIndex) }, true)})`,
              },
            },
          },
          scales: {
            x: { grid: { display: false }, offset: true, ticks: { autoSkip: false, maxRotation: 0, font: { size: 12 } } },
            y: { min: 0, max: 100, grid: { color: '#2B2E26' }, border: { display: false }, ticks: { stepSize: 50, callback: (v) => `${v}%`, font: { size: 11 } } },
          },
        },
      });
      window.addEventListener('resize', () => {
        chart.data.labels = labels.map(seasonLabel);
        chart.update('none');
      });
    }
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
