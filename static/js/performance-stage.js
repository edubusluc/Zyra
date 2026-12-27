// Piezas 3D de Rendimiento (menú, primera vez y opciones): el relieve del pulso o del esfuerzo y los objetos de cada tarjeta.
// Hay dos lienzos: uno detrás de las tarjetas (el logotipo gigante) y otro delante, que no recibe el ratón. Una unidad de la
// escena es un píxel de la página, así cada objeto cae sobre su hueco ([data-object]) y el dibujo sobre [data-drawing].
// three.js solo se descarga aquí; sin WebGL queda el dibujo plano de la plantilla (la clase is-3d avisa de que ya está el relieve).
// Con «reducir movimiento» todo queda quieto, y si el equipo va justo se deja de animar en reposo.
(function () {
  const stage = document.querySelector('[data-performance-stage]');
  if (!stage) return;

  const LIME = 0xb4f100;
  const LIGHT = 0xf4f5f1;
  const DISTANCE = 1700;
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');
  const drawingData = JSON.parse(document.getElementById('performance-drawing')?.textContent || 'null');
  let view = stage.querySelector('[data-view]')?.dataset.view || '';
  let rebuild = () => {};

  // Pulso o esfuerzo: funciona igual sin 3D.
  stage.querySelectorAll('[data-show]').forEach((button) => {
    button.addEventListener('click', () => {
      view = button.dataset.show;
      stage.querySelectorAll('[data-show]').forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
      stage.querySelectorAll('[data-view]').forEach((part) => part.toggleAttribute('hidden', part.dataset.view !== view));
      rebuild();
    });
  });

  function loadThree() {
    return new Promise((resolve, reject) => {
      if (window.THREE) { resolve(); return; }
      const script = document.createElement('script');
      script.src = stage.dataset.threeSrc;
      script.onload = resolve;
      script.onerror = reject;
      document.head.appendChild(script);
    });
  }

  function start() {
    const T = window.THREE;
    const standard = (color, metalness, roughness, extra) => new T.MeshStandardMaterial({ color, metalness, roughness, ...extra });
    const glow = (color, emissive, emissiveIntensity, roughness = 0.3, extra = {}) => standard(color, 0.1, roughness, { emissive, emissiveIntensity, ...extra });

    // ---------- Lienzos ----------
    function canvasLayer(className) {
      const canvas = document.createElement('canvas');
      canvas.className = className;
      canvas.setAttribute('aria-hidden', 'true');
      const renderer = new T.WebGLRenderer({ canvas, alpha: true, antialias: true });
      renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
      renderer.outputEncoding = T.sRGBEncoding;
      const scene = new T.Scene();
      scene.environment = reflections(renderer);
      const key = new T.DirectionalLight(0xffffff, 0.85);
      key.position.set(-500, 900, 1100);
      const rim = new T.PointLight(LIME, 0.5, 2600, 1.4);
      rim.position.set(700, -200, 500);
      scene.add(key, rim);
      return { canvas, renderer, scene, camera: new T.PerspectiveCamera(30, 1, 50, 6000) };
    }

    function reflections(renderer) {
      const scene = new T.Scene();
      scene.background = new T.Color(0x0b0c09);
      [[9, 4, 0, 9, 3, 0xffffff, 2.4], [1.6, 9, -9, 1, 4, 0xffffff, 1.8], [1.4, 9, 9, 0, 2, LIME, 2.2], [10, 0.8, 0, -8, 5, LIME, 0.7]]
        .forEach(([w, h, x, y, z, color, power]) => {
          const lamp = new T.Mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ color: new T.Color(color).multiplyScalar(power), side: T.DoubleSide }));
          lamp.position.set(x, y, z);
          lamp.lookAt(0, 0, 0);
          scene.add(lamp);
        });
      const generator = new T.PMREMGenerator(renderer);
      const { texture } = generator.fromScene(scene, 0.03);
      generator.dispose();
      return texture;
    }

    function fit(layer) {
      const width = layer.canvas.clientWidth;
      const height = layer.canvas.clientHeight;
      layer.renderer.setSize(width, height, false);
      layer.camera.aspect = width / height;
      layer.camera.fov = (2 * Math.atan(height / 2 / DISTANCE) * 180) / Math.PI;
      layer.camera.position.z = DISTANCE;
      layer.camera.updateProjectionMatrix();
    }

    // Centro y tamaño de un elemento de la página en la escena del lienzo.
    function place(layer, element) {
      const base = layer.canvas.getBoundingClientRect();
      const box = element.getBoundingClientRect();
      return {
        x: box.left + box.width / 2 - base.left - base.width / 2,
        y: base.height / 2 - (box.top + box.height / 2 - base.top),
        width: box.width,
        height: box.height,
      };
    }

    const back = canvasLayer('is-back');
    const front = canvasLayer('is-front');

    // ---------- Formas ----------
    function extrude(shape, depth, bevel, material) {
      const geometry = new T.ExtrudeGeometry(shape, { depth, bevelEnabled: true, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 4, curveSegments: 40 });
      geometry.translate(0, 0, -depth / 2);
      return new T.Mesh(geometry, material);
    }

    function rod(from, to, radius, material) {
      const direction = to.clone().sub(from);
      const mesh = new T.Mesh(new T.CylinderGeometry(radius, radius, direction.length(), 8), material);
      mesh.position.copy(from).add(to).multiplyScalar(0.5);
      mesh.quaternion.setFromUnitVectors(new T.Vector3(0, 1, 0), direction.normalize());
      return mesh;
    }

    function rounded(w, h, r) {
      const s = new T.Shape();
      s.moveTo(-w + r, -h); s.lineTo(w - r, -h); s.quadraticCurveTo(w, -h, w, -h + r);
      s.lineTo(w, h - r); s.quadraticCurveTo(w, h, w - r, h);
      s.lineTo(-w + r, h); s.quadraticCurveTo(-w, h, -w, h - r);
      s.lineTo(-w, -h + r); s.quadraticCurveTo(-w, -h, -w + r, -h);
      return s;
    }

    function polygon(points) {
      const s = new T.Shape();
      points.forEach(([x, y], i) => s[i ? 'lineTo' : 'moveTo'](x, y));
      s.closePath();
      return s;
    }

    // Una cara dibujada con canvas 2D sobre una forma plana.
    function face(shape, width, height, texture, material) {
      const geometry = new T.ShapeGeometry(shape, 20);
      const { uv, position } = geometry.attributes;
      for (let i = 0; i < uv.count; i += 1) uv.setXY(i, position.getX(i) / width + 0.5, position.getY(i) / height + 0.5);
      return new T.Mesh(geometry, material(texture));
    }

    function painted(width, height, paint) {
      const canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
      paint(canvas.getContext('2d'));
      const texture = new T.CanvasTexture(canvas);
      texture.encoding = T.sRGBEncoding;
      texture.anisotropy = 8;
      return texture;
    }

    function logo(size, depth, color) {
      const group = new T.Group();
      const material = standard(color, 0.35, 0.28);
      const k = (2 * size) / 742;
      [[247.4, 742, 475.5, 685.5, 541.5, 541.6, 90.4, 616.1], [0, 251.1, 0, 543.5, 40.1, 575.7, 419.7, 181.8],
        [553, 491, 553, 197.7, 513.9, 166.3, 134.3, 560.2], [306.6, 0, 78.5, 56.5, 12.5, 200.4, 463.6, 125.9]].forEach((p) => {
        const points = [0, 2, 4, 6].map((i) => [(p[i] - 276.5) * k, (371 - p[i + 1]) * k]);
        group.add(extrude(polygon(points), depth, depth * 0.12, material));
      });
      return group;
    }

    // Piezas de las tarjetas: caben en una caja de lado 2.
    const pieces = {
      racket() {
        const group = new T.Group();
        const s = new T.Shape();
        s.moveTo(-0.14, -0.42);
        s.bezierCurveTo(-0.3, -0.2, -0.66, 0, -0.66, 0.42);
        s.bezierCurveTo(-0.66, 0.86, -0.36, 1.08, 0, 1.08);
        s.bezierCurveTo(0.36, 1.08, 0.66, 0.86, 0.66, 0.42);
        s.bezierCurveTo(0.66, 0, 0.3, -0.2, 0.14, -0.42);
        s.closePath();
        for (let row = 0; row < 5; row += 1) {
          for (let column = 0; column < 5; column += 1) {
            const x = (column - 2) * 0.19;
            const y = 0.16 + row * 0.17;
            if (x ** 2 / 0.2 + (y - 0.5) ** 2 / 0.24 < 0.86) {
              const hole = new T.Path();
              hole.absarc(x, y, 0.047, 0, Math.PI * 2, true);
              s.holes.push(hole);
            }
          }
        }
        const throat = new T.Path();
        throat.moveTo(0, -0.3); throat.lineTo(-0.15, -0.08); throat.lineTo(0.15, -0.08); throat.closePath();
        s.holes.push(throat);
        group.add(extrude(s, 0.13, 0.035, standard(0x080907, 0.35, 0.32)));
        const edge = s.getPoints(60).map((p) => new T.Vector3(p.x, p.y, 0)).slice(2, -2);
        group.add(new T.Mesh(new T.TubeGeometry(new T.CatmullRomCurve3(edge), 160, 0.045, 10), standard(LIGHT, 0.3, 0.25)));
        const handle = new T.Mesh(new T.CylinderGeometry(0.105, 0.115, 0.62, 24), standard(0x2c2f28, 0, 0.85));
        handle.position.y = -0.74;
        group.add(handle);
        for (let i = 0; i < 6; i += 1) {
          const wrap = new T.Mesh(new T.TorusGeometry(0.113, 0.012, 8, 28), standard(0x0f100d, 0, 0.9));
          wrap.rotation.x = Math.PI / 2 + 0.25;
          wrap.position.y = -0.5 - i * 0.095;
          group.add(wrap);
        }
        const cap = new T.Mesh(new T.CylinderGeometry(0.13, 0.13, 0.05, 24), standard(LIME, 0, 0.3));
        cap.position.y = -1.06;
        group.add(cap);
        const ball = pieces.ball();
        ball.scale.setScalar(0.27);
        ball.position.set(0.78, -0.46, 0.42);
        ball.userData.spin = true;
        group.add(ball);
        group.rotation.z = -0.42;
        return group;
      },
      ball() {
        const group = new T.Group();
        group.add(new T.Mesh(new T.SphereGeometry(1, 48, 32), standard(0xd9f94a, 0, 0.85, { envMapIntensity: 0.6 })));
        const seam = [];
        for (let i = 0; i <= 160; i += 1) {
          const t = (i / 160) * Math.PI * 2;
          seam.push(new T.Vector3(Math.cos(t) * 0.56 + 0.44 * Math.cos(3 * t), Math.sin(t) * 0.56 - 0.44 * Math.sin(3 * t),
            2 * Math.sqrt(0.44 * 0.56) * Math.sin(2 * t)).normalize());
        }
        group.add(new T.Mesh(new T.TubeGeometry(new T.CatmullRomCurve3(seam, true), 220, 0.045, 8, true), standard(0xffffff, 0, 0.6)));
        return group;
      },
      plaques() {
        const group = new T.Group();
        const w = 0.98; const h = 1.38; const cut = 0.12;
        const shape = polygon([[-w / 2 + cut, -h / 2], [w / 2, -h / 2], [w / 2, h / 2 - cut], [w / 2 - cut, h / 2], [-w / 2, h / 2], [-w / 2, -h / 2 + cut]]);
        [['1-2', '#FF5C63', -0.66, -0.34, 0.34, '#1c1d1a', '#F4F5F1'], ['2-0', '#B4F100', 0.66, -0.12, -0.34, '#34382c', '#F4F5F1'],
          ['2-1', '#0A0A0A', 0, 0.42, 0, '#B4F100', '#0A0A0A']].forEach(([score, line, x, z, turn, fill, ink]) => {
          const texture = painted(300, 420, (c) => {
            c.fillStyle = fill; c.fillRect(0, 0, 300, 420);
            c.globalAlpha = 0.1; c.fillStyle = '#fff'; c.beginPath(); c.moveTo(210, 0); c.lineTo(300, 0); c.lineTo(110, 420); c.lineTo(20, 420); c.fill();
            c.globalAlpha = 1; c.fillStyle = ink; c.textAlign = 'center'; c.font = '400 148px Anton'; c.fillText(score, 150, 260);
            c.fillStyle = line; c.fillRect(90, 310, 120, 14);
          });
          const plaque = new T.Group();
          plaque.add(extrude(shape, 0.1, 0.03, standard(fill, 0.7, 0.28)));
          const sheet = face(shape, w, h, texture, (map) => standard(0x999999, 0.1, 0.35, { map, emissive: 0xffffff, emissiveMap: map, emissiveIntensity: 0.5 }));
          sheet.position.z = 0.086;
          plaque.add(sheet);
          plaque.position.set(x, -0.04, z);
          plaque.rotation.set(0, turn, -x * 0.28);
          group.add(plaque);
        });
        return group;
      },
      gear() {
        const teeth = 9;
        const step = (Math.PI * 2) / teeth;
        const points = [];
        for (let i = 0; i < teeth; i += 1) {
          [[0.76, 0], [0.76, 0.24], [1, 0.33], [1, 0.67], [0.76, 0.76]].forEach(([r, part]) => {
            points.push([r * Math.cos((i + part) * step), r * Math.sin((i + part) * step)]);
          });
        }
        const shape = polygon(points);
        const hole = new T.Path();
        hole.absarc(0, 0, 0.36, 0, Math.PI * 2, true);
        shape.holes.push(hole);
        const group = new T.Group();
        group.add(extrude(shape, 0.26, 0.06, standard(0xaeb3a4, 0.92, 0.26)));
        const ring = new T.Mesh(new T.TorusGeometry(0.44, 0.05, 14, 48), glow(0x8fc400, LIME, 0.4));
        ring.position.z = 0.19;
        group.add(ring);
        group.userData.turn = true;
        return group;
      },
      heart() {
        const s = new T.Shape();
        s.moveTo(0, -0.92);
        s.bezierCurveTo(-0.5, -0.5, -1, -0.1, -1, 0.36);
        s.bezierCurveTo(-1, 0.98, -0.28, 1.06, 0, 0.5);
        s.bezierCurveTo(0.28, 1.06, 1, 0.98, 1, 0.36);
        s.bezierCurveTo(1, -0.1, 0.5, -0.5, 0, -0.92);
        s.closePath();
        const group = new T.Group();
        group.add(extrude(s, 0.3, 0.12, glow(0x86b800, LIME, 0.12)));
        const line = standard(0x0c0e08, 0, 0.4);
        const beat = [[-0.86, 0.1], [-0.42, 0.1], [-0.22, 0.46], [0.02, -0.42], [0.22, 0.2], [0.36, 0.1], [0.86, 0.1]].map(([x, y]) => new T.Vector3(x, y, 0.29));
        beat.slice(1).forEach((point, i) => {
          group.add(rod(beat[i], point, 0.05, line));
          const joint = new T.Mesh(new T.SphereGeometry(0.05, 10, 8), line);
          joint.position.copy(point);
          group.add(joint);
        });
        return group;
      },
      phone() {
        const group = new T.Group();
        group.add(extrude(rounded(0.5, 1.02, 0.16), 0.1, 0.03, standard(0x2b2e27, 0.9, 0.25)));
        const screen = new T.Mesh(new T.ShapeGeometry(rounded(0.47, 0.99, 0.14)), new T.MeshBasicMaterial({ color: 0x050604 }));
        screen.position.z = 0.085;
        const mark = logo(0.34, 0.05, LIME);
        mark.position.z = 0.12;
        group.add(screen, mark);
        return group;
      },
      watch() {
        const group = new T.Group();
        group.add(extrude(rounded(0.56, 0.67, 0.25), 0.2, 0.06, standard(0x8d9187, 0.95, 0.24)));
        const texture = painted(560, 670, (c) => {
          c.fillStyle = '#000'; c.fillRect(0, 0, 560, 670);
          c.fillStyle = '#B4F100'; c.font = '800 38px Archivo'; c.fillText(gettext('EN JUEGO'), 70, 150);
          c.font = '400 142px Anton'; c.fillText('1:12:40', 66, 316);
          c.fillStyle = '#FF5C63'; c.beginPath(); c.arc(92, 412, 20, 0, 7); c.fill();
          c.fillStyle = '#F4F5F1'; c.font = '400 104px Anton'; c.fillText('148', 134, 452);
          c.font = '400 76px Anton'; c.fillText('486', 66, 566);
          c.fillStyle = '#C3C6BC'; c.font = '600 44px Archivo'; c.fillText('kcal', 200, 564);
        });
        const screen = face(rounded(0.52, 0.63, 0.22), 1.04, 1.26, texture, (map) => new T.MeshBasicMaterial({ map }));
        screen.position.z = 0.163;
        const crown = new T.Mesh(new T.CylinderGeometry(0.1, 0.1, 0.09, 30), standard(LIME, 0.4, 0.35));
        crown.rotation.z = Math.PI / 2;
        crown.position.set(0.66, 0.24, 0);
        group.add(screen, crown, strap(1), strap(-1));
        group.scale.setScalar(0.84);
        return group;
      },
    };

    // Media correa: una banda que se curva hacia atrás. ``side`` es 1 arriba y -1 abajo.
    function strap(side) {
      const steps = 26;
      const vertices = [];
      const faces = [];
      for (let i = 0; i <= steps; i += 1) {
        const angle = (i / steps) * 1.62;
        const y = side * (0.62 + Math.sin(angle) * 0.52);
        const z = -0.04 - (1 - Math.cos(angle)) * 0.56;
        const width = 0.41 * (1 - (i / steps) * 0.1);
        [[-1, 1], [1, 1], [1, -1], [-1, -1]].forEach(([x, wall]) => {
          vertices.push(x * width, y + side * Math.sin(angle) * 0.055 * wall, z + Math.cos(angle) * 0.055 * wall);
        });
        if (i) {
          const base = (i - 1) * 4;
          for (let j = 0; j < 4; j += 1) {
            const next = (j + 1) % 4;
            faces.push(base + j, base + next, base + 4 + j, base + next, base + 4 + next, base + 4 + j);
          }
        }
      }
      let geometry = new T.BufferGeometry();
      geometry.setAttribute('position', new T.Float32BufferAttribute(vertices, 3));
      geometry.setIndex(faces);
      geometry = geometry.toNonIndexed();
      geometry.computeVertexNormals();
      return new T.Mesh(geometry, standard(0x23261f, 0, 0.75, { side: T.DoubleSide }));
    }

    // Relieve de la media: las dos curvas, o las barras de cada nivel de esfuerzo. Coordenadas del dibujo plano (600 x 400).
    function relief(scale, data, which) {
      const group = new T.Group();
      const depth = 74;
      const point = (x, y, z) => new T.Vector3((x - 300) * scale, (202.5 - y) * scale, (z - depth / 2) * scale);
      const wire = standard(0x8f9684, 0.8, 0.3);
      const frame = (from, to, radius) => group.add(rod(point(...from), point(...to), radius * scale, wire));
      for (let i = 0; i <= 4; i += 1) frame([34 + i * 133, data.floor, -16], [34 + i * 133, data.floor, depth + 26], 0.8);
      frame([34, data.floor, -16], [566, data.floor, -16], 0.8);
      frame([34, data.floor, depth + 26], [566, data.floor, depth + 26], 1.4);

      const styles = {
        main: { body: 0x8fbf00, side: 0x3e5210, tint: LIME, line: glow(0x4f6b00, LIME, 0.85, 0.25) },
        other: { body: 0x8b8f84, side: 0x565a50, tint: 0xffffff, line: glow(LIGHT, LIGHT, 0.5) },
      };
      const block = (points, style, near, far) => {
        const outline = [[points[0][0], data.floor], ...points, [points[points.length - 1][0], data.floor]];
        const shape = polygon(outline.map(([x, y]) => [(x - 300) * scale, (202.5 - y) * scale]));
        const skin = (color) => standard(color, 0.08, 0.45, { emissive: style.tint, emissiveIntensity: 0.06 });
        const mesh = new T.Mesh(new T.ExtrudeGeometry(shape, { depth: (far - near) * scale, bevelEnabled: false }), [skin(style.body), skin(style.side)]);
        mesh.position.z = (near - depth / 2) * scale;
        group.add(mesh);
        points.slice(1).forEach((p, i) => group.add(rod(point(...points[i], far), point(...p, far), 2.1 * scale, style.line)));
      };
      if (which === 'effort') {
        data.bars.forEach(([x, own, other]) => {
          block([[x - 50, own], [x - 3, own]], styles.main, 10, 74);
          block([[x + 3, other], [x + 50, other]], styles.other, 10, 74);
        });
      } else {
        data.ridges.forEach((ridge, i) => block(ridge.points, ridge.main ? styles.main : styles.other, i ? 50 : 0, i ? 84 : 34));
      }
      return group;
    }

    // ---------- Escena ----------
    let backdrop = null;
    let drawing = null;
    let objects = [];
    const pointer = { x: 0, y: 0, softX: 0, softY: 0 };

    function soften(group, factor) {
      group.traverse((node) => [].concat(node.material || []).forEach((material) => {
        if (material.envMapIntensity === undefined || material.userData.soft) return;
        material.envMapIntensity *= factor;
        material.userData.soft = true;
      }));
    }

    function remove(layer, group) {
      if (!group) return;
      layer.scene.remove(group);
      group.traverse((node) => {
        node.geometry?.dispose();
        [].concat(node.material || []).forEach((material) => { material.map?.dispose(); material.dispose(); });
      });
    }

    function build() {
      if (!stage.clientWidth) return;
      fit(back);
      fit(front);
      remove(back, backdrop);
      remove(front, drawing);
      objects.forEach((o) => remove(front, o.group));

      backdrop = logo(Math.min(stage.clientHeight * 0.86, 620), 60, 0x12160a);
      backdrop.position.set(stage.clientWidth * 0.16, 10, -520);
      backdrop.children.forEach((mesh) => { mesh.material.transparent = true; mesh.material.opacity = 0.75; });
      soften(backdrop, 0.16);
      back.scene.add(backdrop);

      drawing = null;
      const slot = stage.querySelector('[data-drawing]');
      if (slot && drawingData) {
        const box = place(front, slot);
        drawing = new T.Group();
        drawing.add(relief(box.width / 600, drawingData, view));
        drawing.position.set(box.x, box.y, 0);
        soften(drawing, 0.4);
        front.scene.add(drawing);
      }

      // is-3d antes de medir: los huecos de los objetos solo ocupan sitio con 3D.
      objects = [...stage.querySelectorAll('[data-object]')].map((element) => {
        const box = place(front, element);
        const group = new T.Group();
        const piece = pieces[element.dataset.object]();
        const holder = new T.Group();
        holder.add(piece);
        holder.scale.setScalar(Math.min(box.width, box.height) / 2);
        group.add(holder);
        group.position.set(box.x, box.y, 60);
        soften(group, 0.42);
        front.scene.add(group);
        return { group, piece, card: element.closest('a'), hover: 0, turn: Number(element.dataset.turn || -0.45) };
      });
    }

    function draw(ms) {
      const t = reduce.matches ? 0 : ms / 1000;
      pointer.softX += (pointer.x - pointer.softX) * 0.07;
      pointer.softY += (pointer.y - pointer.softY) * 0.07;
      const { softX, softY } = pointer;
      if (drawing) drawing.rotation.set(0.3 + softY * 0.05, -0.24 + softX * 0.1 + Math.sin(t * 0.6) * 0.025, 0);
      if (backdrop) backdrop.rotation.set(0.12 + softY * 0.04, -0.5 + softX * 0.08 + Math.sin(t * 0.3) * 0.06, 0.12);
      objects.forEach((o, i) => {
        const active = o.card?.matches(':hover, :focus-visible') ? 1 : 0;
        o.hover = reduce.matches ? 0 : o.hover + (active - o.hover) * 0.1;
        o.group.rotation.set(0.14 + softY * 0.1, o.turn + softX * 0.2 + Math.sin(t * 0.8 + i) * 0.12 + o.hover * 0.55, 0);
        o.group.scale.setScalar(1 + o.hover * 0.12);
        if (o.piece.userData.turn) o.piece.rotation.z = t * 0.25 + o.hover * 0.8;
        o.piece.children.forEach((child) => { if (child.userData.spin) child.rotation.set(t * 0.7, t, 0); });
      });
      back.renderer.render(back.scene, back.camera);
      front.renderer.render(front.scene, front.camera);
    }

    let frame = 0;
    let last = 0;
    let slow = 0;
    let until = 0;
    let visible = true;
    let idle = true;
    function loop(ms) {
      frame = 0;
      if (last && ms - last > 60) slow += 1;
      else if (slow) slow -= 0.25;
      if (slow > 5) idle = false;
      last = ms;
      draw(ms);
      if (visible && !reduce.matches && (idle || ms < until)) frame = requestAnimationFrame(loop);
      else last = 0;
    }
    function wake() { if (!frame) frame = requestAnimationFrame(loop); }

    stage.prepend(back.canvas);
    stage.append(front.canvas);
    stage.classList.add('is-3d');
    rebuild = () => { build(); wake(); };
    rebuild();
    new ResizeObserver(rebuild).observe(stage);
    new IntersectionObserver((entries) => {
      visible = entries[entries.length - 1].isIntersecting;
      if (visible) wake();
    }).observe(stage);
    reduce.addEventListener('change', wake);
    if (!reduce.matches) {
      stage.addEventListener('pointermove', (event) => {
        const box = stage.getBoundingClientRect();
        pointer.x = ((event.clientX - box.left) / box.width) * 2 - 1;
        pointer.y = ((event.clientY - box.top) / box.height) * 2 - 1;
        until = performance.now() + 900;
        wake();
      });
    }
  }

  // Los textos de las piezas se pintan con las fuentes de la web: hay que esperarlas.
  const fonts = document.fonts ? Promise.all(['400 80px Anton', '600 20px Archivo', '800 20px Archivo'].map((f) => document.fonts.load(f, 'EN JUEGO 0123'))) : null;
  Promise.all([loadThree(), Promise.resolve(fonts).catch(() => {})]).then(start).catch(() => {
    // Sin WebGL o sin la biblioteca: se queda el dibujo plano, y no queda ningún lienzo a medias.
    stage.classList.remove('is-3d');
    stage.querySelectorAll(':scope > canvas').forEach((canvas) => canvas.remove());
  });
})();
