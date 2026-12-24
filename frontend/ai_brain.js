/* Animated AI brain of "Mi plan" (decorative, no libraries). It fires faster while the plan is really
   being calculated and calms down when the answer arrives. Its text is written by mi_plan.js. */
"use strict";
(function () {
  const canvas = document.getElementById("mp-brain-canvas");
  const box = document.getElementById("mp-brain");
  const ctx = canvas && canvas.getContext("2d");
  if (!ctx) { window.AIBrain = { set() {} }; return; }

  const still = window.matchMedia("(prefers-reduced-motion: reduce)");
  const COLORS = { thinking: [96, 165, 250], done: [94, 234, 212], entry: [74, 222, 128], error: [248, 113, 113] };
  let seed = 11;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };

  // Folds of the cortex: 0 in a groove, 1 on a ridge.
  function fold(x, y, z) {
    const a = Math.sin(7.5 * x + 2.4 * Math.sin(4.2 * y + 1.3) + 1.6 * Math.sin(5 * z));
    const b = Math.sin(7 * y + 2.6 * Math.sin(3.8 * x + 0.6) - 1.2 * z);
    return Math.min(1, Math.abs(a * 0.65 + b * 0.6) * 2.1);
  }

  // x: back to front, y: down to up, z: left to right.
  function cortex(u, v) {
    const phi = Math.acos(1 - 2 * u), t = 2 * Math.PI * v;
    let x = Math.cos(t) * Math.sin(phi), y = Math.cos(phi), z = Math.sin(t) * Math.sin(phi);
    const f = fold(x, y, z);
    const r = 0.93 + 0.09 * f;
    if (y < 0) y *= 0.62 + 0.25 * Math.max(0, 1 - Math.abs(x - 0.15) * 1.8);   // flat base, temporal lobe
    y *= 1 - 0.14 * Math.max(0, x);                                             // lower forehead
    const side = z < 0 ? -1 : 1;
    y -= 0.13 * Math.exp(-(z * z) / 0.006) * (y > 0 ? 1 : 0);                   // gap between hemispheres
    return { x: x * r * 1.28, y: y * r * 0.92 + 0.1, z: z * r * 0.92 + side * 0.045, f };
  }

  const dots = [];
  for (let i = 0; i < 5200; i++) {
    const p = cortex(rnd(), rnd());
    if (p.f > 0.32) dots.push(p);                                               // grooves stay dark
  }
  for (let i = 0; i < 520; i++) {                                               // cerebellum, finely striped
    const phi = Math.acos(1 - 2 * (i + 0.5) / 520), t = i * 2.39996;
    const y = Math.cos(phi);
    dots.push({ x: -0.82 + 0.4 * Math.cos(t) * Math.sin(phi), y: -0.58 + 0.25 * y, z: 0.58 * Math.sin(t) * Math.sin(phi),
                f: 0.3 + 0.7 * Math.abs(Math.sin(y * 11)) });
  }
  for (let i = 0; i < 130; i++) {                                               // brain stem
    const k = i / 130, t = i * 2.39996, w = 0.15 - 0.05 * k;
    dots.push({ x: -0.32 - 0.16 * k + w * Math.cos(t), y: -0.5 - 0.55 * k, z: w * Math.sin(t), f: 0.55 });
  }

  const nodes = [];
  for (let i = 0; i < 120; i++) {
    const p = cortex((i + 0.5) / 120, (i * 0.618034 + 0.2) % 1), k = i % 3 ? 0.99 : 0.55;
    nodes.push({ x: p.x * k, y: p.y * k, z: p.z * k, heat: 0, links: [] });
  }
  const links = [];
  nodes.forEach((a, i) => {
    nodes.map((b, j) => [j, (a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2])
      .filter(([j]) => j !== i).sort((p, q) => p[1] - q[1]).slice(0, 4).forEach(([j]) => {
        if (links.some((l) => (l[0] === i && l[1] === j) || (l[0] === j && l[1] === i))) return;
        links.push([i, j]); a.links.push(j); nodes[j].links.push(i);
      });
  });

  let state = "thinking", color = COLORS.thinking.slice(), energy = 1, pulses = [];
  let width = 0, height = 0, angle = 0.35, before = 0, frame = 0, visible = true, wait = 0;

  function fire(from, hops) {
    nodes[from].heat = 1;
    const next = nodes[from].links;
    if (hops > 0 && next.length && pulses.length < 70) {
      pulses.push({ a: from, b: next[Math.floor(rnd() * next.length)], t: 0, hops });
    }
  }

  function resize() {
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    width = canvas.clientWidth; height = canvas.clientHeight;
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  function draw() {
    const scale = Math.min(width / 3.1, height / 2.45);
    const c = Math.cos(angle), s = Math.sin(angle), tilt = 0.16, ct = Math.cos(tilt), st = Math.sin(tilt);
    const project = (p) => {
      const x = p.x * c + p.z * s, z = -p.x * s + p.z * c;
      const y = p.y * ct - z * st, depth = p.y * st + z * ct, k = scale * (1 + depth * 0.1);
      return [width / 2 + x * k, height / 2 - (y - 0.04) * k, depth];
    };
    const rgb = color.map(Math.round).join(",");
    ctx.clearRect(0, 0, width, height);
    const glow = ctx.createRadialGradient(width / 2, height / 2, 0, width / 2, height / 2, Math.min(width, height) / 2);
    glow.addColorStop(0, `rgba(${rgb},${0.13 + 0.09 * energy})`); glow.addColorStop(1, `rgba(${rgb},0)`);
    ctx.fillStyle = glow; ctx.fillRect(0, 0, width, height);

    ctx.fillStyle = `rgb(${rgb})`;
    dots.forEach((p) => {
      const [x, y, depth] = project(p);
      const near = (depth + 1.3) / 2.6;
      ctx.globalAlpha = Math.max(0.03, near * near * near * (0.15 + 1.05 * p.f * p.f));
      const size = 0.6 + 1.2 * near * p.f;
      ctx.fillRect(x - size / 2, y - size / 2, size, size);
    });

    const at = nodes.map(project);
    ctx.lineWidth = 0.8; ctx.strokeStyle = `rgb(${rgb})`;
    links.forEach(([i, j]) => {
      const near = (at[i][2] + at[j][2] + 2.6) / 5.2;
      ctx.globalAlpha = 0.03 + 0.07 * near + 0.45 * Math.max(nodes[i].heat, nodes[j].heat) * near;
      ctx.beginPath(); ctx.moveTo(at[i][0], at[i][1]); ctx.lineTo(at[j][0], at[j][1]); ctx.stroke();
    });
    ctx.globalCompositeOperation = "lighter";
    nodes.forEach((n, i) => {
      if (n.heat < 0.03) return;
      const [x, y, depth] = at[i], near = (depth + 1.5) / 2.8, r = 3 + 8 * n.heat * near;
      const g = ctx.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, "rgba(255,255,255,.95)"); g.addColorStop(0.3, `rgba(${rgb},.75)`); g.addColorStop(1, `rgba(${rgb},0)`);
      ctx.globalAlpha = n.heat * near; ctx.fillStyle = g;
      ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.fill();
    });
    ctx.fillStyle = "#fff";
    pulses.forEach((p) => {
      const a = at[p.a], b = at[p.b];
      ctx.globalAlpha = 0.9;
      ctx.beginPath(); ctx.arc(a[0] + (b[0] - a[0]) * p.t, a[1] + (b[1] - a[1]) * p.t, 1.6, 0, 7); ctx.fill();
    });
    ctx.globalCompositeOperation = "source-over"; ctx.globalAlpha = 1;
  }

  function step(dt) {
    const target = COLORS[state];
    color = color.map((v, i) => v + (target[i] - v) * Math.min(1, dt * 2.5));
    energy += ((state === "thinking" ? 1 : 0.35) - energy) * Math.min(1, dt * 1.5);
    angle += dt * (0.16 + 0.3 * energy);
    nodes.forEach((n) => { n.heat *= Math.exp(-dt * 2.6); });
    wait -= dt;
    if (wait <= 0) { fire(Math.floor(rnd() * nodes.length), 5); wait = 0.42 - 0.34 * energy; }
    const arrived = [];
    pulses = pulses.filter((p) => { p.t += dt * (2 + 2 * energy); if (p.t >= 1) arrived.push(p); return p.t < 1; });
    arrived.forEach((p) => fire(p.b, p.hops - 1));
  }

  function loop(now) {
    frame = 0;
    step(Math.min(0.05, (now - before) / 1000 || 0.016)); before = now;
    draw(); start();
  }
  function start() {
    if (still.matches) { color = COLORS[state].slice(); draw(); return; }
    if (!frame && visible && !document.hidden) frame = requestAnimationFrame(loop);
  }

  resize();
  for (let i = 0; i < 40; i++) step(0.05);       // so the first picture is already alive
  window.addEventListener("resize", () => { resize(); draw(); });
  document.addEventListener("visibilitychange", start);
  still.addEventListener("change", start);
  if ("IntersectionObserver" in window) {
    new IntersectionObserver((entries) => { visible = entries[0].isIntersecting; start(); }).observe(canvas);
  }
  canvas.addEventListener("pointerdown", () => { if (still.matches) return; for (let i = 0; i < 14; i++) fire(Math.floor(rnd() * nodes.length), 4); start(); });

  window.AIBrain = { set(next) { state = COLORS[next] ? next : "done"; box.dataset.state = state; start(); } };
  start();
})();
