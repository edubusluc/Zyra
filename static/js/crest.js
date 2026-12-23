/*
 * Escudo de un equipo dibujado en el navegador, igual que ``includes/crest_art.html``: su foto o, si no tiene,
 * la silueta con sus siglas y un color que sale del nombre. Lo usan match-form.js, form-page.js y team-crest-preview.js.
 */
(function () {
  const NS = 'http://www.w3.org/2000/svg';
  const SHIELD = 'M50 3 94 17V52C94 77 76 93 50 101 24 93 6 77 6 52V17Z';

  function initials(name) {
    const words = name.replaceAll('-', ' ').split(/\s+/).filter((word) => /^[\p{L}\p{N}]/u.test(word));
    return (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || '').slice(0, 2)).toUpperCase();
  }
  function hue(name) {
    return Array.from(name.toLowerCase()).reduce((sum, c, i) => sum + (i + 1) * c.codePointAt(0), 0) % 360;
  }
  function svgNode(tag, attrs) {
    const el = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([key, value]) => el.setAttribute(key, value));
    return el;
  }
  // Nodo con el escudo: ``bare`` deja solo la silueta (canto del escudo 3D)
  function crest(name, url, bare) {
    if (url) {
      const img = document.createElement('img');
      img.src = url;
      img.alt = '';
      img.decoding = 'async';
      return img;
    }
    const svg = svgNode('svg', { viewBox: '0 0 100 104', focusable: 'false' });
    const path = svgNode('path', { d: SHIELD });
    svg.append(path);
    if (!bare) {
      svg.style.setProperty('--h', hue(name));
      path.setAttribute('class', 'z-crest-shield');
      const text = svgNode('text', { x: 50, y: 66, 'text-anchor': 'middle', class: 'z-crest-initials' });
      text.textContent = initials(name);
      svg.append(text);
    }
    return svg;
  }
  window.ZyraCrest = { initials, crest };
})();
