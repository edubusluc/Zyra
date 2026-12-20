// «Mis estadísticas · Todas» (stats_mine.html): cada gráfico pone las competiciones una al lado de la otra,
// con su color (dorado SNP, turquesa LAPI; en los gráficos que comparan, el color es lo que separa las series). Nunca suma puntos de una competición con otra.
(function () {
  const source = document.getElementById('spaces-chart-data');
  if (!source || typeof Chart === 'undefined') return;
  const data = JSON.parse(source.textContent);
  const COLORS = { snp: '#DBA400', lapi: '#61E2C9' };
  const color = (code) => COLORS[code] || '#A3A3A3';
  const comps = data.comps;
  // Medidas comunes de los dos gráficos de líneas por temporada, para que sus guías horizontales queden a la misma altura:
  // mismo margen superior, misma franja de temporadas (hasta dos líneas: «26-27» y «en curso») y mismo ancho del eje de %.
  const LINE_LAYOUT = { padding: { top: 34, bottom: 4, left: 8, right: 16 } };
  const seasonAxis = { grid: { display: false }, offset: true, ticks: { autoSkip: false, maxRotation: 0, font: { size: 12 } }, afterFit: (axis) => { axis.height = 46; } };
  const percentAxis = {
    min: 0, max: 100, grid: { display: true, color: 'rgba(255, 255, 255, 0.14)' }, border: { display: false, dash: [3, 4] },
    ticks: { stepSize: 25, callback: (v) => `${v}%`, font: { size: 11 } }, afterFit: (axis) => { axis.width = 48; },
  };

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
      const seasonLabel = (y) => {
        const text = y.replace(/^\d{2}(\d{2})-\d{2}(\d{2})$/, '$1-$2');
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
            borderWidth: 2, tension: 0, spanGaps: true, clip: false, pointRadius: 8, pointHoverRadius: 10, pointBorderColor: '#151515', pointBorderWidth: 2, pointHitRadius: 16,
          })),
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          layout: LINE_LAYOUT,
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                label: (c) => `${c.dataset.label}: ${c.parsed.y} % · ${won(c.datasetIndex, c.dataIndex)} ${gettext('Ganados')} · ${played(c.datasetIndex, c.dataIndex) - won(c.datasetIndex, c.dataIndex)} ${gettext('Perdidos')} (${interpolate(gettext('%(n)s partidos'), { n: played(c.datasetIndex, c.dataIndex) }, true)})`,
              },
            },
          },
          scales: {
            x: seasonAxis,
            y: percentAxis,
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
    // % encima de cada punto, igual que en «% de victorias por temporada». Dos puntos del mismo valor en la misma temporada
    // se pintan juntos y llevan un solo %. Si el % no cabe encima (choca con otro % o con otro punto), pasa al lado.
    const attLabels = {
      id: 'attLabels',
      afterDatasetsDraw(chart) {
        if (single) return;
        const { ctx, chartArea, width } = chart;
        ctx.save();
        ctx.font = `800 13px ${Chart.defaults.font.family}`;
        ctx.fillStyle = '#FFFFFF';
        const R = 8;
        const points = [];
        chart.data.datasets.forEach((ds, i) => {
          chart.getDatasetMeta(i).data.forEach((pt, j) => {
            if (ds.data[j] === null || ds.data[j] === undefined) return;
            points.push({ x: pt.x, y: pt.y, text: `${ds.data[j]}%` });
          });
        });
        // Puntos que coinciden (misma temporada y mismo valor): un solo %.
        const unique = points.filter((p, k) => points.findIndex((q) => Math.abs(q.x - p.x) < 1 && Math.abs(q.y - p.y) < 1) === k);
        const boxes = [];
        const hit = (a, b) => a.l < b.r && a.r > b.l && a.t < b.b && a.b > b.t;
        const markers = unique.map((p) => ({ l: p.x - R, r: p.x + R, t: p.y - R, b: p.y + R }));
        unique.sort((p, q) => p.y - q.y).forEach((p) => {
          const w = ctx.measureText(p.text).width, h = 13;
          const options = [
            { x: p.x, y: p.y - 13, align: 'center', base: 'bottom' },
            { x: p.x + R + 6, y: p.y, align: 'left', base: 'middle' },
            { x: p.x - R - 6, y: p.y, align: 'right', base: 'middle' },
            { x: p.x, y: p.y + 13, align: 'center', base: 'top' },
          ];
          const box = (o) => {
            const l = o.align === 'center' ? o.x - w / 2 : o.align === 'left' ? o.x : o.x - w;
            const t = o.base === 'bottom' ? o.y - h : o.base === 'top' ? o.y : o.y - h / 2;
            return { l, r: l + w, t, b: t + h };
          };
          const free = (b) => b.l >= 0 && b.r <= width && b.t >= 0 && b.b <= chartArea.bottom + 4
            && !boxes.some((x) => hit(x, b)) && !markers.some((m) => hit(m, b));
          const choice = options.find((o) => free(box(o))) || options[0];
          boxes.push(box(choice));
          ctx.textAlign = choice.align;
          ctx.textBaseline = choice.base;
          ctx.fillText(p.text, choice.x, choice.y);
        });
        ctx.restore();
      },
    };
    new Chart(attCanvas, {
      type: single ? 'bar' : 'line',
      plugins: [attLabels],
      data: {
        // Temporadas abreviadas: 2025-2026 se muestra 25-26.
        labels: data.attendance.labels.map((y) => y.replace(/^\d{2}(\d{2})-\d{2}(\d{2})$/, '$1-$2')),
        datasets: comps.map((c, i) => ({
          label: c.name,
          data: data.attendance.series[i],
          // Líneas: su color y 4 px; barras (una sola temporada): borde del fondo como hueco entre ellas.
          borderColor: single ? '#151515' : color(c.code),
          backgroundColor: color(c.code),
          spanGaps: true,
          // Sin recorte: el punto del 100 % se ve entero.
          clip: false,
          tension: 0,
          borderWidth: single ? 2 : 2.5,
          // Un punto en cada temporada con el color de su competición y un aro del color del fondo.
          pointRadius: 5.5,
          pointHoverRadius: 7.5,
          pointHitRadius: 16,
          pointBackgroundColor: color(c.code),
          pointBorderColor: '#151515',
          pointBorderWidth: 2,
          maxBarThickness: 48,
          borderRadius: 12,
        })),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        layout: LINE_LAYOUT,
        datasets: { bar: { barPercentage: 1, categoryPercentage: 0.8 } },
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: { display: false },
          // El % solo sale al pasar el ratón o tocar; cada línea: competición, % y apuntadas/totales de esa temporada.
          tooltip: {
            callbacks: {
              label: (c) => {
                if (c.parsed.y === null) return null;
                const signed = data.attendance.signed[c.datasetIndex][c.dataIndex];
                const total = data.attendance.total[c.datasetIndex][c.dataIndex];
                return `${c.dataset.label}: ${c.parsed.y} % · ${signed}/${total}`;
              },
            },
          },
        },
        // Guías horizontales cada 25 % para leer el porcentaje de un vistazo.
        scales: {
          x: seasonAxis,
          y: percentAxis,
        },
      },
    });
  }
})();
