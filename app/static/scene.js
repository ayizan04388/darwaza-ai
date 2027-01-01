// 3D haveli ka darwaza. Chaar haal: "closed", "unlocked" (chaabi ghoomi), "open", aur knock() (bina key wale ko mana).
import * as THREE from "./three.min.js";

const HALF = 1.0, SPRING = 2.3, RISE = 1.0; // darwaze ke mehrab ka naap
const mix = (a, b, k) => a + (b - a) * k;
const ease = (t) => (t < 0.5 ? 4 * t ** 3 : 1 - (2 - 2 * t) ** 3 / 2);

const paint = (color, roughness = 0.75, metalness = 0) => new THREE.MeshStandardMaterial({ color, roughness, metalness });
const GREEN = paint("#0f7a66", 0.6), DARK = paint("#0a5547", 0.7), BRASS = paint("#e0a52e", 0.34, 0.45);
const PLASTER = paint("#fff1e2", 0.9), TRIM = paint("#f3b73a", 0.7), BLUE = paint("#1f6fb5", 0.75);

function mesh(geometry, material, parent, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(geometry, material);
  m.position.set(x, y, z);
  m.castShadow = m.receiveShadow = true;
  parent.add(m);
  return m;
}
const box = (w, h, d, ...rest) => mesh(new THREE.BoxGeometry(w, h, d), ...rest);

function many(geometry, material, places, parent) {
  const all = new THREE.InstancedMesh(geometry, material, places.length), one = new THREE.Object3D();
  places.forEach(({ at, scale = 1, turn = 0, color }, i) => {
    one.position.set(...at);
    one.scale.setScalar(scale);
    one.rotation.z = turn;
    one.updateMatrix();
    all.setMatrixAt(i, one.matrix);
    if (color) all.setColorAt(i, new THREE.Color(color));
  });
  all.castShadow = true;
  parent.add(all);
  return all;
}

// haveli wala lehardar mehrab: saat chhote ghere
function archPoints(grow = 0) {
  const points = [];
  for (let i = 0; i <= 112; i++) {
    const a = Math.PI * (i / 112), lobe = 0.89 + 0.11 * Math.abs(Math.sin(7 * a));
    const tip = 1 + 0.12 * Math.max(0, 1 - Math.abs(a - Math.PI / 2) * 5);
    points.push([-Math.cos(a) * (HALF * lobe + grow) / 0.89, SPRING + Math.sin(a) * (RISE * lobe * tip + grow)]);
  }
  return points;
}

function archShape(Kind, grow) {
  const points = archPoints(grow), path = new Kind();
  path.moveTo(points[0][0], 0);
  for (const [x, y] of points) path.lineTo(x, y);
  path.lineTo(points.at(-1)[0], 0);
  path.closePath();
  return path;
}

function buildFrame(parent) {
  const wall = new THREE.Shape();
  wall.moveTo(-1.62, 0); wall.lineTo(-1.62, 3.95); wall.lineTo(1.62, 3.95); wall.lineTo(1.62, 0); wall.closePath();
  wall.holes.push(archShape(THREE.Path, 0));
  mesh(new THREE.ExtrudeGeometry(wall, { depth: 0.26, bevelEnabled: false }), PLASTER, parent);
  const band = archShape(THREE.Shape, 0.13);
  band.holes.push(archShape(THREE.Path, 0));
  mesh(new THREE.ExtrudeGeometry(band, { depth: 0.07, bevelEnabled: false }), TRIM, parent, 0, 0, 0.26);

  for (const side of [-1, 1]) {
    box(0.3, 0.42, 0.2, TRIM, parent, side * 1.43, 0.21, 0.33);
    mesh(new THREE.CylinderGeometry(0.095, 0.115, 2.75, 20), PLASTER, parent, side * 1.43, 1.8, 0.33);
    for (const y of [0.5, 1.8, 3.1]) mesh(new THREE.TorusGeometry(0.115, 0.032, 10, 24), BLUE, parent, side * 1.43, y, 0.33).rotation.x = Math.PI / 2;
    box(0.34, 0.2, 0.24, TRIM, parent, side * 1.43, 3.28, 0.33);
  }
  box(3.5, 0.16, 0.5, PLASTER, parent, 0, 4.03, 0.2);
  box(3.66, 0.1, 0.6, TRIM, parent, 0, 4.16, 0.22);
  // upar chhote kangure
  many(new THREE.ConeGeometry(0.15, 0.34, 4), PLASTER, Array.from({ length: 11 }, (_, i) => ({ at: [-1.6 + i * 0.32, 4.38, 0.22] })), parent);

  // mehrab ke dono kone par phool
  for (const side of [-1, 1]) {
    const petals = Array.from({ length: 8 }, (_, i) => {
      const a = (i / 8) * Math.PI * 2;
      return { at: [side * 1.12 + Math.cos(a) * 0.12, 3.52 + Math.sin(a) * 0.12, 0.27], scale: 1 };
    });
    many(new THREE.SphereGeometry(0.062, 12, 8), BLUE, petals, parent);
    mesh(new THREE.SphereGeometry(0.07, 14, 10), TRIM, parent, side * 1.12, 3.52, 0.28);
  }
  box(3.7, 0.16, 0.95, PLASTER, parent, 0, -0.08, 0.42);
  box(4.3, 0.18, 1.55, paint("#f6dcc4", 0.95), parent, 0, -0.25, 0.62);
}

