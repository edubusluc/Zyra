// Escena de la portada pública: ZYRA difuminada al fondo y el logo en 3D (three.js, static/vendor/three/) que
// se mueve y gira al pasar de una sección a otra; los puntos laterales marcan la sección. Sin WebGL, con
// la librería sin cargar o si falla la descarga queda el logo en SVG. Con «reducir movimiento» se pinta un
// fotograma por cambio, sin animación. El escenario es decorativo (el canvas se crea por JS dentro de un contenedor aria-hidden).
(function () {
  const stage = document.querySelector('[data-landing-stage]');
  if (!stage) return;
  const big = stage.querySelector('[data-big]');
  const poster = stage.querySelector('[data-poster]');
  const canvas = document.createElement('canvas');
  canvas.className = 'z-l-gl';
  canvas.hidden = true;
  stage.appendChild(canvas);
  const sections = Array.from(document.querySelectorAll('[data-section]'));
  const dots = document.querySelector('[data-dots]');
  const dotLinks = dots ? Array.from(dots.querySelectorAll('a')) : [];
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const isMobile = () => window.innerWidth <= 860;
  const count = sections.length;
  let progress = 0;
  let draw = null;       // se rellena cuando el 3D está listo

  // La palabra de fondo ocupa el ancho de la pantalla con la tipografía real.
  function fitBig() {
    big.style.fontSize = '100px';
    const width = big.getBoundingClientRect().width || 1;
    big.style.fontSize = Math.min(window.innerWidth * 0.9 / width * 100, window.innerHeight * (isMobile() ? 0.5 : 0.62)) + 'px';
  }
  fitBig();
  window.addEventListener('resize', fitBig);
  if (document.fonts) {
    void document.fonts.load('700 100px Syncopate').then(fitBig, fitBig);
    void document.fonts.ready.then(fitBig);
  }

  function onScroll() {
    // Las secciones pueden medir más que la pantalla: el avance sale de la posición real de cada una.
    const at = Math.max(0, sections.findLastIndex((section) => section.offsetTop <= window.scrollY + 1));
    const section = sections[at];
    progress = Math.min(count - 1, at + Math.max(0, window.scrollY - section.offsetTop) / (section.offsetHeight || 1));
    const current = Math.round(progress);
    dotLinks.forEach((link, i) => {
      link.classList.toggle('is-on', i === current);
      if (i === current) link.setAttribute('aria-current', 'true'); else link.removeAttribute('aria-current');
    });
    const fade = Math.max(0, 1 - progress * 1.25).toFixed(3);
    stage.style.setProperty('--z-l-bo', fade);
    if (draw && reduce) draw();
  }
  window.addEventListener('scroll', onScroll, { passive: true });
  window.addEventListener('resize', onScroll);
  onScroll();

  function hasWebGL() {
    try {
      const probe = document.createElement('canvas');
      return !!(window.WebGLRenderingContext && (probe.getContext('webgl') || probe.getContext('experimental-webgl')));
    } catch (e) {
      return false; // sin WebGL: se queda el póster
    }
  }

  function loadThree() {
    return new Promise((resolve, reject) => {
      if (window.THREE) { resolve(); return; }
      const script = document.createElement('script');
      script.src = stage.dataset.threeSrc || '';
      script.onload = resolve;
      script.onerror = reject;
      document.head.appendChild(script);
    });
  }

  // Puntos del logo (los 4 polígonos de zyra/logo.svg) y de dónde entra cada pieza en la animación inicial.
  const POLYS = [
    [[247.4, 742], [475.5, 685.5], [541.5, 541.6], [90.4, 616.1]],
    [[0, 251.1], [0, 543.5], [40.1, 575.7], [419.7, 181.8]],
    [[553, 491], [553, 197.7], [513.9, 166.3], [134.3, 560.2]],
    [[306.6, 0], [78.5, 56.5], [12.5, 200.4], [463.6, 125.9]],
  ];
  const ENTRY = [[0.5, -1], [-1, 0], [1, 0], [-0.5, 1]];
  // Posición, escala y giro del logo en cada sección (escritorio y móvil).
  // En escritorio el logo flota centrado sobre el contenido de cada sección.
  const KEYS_DESKTOP = [
    { x: 0, y: -0.05, s: 0.8, ry: 0, rx: 0 }, { x: 0, y: 1.55, s: 0.3, ry: -0.5, rx: 0.05 },
    { x: 0, y: 1.55, s: 0.3, ry: 0.5, rx: 0.05 }, { x: 0, y: 1.55, s: 0.3, ry: -0.5, rx: 0.05 },
    { x: 0, y: 1.55, s: 0.3, ry: 0.5, rx: 0.05 }, { x: 0, y: 1.55, s: 0.3, ry: -0.5, rx: 0.05 },
    { x: 0, y: 1.55, s: 0.3, ry: 0.5, rx: 0.05 }, { x: 0, y: 1.55, s: 0.3, ry: 0, rx: 0.05 },
  ];
  const KEYS_MOBILE = [
    { x: 0, y: -0.05, s: 0.4, ry: 0, rx: 0 }, { x: 0, y: 1.3, s: 0.36, ry: -0.6, rx: 0.05 },
    { x: 0, y: 1.3, s: 0.36, ry: 0.6, rx: -0.05 }, { x: 0, y: 1.3, s: 0.36, ry: -0.9, rx: 0.15 },
    { x: 0, y: 1.3, s: 0.36, ry: 0.9, rx: -0.1 }, { x: 0, y: 1.3, s: 0.36, ry: -0.3, rx: 0 },
    { x: 0, y: 1.3, s: 0.36, ry: 0.5, rx: 0 }, { x: 0, y: 1.3, s: 0.4, ry: 0, rx: 0.05 },
  ];
  // Móviles bajos: a partir de la segunda sección el logo encoge para no quedar detrás del texto; si no cabe, desaparece.
  const lowKeys = (s) => KEYS_MOBILE.map((key, i) => (i ? { ...key, y: 1.7, s } : key));
  const KEYS_LOW = lowKeys(0.18);
  const KEYS_TINY = lowKeys(0);
  const lerp = (a, b, t) => a + (b - a) * t;

  function keysForScreen() {
    if (!isMobile()) return KEYS_DESKTOP;
    if (window.innerHeight < 620) return KEYS_TINY;
    return window.innerHeight < 760 ? KEYS_LOW : KEYS_MOBILE;
  }

  function targetAt(p) {
    const keys = keysForScreen();
    const i = Math.max(0, Math.min(keys.length - 2, Math.floor(p)));
    const raw = Math.max(0, Math.min(1, p - i));
    const t = raw * raw * (3 - 2 * raw);
    const a = keys[i], b = keys[i + 1];
    return { x: lerp(a.x, b.x, t), y: lerp(a.y, b.y, t), s: lerp(a.s, b.s, t), ry: lerp(a.ry, b.ry, t), rx: lerp(a.rx, b.rx, t) };
  }

  function start(THREE) {
    const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, isMobile() ? 1.5 : 2));
    renderer.outputEncoding = THREE.sRGBEncoding;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 100);
    camera.position.z = 9;
    const key = new THREE.DirectionalLight(0xffffff, 0.62);
    key.position.set(-4, 6, 8);
    scene.add(key);
    scene.add(new THREE.AmbientLight(0xffffff, 0.36));
    const rim = new THREE.PointLight(0xB4F100, 0.5, 30);
    rim.position.set(5, 1, -4);
    scene.add(rim);

    // Material mate (sin metal ni reflejos) con el lima de la marca.
    const material = new THREE.MeshStandardMaterial({ metalness: 0, roughness: 0.62 });
    material.color.setHex(0xB4F100).convertSRGBToLinear();
    const logo = new THREE.Group();
    scene.add(logo);
    const unit = 3 / 742;
    const pieces = POLYS.map((poly, i) => {
      const shape = new THREE.Shape();
      poly.forEach((p, k) => {
        const x = (p[0] - 276.5) * unit, y = -(p[1] - 371) * unit;
        if (k) shape.lineTo(x, y); else shape.moveTo(x, y);
      });
      const geometry = new THREE.ExtrudeGeometry(shape, { depth: 0.34, bevelEnabled: true, bevelThickness: 0.045, bevelSize: 0.04, bevelSegments: 5 });
      geometry.translate(0, 0, -0.17);
      const mesh = new THREE.Mesh(geometry, material);
      mesh.userData.entry = ENTRY[i];
      logo.add(mesh);
      return mesh;
    });

    function resize() {
      renderer.setSize(window.innerWidth, window.innerHeight, false);
      camera.aspect = window.innerWidth / window.innerHeight;
      camera.updateProjectionMatrix();
    }
    resize();
    window.addEventListener('resize', () => { resize(); if (reduce) draw(); });

    let mx = 0, my = 0, smx = 0, smy = 0;
    if (!reduce) {
      window.addEventListener('pointermove', (e) => {
        mx = (e.clientX / window.innerWidth - 0.5) * 2;
        my = (e.clientY / window.innerHeight - 0.5) * 2;
      }, { passive: true });
    }
    const cur = targetAt(progress);
    const t0 = performance.now();
    let shown = false;
    let raf = 0;

    draw = function (now) {
      const t = ((now || t0) - t0) / 1000;
      const k = reduce ? 1 : 0.085;
      const goal = targetAt(progress);
      ['x', 'y', 's', 'ry', 'rx'].forEach((name) => { cur[name] = lerp(cur[name], goal[name], k); });
      smx = lerp(smx, mx, 0.06);
      smy = lerp(smy, my, 0.06);
      const idle = reduce ? 0 : 1;
      const intro = reduce ? 1 : Math.min(1, t / 1.6);
      const eased = 1 - Math.pow(1 - intro, 3);
      logo.position.set(cur.x, cur.y + Math.sin(t * 1.1) * 0.06 * idle, 0);
      logo.scale.setScalar(cur.s);
      logo.rotation.y = cur.ry + smx * 0.45 + Math.sin(t * 0.6) * 0.07 * idle;
      logo.rotation.x = cur.rx + smy * 0.25;
      pieces.forEach((mesh, i) => {
        const e = mesh.userData.entry, off = (1 - eased) * 2.2;
        mesh.position.set(e[0] * off, e[1] * off, (i % 2 ? 1 : -1) * 0.06 * Math.sin(t * 0.8 + i) * idle);
      });
      // La palabra de fondo se mueve en sentido contrario: da profundidad.
      big.style.setProperty('--px', (-smx * 22).toFixed(1) + 'px');
      big.style.setProperty('--py', (-smy * 12).toFixed(1) + 'px');
      renderer.render(scene, camera);
      if (!shown) { shown = true; canvas.hidden = false; poster.hidden = true; }
    };

    if (reduce) { draw(); return; }
    function loop(now) {
      raf = requestAnimationFrame(loop);
      if (document.hidden) return;
      draw(now);
    }
    raf = requestAnimationFrame(loop);
    document.addEventListener('visibilitychange', () => { if (!document.hidden && !raf) raf = requestAnimationFrame(loop); });
  }

  if (!hasWebGL()) return;
  loadThree().then(() => { try { start(window.THREE); } catch (e) { canvas.hidden = true; poster.hidden = false; } }, () => poster.removeAttribute('hidden'));
})();
