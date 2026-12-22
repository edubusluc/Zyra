// Búsqueda al escribir (Parejas y Rivales): 300 ms después de la última tecla pide la página con lo escrito y cambia
// solo las partes marcadas con data-live-part (mismo id en la página nueva), así el campo no pierde el foco.
// Sin JavaScript el formulario se envía con su botón; si la petición falla, también se envía con normalidad.
(function () {
  const form = document.querySelector('form[data-live-search]');
  const field = form?.querySelector('input[type="search"]');
  if (!field) return;
  let timer = 0;
  let request = null;
  let shown = field.value.trim();

  // Dirección del formulario con lo que lleva escrito (sin ``q`` cuando está vacío).
  function searchUrl() {
    const params = new URLSearchParams(new FormData(form));
    params.set('q', field.value.trim());
    if (!params.get('q')) params.delete('q');
    const query = params.toString();
    const path = new URL(form.action, window.location.href).pathname;
    return query ? path + '?' + query : path;
  }

  function swapParts(html) {
    const next = new DOMParser().parseFromString(html, 'text/html');
    const parts = [...document.querySelectorAll('[data-live-part]')];
    const fresh = parts.map((part) => next.getElementById(part.id));
    if (!parts.length || fresh.includes(null)) throw new Error('swap');
    parts.forEach((part, index) => part.replaceChildren(...[...fresh[index].childNodes].map((node) => document.importNode(node, true))));
    // Los selectores con buscador del panel de filtros se vuelven a montar.
    window.zyraPicker?.init();
  }

  async function search() {
    clearTimeout(timer);
    const text = field.value.trim();
    if (text === shown) return;
    request?.abort();
    const current = new AbortController();
    request = current;
    const parts = [...document.querySelectorAll('[data-live-part]')];
    parts.forEach((part) => part.setAttribute('aria-busy', 'true'));
    const url = searchUrl();
    try {
      const response = await fetch(url, { headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin', signal: current.signal });
      if (!response.ok) throw new Error('search');
      const html = await response.text();
      if (request !== current) return;
      swapParts(html);
      shown = text;
      history.replaceState(history.state, '', url);
    } catch (error) {
      if (error.name !== 'AbortError') form.submit();
    } finally {
      if (request === current) parts.forEach((part) => part.removeAttribute('aria-busy'));
    }
  }

  field.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(search, 300);
  });
  // Intro busca en el momento, sin recargar.
  form.addEventListener('submit', (event) => { event.preventDefault(); void search(); });
})();