function buildLeaf(side, parent) {
  // kabza kinare par: poora pallu usi ke gird ghoomta hai
  const hinge = new THREE.Group(), width = 1.04, height = 3.42;
  hinge.position.set(side * 1.04, 0, -0.1);
  parent.add(hinge);
  const x = (-side * width) / 2;
  box(width - 0.012, height, 0.1, GREEN, hinge, x, height / 2, 0);
  for (const y of [0.5, 1.42, 2.34]) {
    for (const dx of [-0.24, 0.24]) {
      box(0.36, 0.66, 0.04, DARK, hinge, x + dx, y, 0.06);
      box(0.24, 0.54, 0.05, GREEN, hinge, x + dx, y, 0.08);
    }
  }
  const studs = [];
  for (const y of [0.07, 0.96, 1.88, 2.8]) {
    box(width - 0.03, 0.11, 0.03, BRASS, hinge, x, y, 0.065);
    for (let i = 0; i < 6; i++) studs.push({ at: [x - 0.42 + i * 0.168, y, 0.085] });
  }
  many(new THREE.SphereGeometry(0.036, 12, 8), BRASS, studs, hinge);
  const ring = new THREE.Group();
  ring.position.set(-side * 0.8, 1.86, 0.12);
  mesh(new THREE.SphereGeometry(0.055, 14, 10), BRASS, ring);
  mesh(new THREE.TorusGeometry(0.11, 0.02, 10, 28), BRASS, ring, 0, -0.12, 0.03);
  hinge.add(ring);
  return { hinge, ring, side };
}

function buildLock(parent) {
  const lock = new THREE.Group();
  lock.position.set(0, 1.42, 0.02);
  parent.add(lock);
  mesh(new THREE.TorusGeometry(0.15, 0.036, 12, 28, Math.PI), paint("#c9ccd2", 0.3, 0.6), lock, 0, 0.13, 0.04);
  box(0.46, 0.4, 0.13, BRASS, lock, 0, -0.06, 0.05);
  const hole = paint("#3b2305", 0.9);
  mesh(new THREE.CircleGeometry(0.045, 20), hole, lock, 0, -0.03, 0.118);
  box(0.034, 0.12, 0.002, hole, lock, 0, -0.1, 0.118);

  const key = new THREE.Group(), gold = paint("#ffd057", 0.25, 0.5);
  mesh(new THREE.TorusGeometry(0.14, 0.035, 12, 30), gold, key, 0, 0, 0.78);
  key.children[0].rotation.y = Math.PI / 2;
  mesh(new THREE.CylinderGeometry(0.03, 0.03, 0.64, 14), gold, key, 0, 0, 0.32).rotation.x = Math.PI / 2;
  box(0.03, 0.13, 0.06, gold, key, 0, -0.07, 0.06);
  box(0.03, 0.09, 0.05, gold, key, 0, -0.05, 0.16);
  lock.add(key);
  return { lock, key };
}

