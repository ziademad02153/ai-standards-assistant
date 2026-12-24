import { useEffect, useRef } from 'react';

// WebGL particle field matching Google Antigravity's dark-section physics,
// Poisson-disk distribution, capsule SDF, breathing ring, and weighted lag,
// rendered in PhotonX's cyan palette (#3DCAFF -> #00AEEF -> #000000).

const VERT_SRC = `
precision mediump float;

attribute vec2 aHome;
attribute float aSeed;

uniform float uTime;
uniform float uDpr;
uniform float uAspect;
uniform vec2 uRingPos;
uniform float uRingRadius;

varying float vAngle;
varying float vScale;
varying float vColorMix;

// Compact 3D simplex noise (Ashima / Ian McEwan)
vec3 mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 mod289(vec4 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 permute(vec4 x) { return mod289(((x * 34.0) + 1.0) * x); }
vec4 taylorInvSqrt(vec4 r) { return 1.79284291400159 - 0.85373472095314 * r; }

float snoise(vec3 v) {
  const vec2 C = vec2(1.0 / 6.0, 1.0 / 3.0);
  const vec4 D = vec4(0.0, 0.5, 1.0, 2.0);
  vec3 i = floor(v + dot(v, C.yyy));
  vec3 x0 = v - i + dot(i, C.xxx);
  vec3 g = step(x0.yzx, x0.xyz);
  vec3 l = 1.0 - g;
  vec3 i1 = min(g.xyz, l.zxy);
  vec3 i2 = max(g.xyz, l.zxy);
  vec3 x1 = x0 - i1 + C.xxx;
  vec3 x2 = x0 - i2 + C.yyy;
  vec3 x3 = x0 - D.yyy;
  i = mod289(i);
  vec4 p = permute(permute(permute(
    i.z + vec4(0.0, i1.z, i2.z, 1.0))
    + i.y + vec4(0.0, i1.y, i2.y, 1.0))
    + i.x + vec4(0.0, i1.x, i2.x, 1.0));
  float n_ = 0.142857142857;
  vec3 ns = n_ * D.wyz - D.xzx;
  vec4 j = p - 49.0 * floor(p * ns.z * ns.z);
  vec4 x_ = floor(j * ns.z);
  vec4 y_ = floor(j - 7.0 * x_);
  vec4 x = x_ * ns.x + ns.yyyy;
  vec4 y = y_ * ns.x + ns.yyyy;
  vec4 h = 1.0 - abs(x) - abs(y);
  vec4 b0 = vec4(x.xy, y.xy);
  vec4 b1 = vec4(x.zw, y.zw);
  vec4 s0 = floor(b0) * 2.0 + 1.0;
  vec4 s1 = floor(b1) * 2.0 + 1.0;
  vec4 sh = -step(h, vec4(0.0));
  vec4 a0 = b0.xzyw + s0.xzyw * sh.xxyy;
  vec4 a1 = b1.xzyw + s1.xzyw * sh.zzww;
  vec3 p0 = vec3(a0.xy, h.x);
  vec3 p1 = vec3(a0.zw, h.y);
  vec3 p2 = vec3(a1.xy, h.z);
  vec3 p3 = vec3(a1.zw, h.w);
  vec4 norm = taylorInvSqrt(vec4(dot(p0,p0), dot(p1,p1), dot(p2,p2), dot(p3,p3)));
  p0 *= norm.x; p1 *= norm.y; p2 *= norm.z; p3 *= norm.w;
  vec4 m = max(0.6 - vec4(dot(x0,x0), dot(x1,x1), dot(x2,x2), dot(x3,x3)), 0.0);
  m = m * m;
  return 42.0 * dot(m * m, vec4(dot(p0,x0), dot(p1,x1), dot(p2,x2), dot(p3,x3)));
}

void main() {
  float t = uTime * 0.45;

  // Multi-scale simplex drift matching Antigravity (* 0.03 mid + * 0.005 fine)
  vec2 driftMid = vec2(
    snoise(vec3(aHome * 1.6 + vec2(12.3, 4.7), t * 0.35)),
    snoise(vec3(aHome * 1.6 + vec2(31.7, 19.2), t * 0.35))
  ) * 0.03;
  vec2 driftFine = vec2(
    snoise(vec3(aHome * 4.5 + vec2(5.1, 29.4), t * 0.65)),
    snoise(vec3(aHome * 4.5 + vec2(17.8, 8.2), t * 0.65))
  ) * 0.005;
  vec2 pos = aHome + driftMid + driftFine;

  vec2 d = pos - uRingPos;
  float dist = length(d);
  vec2 dir = dist > 0.0001 ? d / dist : vec2(1.0, 0.0);

  // Subtle radial sine/cosine wave like Antigravity
  pos += vec2(sin(dist * 6.0 - uTime * 1.2), cos(dist * 6.0 - uTime * 1.2)) * 0.008 * clamp(dist, 0.0, 1.0);

  // Wide, sweeping Antigravity ring (large hollow center, broad airy band)
  float w1 = 0.34;
  float w2 = 0.11;
  float band = smoothstep(uRingRadius - w1 * 1.05, uRingRadius, dist)
             - smoothstep(uRingRadius, uRingRadius + w1 * 1.25, dist);
  float ridge = smoothstep(uRingRadius - w2 * 1.1, uRingRadius, dist)
              - smoothstep(uRingRadius, uRingRadius + w2 * 1.1, dist);

  // Subtle pinpoint flecks outside/around the ring (clean & sparse, never cluttered)
  float outer = smoothstep(uRingRadius - 0.10, uRingRadius + 0.30, dist);
  float ambNoise = snoise(vec3(aHome * 1.1 + vec2(7.1, 23.4), t * 0.24)) * 0.5 + 0.5;
  float ambient = outer * smoothstep(0.32, 0.92, ambNoise) * 0.28;

  float scale = clamp(
    pow(max(0.0, band), 1.35) * 0.85 + pow(max(0.0, ridge), 1.8) * 0.45 + ambient,
    0.0,
    1.20
  );

  // Smooth outward radial push on the ring edge
  float push = pow(max(0.0, ridge), 0.75) * 0.07 + pow(max(0.0, band), 1.2) * 0.035;
  pos += dir * push;

  // Clean radial orientation with mild organic flow
  float angleNoise = snoise(vec3(aHome * 2.2 + vec2(5.0, 11.0), t * 0.4)) * 0.28;
  vAngle = atan(dir.y, dir.x) + angleNoise;

  // Balanced Antigravity spectrum: vibrant blue + violet + coral red
  float cNoise = snoise(vec3(aHome * 0.8 + vec2(41.0, 17.0), t * 0.22)) * 0.5 + 0.5;
  float sweep = clamp((pos.x - uRingPos.x) * 0.65 + 0.42, 0.0, 1.0);
  vColorMix = clamp(mix(sweep, cNoise, 0.45), 0.0, 1.0);
  vScale = scale;

  // Crisp Antigravity pill sizing: ~2px pinpoint dots -> ~7.5px chunky short capsules
  float px = (2.0 + scale * 6.0) * uDpr;
  gl_PointSize = scale < 0.08 ? 0.0 : px;
  gl_Position = vec4(pos.x / uAspect, pos.y, 0.0, 1.0);
}
`;

