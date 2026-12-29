// Estadísticas del equipo (team_statistics.html): orden y páginas del balance por jugador y panel lateral de secciones.
(function () {
  // Balance por jugador: la plantilla trae una fila por jugador; se ven PAGE_SIZE y el resto se recorre con el
  // paginador. Al ordenar, cada fila se desliza hasta su sitio.
  const PAGE_SIZE = 10;
  const box = document.querySelector('[data-balance]');
  if (box) {
    const list = box.querySelector('.z-ch-balance');
    const pager = box.querySelector('.st-pager');
    const info = pager.querySelector('.st-pager-info');
    const [back, forward] = pager.querySelectorAll('[data-step]');
    const sortButtons = Array.from(box.querySelectorAll('[data-sort]'));
    const still = window.matchMedia('(prefers-reduced-motion: reduce)');
    const rows = Array.from(list.querySelectorAll('[data-row]')).map((el) => ({
      el, name: el.dataset.name, played: Number(el.dataset.played), won: Number(el.dataset.won),
    }));
    const SORTS = {
      played: (a, b) => b.played - a.played || b.won - a.won,
      won: (a, b) => b.won - a.won || b.played - a.played,
      name: (a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }),
    };
    const pages = Math.ceil(rows.length / PAGE_SIZE);
    // Duración y curva de los tokens de style.css, para no repetirlas.
    const tokens = getComputedStyle(document.documentElement);
    const timing = { duration: Number.parseFloat(tokens.getPropertyValue('--z-dur-3')) || 0, easing: tokens.getPropertyValue('--z-ease').trim() || 'ease' };
    let page = 0;

    const slide = (el, before) => {
      const top = el.getBoundingClientRect().top;
      el.animate(before === undefined
        ? [{ opacity: 0 }, { opacity: 1 }]
        : [{ transform: `translateY(${before - top}px)` }, { transform: 'none' }], timing);
    };
    const render = (animated) => {
      const before = new Map(rows.filter((r) => !r.el.hidden).map((r) => [r.el, r.el.getBoundingClientRect().top]));
      const first = page * PAGE_SIZE;
      const last = Math.min(first + PAGE_SIZE, rows.length);
      rows.forEach((r, i) => { r.el.hidden = i < first || i >= last; });
      list.append(...rows.map((r) => r.el));
      if (animated && !still.matches) rows.slice(first, last).forEach((r) => slide(r.el, before.get(r.el)));
      pager.hidden = pages < 2;
      info.textContent = interpolate(gettext('%(first)s–%(last)s de %(total)s'), { first: first + 1, last, total: rows.length }, true);
      back.disabled = page === 0;
      forward.disabled = page >= pages - 1;
    };

    pager.addEventListener('click', (event) => {
      const button = event.target.closest('[data-step]');
      if (!button) return;
      page += Number(button.dataset.step);
      render(true);
    });
    sortButtons.forEach((button) => button.addEventListener('click', () => {
      page = 0;
      rows.sort(SORTS[button.dataset.sort]);
      sortButtons.forEach((b) => b.setAttribute('aria-pressed', String(b === button)));
      render(true);
    }));
    // La última página conserva el alto de las demás, para que el paginador no salte.
    if (pages > 1) list.style.setProperty('--rows', PAGE_SIZE);
    render(false);
  }

  // Panel lateral y barra de secciones: marcan la sección que se está viendo.
  // Activa = la última sección cuyo borde superior ya pasó la línea de lectura; al llegar al final
  // de la página, la última (las secciones cortas del final nunca llegarían a la línea).
  const links = Array.from(document.querySelectorAll('.st-side-list a, .st-index a'));
  const targets = [];
  links.forEach((a) => {
    const el = document.getElementById(a.getAttribute('href').slice(1));
    if (el && !targets.includes(el)) targets.push(el);
  });
  if (links.length && targets.length) {
    const READING_LINE = 150;
    let current = null;
    let pinned = null; // la elegida con un clic, hasta que la persona vuelva a hacer scroll
    const paint = (id) => {
      if (id === current) return;
      current = id;
      links.forEach((a) => {
        const on = a.getAttribute('href') === '#' + id;
        a.classList.toggle('is-active', on);
        if (on) a.setAttribute('aria-current', 'location'); else a.removeAttribute('aria-current');
      });
    };
    const update = () => {
      if (pinned) { paint(pinned); return; }
      const atEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4;
      let id = targets[0].id;
      if (atEnd) id = targets[targets.length - 1].id;
      else targets.forEach((el) => { if (el.getBoundingClientRect().top <= READING_LINE) id = el.id; });
      paint(id);
    };
    let queued = false;
    const schedule = () => {
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => { queued = false; update(); });
    };
    window.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', schedule);
    // Las secciones plegables cambian la altura de la página: se recalcula al abrirlas o cerrarlas.
    document.querySelectorAll('.st-fold').forEach((fold) => fold.addEventListener('toggle', schedule));
    // Al pulsar se desplaza el propio script: el salto nativo por ancla con scroll suave no llega
    // siempre a la sección (se interrumpe a medio camino). La elegida queda marcada aunque, por
    // ser corta la página, no pueda subir hasta la línea de lectura.
    ['wheel', 'touchmove', 'keydown'].forEach((type) => window.addEventListener(type, () => { pinned = null; schedule(); }, { passive: true }));
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)');
    links.forEach((a) => a.addEventListener('click', (event) => {
      const el = document.getElementById(a.getAttribute('href').slice(1));
      if (!el || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey) return;
      event.preventDefault();
      pinned = el.id;
      paint(pinned);
      // Un fotograma después: en móvil otro script abre antes la sección plegada.
      requestAnimationFrame(() => {
        el.scrollIntoView({ behavior: calm.matches ? 'auto' : 'smooth', block: 'start' });
        history.replaceState(null, '', '#' + el.id);
        if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
        el.focus({ preventScroll: true });
      });
    }));
    update();
  }
})();