function buildToran(parent) {
  // genda phool ki teen jhaalar aur aam ke patte
  const toran = new THREE.Group();
  toran.position.set(0, 3.72, 0.5);
  parent.add(toran);
  const flowers = [], leaves = [];
  for (let s = 0; s < 4; s++) {
    const x0 = -1.44 + s * 0.72;
    for (let i = 0; i <= 11; i++) {
      const k = i / 11;
      flowers.push({ at: [x0 + k * 0.72, -0.34 * 4 * k * (1 - k), 0], scale: 0.9 + 0.25 * ((i * 7) % 3) / 2, color: i % 2 ? "#ff8a00" : "#ffc21a" });
    }
  }
  for (let s = 0; s <= 4; s++) {
    for (let i = 1; i <= 4; i++) flowers.push({ at: [-1.44 + s * 0.72, -i * 0.1, 0.02], color: i % 2 ? "#ffc21a" : "#ff8a00" });
    leaves.push({ at: [-1.44 + s * 0.72, -0.58, 0.02], turn: Math.PI });
  }
  many(new THREE.SphereGeometry(0.056, 12, 8), new THREE.MeshStandardMaterial({ roughness: 0.95 }), flowers, toran);
  many(new THREE.ConeGeometry(0.055, 0.24, 8), paint("#3c9a3a", 0.8), leaves, toran);
  return toran;
}