const FRAG_SRC = `
precision mediump float;

varying float vAngle;
varying float vScale;
varying float vColorMix;

// Antigravity exact signed distance rounded box
float sdRoundBox(vec2 p, vec2 b, float r) {
  vec2 q = abs(p) - b + r;
  return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}

void main() {
  if (vScale < 0.08) discard;

  vec2 uv = gl_PointCoord - 0.5;
  uv.y = -uv.y;

  float c = cos(-vAngle);
  float s = sin(-vAngle);
  vec2 ruv = vec2(uv.x * c - uv.y * s, uv.x * s + uv.y * c);

  // Crisp, chunky Antigravity short rounded capsules (solid vector-like edges)
  float stretch = smoothstep(0.14, 0.72, vScale);
  vec2 halfSize = mix(vec2(0.20, 0.18), vec2(0.42, 0.185), stretch);
  float dist = sdRoundBox(ruv, halfSize, halfSize.y);
  float shape = smoothstep(0.045, -0.025, dist);
  if (shape < 0.01) discard;

  // Antigravity palette with prominent blue alongside violet and coral red
  vec3 agBlue   = vec3(0.173, 0.455, 1.000); // vibrant Google/Antigravity blue
  vec3 agViolet = vec3(0.560, 0.300, 0.920); // crisp violet
  vec3 agRed    = vec3(0.973, 0.259, 0.290); // coral red

  vec3 col = vColorMix < 0.55
    ? mix(agBlue, agViolet, vColorMix / 0.55)
    : mix(agViolet, agRed, (vColorMix - 0.55) / 0.45);

  float alpha = shape * smoothstep(0.08, 0.22, vScale) * (0.45 + 0.53 * clamp(vScale, 0.0, 1.0));
  if (alpha < 0.01) discard;

  gl_FragColor = vec4(col * alpha, alpha);
}
`;