function glow(stops) {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const g = c.getContext("2d"), fill = g.createRadialGradient(128, 128, 6, 128, 128, 128);
  stops.forEach(([at, color]) => fill.addColorStop(at, color));
  g.fillStyle = fill;
  g.fillRect(0, 0, 256, 256);
  const texture = new THREE.CanvasTexture(c);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

export function createScene(canvas, { still = false } = {}) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(28, 1, 0.1, 60);

  scene.add(new THREE.HemisphereLight("#fff6ee", "#d98aa6", 1.5));
  const sun = new THREE.DirectionalLight("#fff0d6", 2.1);
  sun.position.set(-4, 7, 7);
  sun.castShadow = true;
  sun.shadow.mapSize.set(1024, 1024);
  Object.assign(sun.shadow.camera, { left: -4, right: 4, top: 5, bottom: -3 });
  sun.shadow.bias = -0.0008;
  sun.shadow.normalBias = 0.02;
  scene.add(sun);

  const house = new THREE.Group();
  house.position.y = -1.95;
  scene.add(house);
  // deewar page ka apna rang hai; yahan sirf us par padne wali parchhai hai
  const shade = mesh(new THREE.PlaneGeometry(1, 1), new THREE.ShadowMaterial({ opacity: 0.22 }), house, 0, 0, -0.02);
  shade.castShadow = false;
  const gap = new THREE.Shape();
  gap.moveTo(-7, -0.34); gap.lineTo(7, -0.34); gap.lineTo(7, 8); gap.lineTo(-7, 8); gap.closePath();
  gap.holes.push(archShape(THREE.Path, 0.5));
  shade.geometry = new THREE.ExtrudeGeometry(gap, { depth: 0.001, bevelEnabled: false });

  const ground = mesh(new THREE.PlaneGeometry(14, 6), new THREE.ShadowMaterial({ opacity: 0.25 }), house, 0, -0.341, 2.9);
  ground.rotation.x = -Math.PI / 2;
  ground.castShadow = false;

  buildFrame(house);
  const leaves = [buildLeaf(-1, house), buildLeaf(1, house)];
  const { lock, key } = buildLock(house);
  const toran = buildToran(house);

  const inside = new THREE.Mesh(
    new THREE.PlaneGeometry(2.65, 3.9),
    new THREE.MeshBasicMaterial({ map: glow([[0, "#fffbe8"], [0.45, "#ffe08a"], [1, "#ff9a1f"]]) }),
  );
  inside.position.set(-0.42, 1.75, -1.15); // thoda baayein, kyunki darwaza tirchha dikhta hai
  house.add(inside);
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(2.3, 1.1), new THREE.MeshBasicMaterial({ color: "#ffb648" }));
  floor.rotation.x = -Math.PI / 2;
  floor.position.set(-0.3, 0.002, -0.62);
  house.add(floor);
  const lamp = new THREE.PointLight("#ffc061", 0, 7, 1.5);
  lamp.position.set(-0.1, 1.5, -0.45);
  house.add(lamp);

  // darwaze se aate-jaate sandesh
  const notes = many(new THREE.BoxGeometry(0.17, 0.11, 0.012), new THREE.MeshBasicMaterial({ color: "#fffdf3" }), Array.from({ length: 14 }, () => ({ at: [0, -50, 0] })), house);
  notes.castShadow = false;
  const flight = Array.from({ length: 14 }, (_, i) => ({ t: i / 14, x: Math.sin(i * 2.4) * 0.5, y: 1.1 + ((i * 0.37) % 1) * 1.2, spin: i }));
  const ghost = new THREE.Object3D();

  let state = "closed", clock = 0, knocking = 0;
  const now = { key: 0, turn: 0, open: 0 }; // 0 se 1
  const pointer = { x: 0, y: 0 }, look = { x: 0, y: 0 };

  function step(dt) {
    clock += dt;
    const want = { key: state === "closed" ? 0 : 1, open: state === "open" ? 1 : 0 };
    const toward = (name, goal, speed) => (now[name] += Math.sign(goal - now[name]) * Math.min(Math.abs(goal - now[name]), dt * speed));
    toward("key", want.key, 1.5);
    toward("turn", want.key && now.key > 0.98 ? 1 : 0, 2.2);
    toward("open", want.open && now.turn > 0.98 ? 1 : 0, 0.85);
    knocking = Math.max(0, knocking - dt * 1.3);

    const k = ease(now.key), open = ease(now.open), shake = Math.sin(clock * 48) * knocking * knocking;
    key.visible = now.key > 0.01;
    key.position.set(mix(1.5, 0, k), mix(-0.9, -0.03, k), mix(2.4, 0.06, k));
    key.rotation.set(0, mix(1.3, 0, k), mix(2.6, 0, k) + ease(now.turn) * (Math.PI / 2));
    lock.position.x = shake * 0.03;
    lock.rotation.z = shake * 0.12;
    lock.position.y = mix(1.42, 1.34, ease(now.turn));
    lock.scale.setScalar(Math.max(0.001, 1 - Math.min(1, now.open * 5)));
    for (const { hinge, ring, side } of leaves) {
      hinge.rotation.y = side * (open * 1.42 - Math.abs(shake) * 0.03);
      ring.rotation.x = -Math.abs(shake) * 0.5;
    }
    toran.rotation.x = Math.sin(clock * 1.1) * 0.05;
    toran.rotation.z = Math.sin(clock * 0.7) * 0.006;
    lamp.intensity = open * 9;

    flight.forEach((f, i) => {
      f.t = (f.t + dt * 0.42) % 1;
      const out = i % 2, z = out ? mix(-1, 2.6, f.t) : mix(2.6, -1, f.t);
      ghost.position.set(f.x * mix(1, 1.9, Math.max(0, z) / 2.6), f.y + Math.sin(clock * 2 + i) * 0.07, z);
      ghost.rotation.set(Math.sin(clock + f.spin) * 0.5, Math.cos(clock * 1.2 + f.spin) * 0.7, 0.2);
      ghost.scale.setScalar(Math.max(0.0001, Math.sin(Math.PI * f.t) * Math.max(0, now.open * 2 - 1)));
      ghost.updateMatrix();
      notes.setMatrixAt(i, ghost.matrix);
    });
    notes.instanceMatrix.needsUpdate = true;

    look.x += (pointer.x - look.x) * Math.min(1, dt * 3);
    look.y += (pointer.y - look.y) * Math.min(1, dt * 3);
    house.rotation.set(0.05 + look.y * 0.04, -0.36 + look.x * 0.13, 0);
  }

  function resize() {
    const { clientWidth: w, clientHeight: h } = canvas;
    if (!w || !h) return;
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.position.set(0, 0.35, Math.max(13.2, 9.6 / camera.aspect));
    camera.lookAt(0, 0.12, 0);
    camera.updateProjectionMatrix();
    if (still) renderer.render(scene, camera);
  }

  const settle = () => { for (let i = 0; i < 90; i++) step(0.05); renderer.render(scene, camera); };
  let last = 0, visible = true;
  function frame(time) {
    if (!visible) return;
    step(Math.min(0.05, (time - last) / 1000 || 0));
    last = time;
    renderer.render(scene, camera);
    requestAnimationFrame(frame);
  }

  resize();
  new ResizeObserver(resize).observe(canvas);
  if (still) settle();
  else {
    addEventListener("pointermove", (e) => {
      pointer.x = (e.clientX / innerWidth) * 2 - 1;
      pointer.y = (e.clientY / innerHeight) * 2 - 1;
    }, { passive: true });
    new IntersectionObserver(([entry]) => {
      const before = visible;
      visible = entry.isIntersecting;
      if (visible && !before) { last = performance.now(); requestAnimationFrame(frame); }
    }).observe(canvas);
    requestAnimationFrame(frame);
  }

  return {
    set(next) { state = next; if (still) settle(); },
    knock() { if (!still) knocking = 1; },
  };
}