function compile(gl, type, src) {
  const sh = gl.createShader(type);
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    gl.deleteShader(sh);
    return null;
  }
  return sh;
}

// Fast Bridson Poisson-disk sampler (organic Antigravity spread, zero grid lines)
function samplePoisson(width, height, minDist, maxPoints = 5500) {
  const cellSize = minDist / Math.SQRT2;
  const cols = Math.ceil(width / cellSize);
  const rows = Math.ceil(height / cellSize);
  const grid = new Int32Array(cols * rows).fill(-1);
  const pts = [];
  const active = [];

  // Deterministic LCG
  let s = 4219;
  const rand = () => {
    s = (s * 16807) % 2147483647;
    return (s - 1) / 2147483646;
  };

  const add = (x, y) => {
    const idx = pts.length / 2;
    pts.push(x, y);
    active.push(idx);
    grid[Math.floor(y / cellSize) * cols + Math.floor(x / cellSize)] = idx;
  };

  add(width * 0.5, height * 0.5);
  const minDistSq = minDist * minDist;
  const k = 16;

  while (active.length && pts.length / 2 < maxPoints) {
    const pick = Math.floor(rand() * active.length);
    const baseIdx = active[pick];
    const bx = pts[baseIdx * 2];
    const by = pts[baseIdx * 2 + 1];
    let found = false;

    for (let t = 0; t < k; t++) {
      const ang = rand() * Math.PI * 2;
      const r = minDist * (1 + rand());
      const nx = bx + Math.cos(ang) * r;
      const ny = by + Math.sin(ang) * r;
      if (nx < 0 || nx >= width || ny < 0 || ny >= height) continue;

      const gx = Math.floor(nx / cellSize);
      const gy = Math.floor(ny / cellSize);
      let ok = true;
      const x0 = Math.max(0, gx - 2);
      const x1 = Math.min(cols - 1, gx + 2);
      const y0 = Math.max(0, gy - 2);
      const y1 = Math.min(rows - 1, gy + 2);

      for (let yy = y0; yy <= y1 && ok; yy++) {
        const rowOff = yy * cols;
        for (let xx = x0; xx <= x1; xx++) {
          const ni = grid[rowOff + xx];
          if (ni !== -1) {
            const dx = nx - pts[ni * 2];
            const dy = ny - pts[ni * 2 + 1];
            if (dx * dx + dy * dy < minDistSq) {
              ok = false;
              break;
            }
          }
        }
      }
      if (ok) {
        add(nx, ny);
        found = true;
        break;
      }
    }
    if (!found) {
      active[pick] = active[active.length - 1];
      active.pop();
    }
  }
  return pts;
}

export default function PhotonField({ className = '', spacing = 31, center = [0.56, 0.48], fixed = false }) {
  const ref = useRef(null);

  useEffect(() => {
    const canvas = ref.current;
    const host = fixed ? window : canvas?.parentElement;
    if (!canvas || !host) return;

    const gl = canvas.getContext('webgl', {
      alpha: true,
      antialias: false,
      depth: false,
      stencil: false,
      powerPreference: 'low-power',
      premultipliedAlpha: true,
    });
    if (!gl) return;

    const vs = compile(gl, gl.VERTEX_SHADER, VERT_SRC);
    const fs = compile(gl, gl.FRAGMENT_SHADER, FRAG_SRC);
    if (!vs || !fs) return;

    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      gl.deleteProgram(prog);
      return;
    }

    const aHome = gl.getAttribLocation(prog, 'aHome');
    const aSeed = gl.getAttribLocation(prog, 'aSeed');
    const uTime = gl.getUniformLocation(prog, 'uTime');
    const uDpr = gl.getUniformLocation(prog, 'uDpr');
    const uAspect = gl.getUniformLocation(prog, 'uAspect');
    const uRingPos = gl.getUniformLocation(prog, 'uRingPos');
    const uRingRadius = gl.getUniformLocation(prog, 'uRingRadius');

    const vbo = gl.createBuffer();
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let w = 0;
    let h = 0;
    let dpr = 1;
    let aspect = 1;
    let count = 0;
    let raf = 0;
    let visible = true;
    let lost = false;

    const toNorm = (nx, ny) => [(nx * 2 - 1) * aspect, 1 - ny * 2];
    const ring = { x: 0, y: 0, init: false };
    const pointer = { x: 0, y: 0, active: false };

    const buildField = () => {
      const pad = spacing * 2;
      const pts = samplePoisson(w + pad * 2, h + pad * 2, spacing, reduce ? 1600 : 5200);
      count = pts.length / 2;
      const data = new Float32Array(count * 3);
      let s = 9187;
      for (let i = 0; i < count; i++) {
        const px = pts[i * 2] - pad;
        const py = pts[i * 2 + 1] - pad;
        s = (s * 16807) % 2147483647;
        data[i * 3] = ((px / w) * 2 - 1) * aspect;
        data[i * 3 + 1] = 1 - (py / h) * 2;
        data[i * 3 + 2] = (s - 1) / 2147483646;
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    };

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = rect.width;
      h = rect.height;
      aspect = w / h;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      gl.viewport(0, 0, canvas.width, canvas.height);
      buildField();
      if (!ring.init) {
        const [rx, ry] = toNorm(center[0], center[1]);
        ring.x = rx;
        ring.y = ry;
        ring.init = true;
      }
    };

    gl.useProgram(prog);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.clearColor(0, 0, 0, 0);

    const frame = (ms) => {
      raf = 0;
      if (!visible || document.hidden || lost || !count) return;

      const t = ms * 0.001;
      // Antigravity weighted follow: 0.02 lerp when hovered, 0.01 gentle drift when idle
      const [cx, cy] = toNorm(center[0], center[1]);
      const wx = cx + Math.sin(t * 0.25) * 0.14 * aspect + Math.cos(t * 0.11) * 0.06 * aspect;
      const wy = cy + Math.cos(t * 0.21) * 0.12 + Math.sin(t * 0.15) * 0.05;

      const tx = pointer.active ? pointer.x : wx;
      const ty = pointer.active ? pointer.y : wy;
      const k = pointer.active ? 0.02 : 0.01;
      ring.x += (tx - ring.x) * k;
      ring.y += (ty - ring.y) * k;

      // Wide sweeping Antigravity ring radius with smooth breathing cadence
      const radius = 0.62 + Math.sin(t) * 0.04 + Math.cos(t * 2.5) * 0.02;

      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      gl.enableVertexAttribArray(aHome);
      gl.vertexAttribPointer(aHome, 2, gl.FLOAT, false, 12, 0);
      gl.enableVertexAttribArray(aSeed);
      gl.vertexAttribPointer(aSeed, 1, gl.FLOAT, false, 12, 8);

      gl.uniform1f(uTime, t);
      gl.uniform1f(uDpr, dpr);
      gl.uniform1f(uAspect, aspect);
      gl.uniform2f(uRingPos, ring.x, ring.y);
      gl.uniform1f(uRingRadius, radius);

      gl.drawArrays(gl.POINTS, 0, count);

      if (!reduce) raf = requestAnimationFrame(frame);
    };

    const kick = () => {
      if (!raf && visible && !document.hidden && !lost) {
        raf = requestAnimationFrame(frame);
      }
    };

    const onMove = (e) => {
      const r = canvas.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const nx = (e.clientX - r.left) / r.width;
      const ny = (e.clientY - r.top) / r.height;
      const [px, py] = toNorm(nx, ny);
      pointer.x = px;
      pointer.y = py;
      pointer.active = true;
    };
    const onLeave = () => {
      pointer.active = false;
    };
    const onResize = () => {
      resize();
      kick();
    };
    const onVis = () => {
      if (!document.hidden) kick();
    };
    const onLost = (e) => {
      e.preventDefault();
      lost = true;
      if (raf) {
        cancelAnimationFrame(raf);
        raf = 0;
      }
    };

    const io = new IntersectionObserver(
      ([en]) => {
        visible = en.isIntersecting;
        if (visible) kick();
      },
      { rootMargin: '100px' }
    );

    resize();
    io.observe(canvas);
    kick();

    const leaveHost = fixed ? document.documentElement : host;
    window.addEventListener('resize', onResize);
    document.addEventListener('visibilitychange', onVis);
    host.addEventListener('pointermove', onMove, { passive: true });
    leaveHost.addEventListener('pointerleave', onLeave);
    canvas.addEventListener('webglcontextlost', onLost);

    return () => {
      if (raf) cancelAnimationFrame(raf);
      io.disconnect();
      window.removeEventListener('resize', onResize);
      document.removeEventListener('visibilitychange', onVis);
      host.removeEventListener('pointermove', onMove);
      leaveHost.removeEventListener('pointerleave', onLeave);
      canvas.removeEventListener('webglcontextlost', onLost);
      gl.deleteBuffer(vbo);
      gl.deleteProgram(prog);
      gl.deleteShader(vs);
      gl.deleteShader(fs);
    };
  }, [spacing, center[0], center[1], fixed]);

  return <canvas ref={ref} className={className} aria-hidden="true" />;
}
