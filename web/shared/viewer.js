// Isoworld WebGL 2 viewer, adapted from borodutch’s Vancouver viewer (MIT).
// The city publisher embeds this source after each publication’s tile and layer configuration.
const AVIF_PROBE = "data:image/avif;base64,AAAAIGZ0eXBhdmlmAAAAAGF2aWZtaWYxbWlhZk1BMUIAAADrbWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAcGljdAAAAAAAAAAAAAAAAAAAAAAOcGl0bQAAAAAAAQAAAB5pbG9jAAAAAEQAAAEAAQAAAAEAAAETAAAAIQAAAChpaW5mAAAAAAABAAAAGmluZmUCAAAAAAEAAGF2MDFDb2xvcgAAAABqaXBycAAAAEtpcGNvAAAAFGlzcGUAAAAAAAAAAQAAAAEAAAAQcGl4aQAAAAADCAgIAAAADGF2MUOBAAwAAAAAE2NvbHJuY2x4AAEADQAGgAAAABdpcG1hAAAAAAAAAAEAAQQBAoMEAAAAKW1kYXQSAAoIGAAGiAhoNCAyExlHh4Yhh5555oAAAJBAyRxhQr4=";
const $ = id => document.getElementById(id);
const params = new URLSearchParams(location.search);
const phone = matchMedia("(max-width: 600px)").matches;
// A contributor pyramid stores full-size WebP squares at every level, including padded edge tiles.
const TILE = cityTiles?.tile ?? 512;
const available = cityTiles?.have.map(level => new Set(level));

const canvas = $("map"), over = $("over"), octx = over.getContext("2d");
const gl = canvas.getContext("webgl2", { alpha: false, antialias: false, stencil: true });   // stencil: car masks (perf-energy glcars v1)
if (!gl) { location.replace("classic.html" + location.search + location.hash); throw new Error("WebGL 2 is not available"); }
// The colour shown where nothing is drawn yet: the base map's dark tone, or inside the drawing (a phone's start view)
// the drawing's mean colour. Painted at once, so the page never opens on a black canvas.
const BG_BASEMAP = [0x0e, 0x16, 0x20], BG_DRAWING = [0x51, 0x61, 0x56];
const background = rgb => gl.clearColor(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, 1);
background(phone && !location.hash ? BG_DRAWING : BG_BASEMAP); gl.clear(gl.COLOR_BUFFER_BIT);

const forced = params.get("tiles");   // ?tiles=webp for testing
const decodes = uri => fetch(uri).then(r => r.blob()).then(createImageBitmap).then(b => (b.close(), true), () => false);
const format = cityTiles ? "webp" : ["avif", "webp"].includes(forced) ? forced : (await decodes(AVIF_PROBE)) ? "avif" : "webp";
document.documentElement.dataset.tiles = format;

// The build injects a source-folder -> immutable pack-folder map; site/ itself uses files.
const packFolders = JSON.parse(document.getElementById("tile-packs")?.textContent || "{}");
const formatPolicy = JSON.parse(document.getElementById("tile-formats")?.textContent || "{}");
const visibleFrames = FRAMES.filter(F => frameAvailable(formatPolicy, F.prefix, F.version, format));
if (!cityTiles) showUnavailableFrames(FRAMES.filter(F => !visibleFrames.includes(F)).map(F => F.name));
for (const [prefix, version] of cityTiles ? [] : [["tiles", TILES_VERSION], ["basemap", BASEMAP.version]]) {
  if (!frameAvailable(formatPolicy, prefix, version, format)) {
    showUnavailableFrames([prefix], true);
    throw new Error("Please update your browser: the base map needs AVIF support.");
  }
}
// Pack indexes (together ~0.5 MB) load per image: the base map's and the drawing's at once (the only ones the
// build preloads), another image's when it comes into view, and the rest once the first view is in. Each image is
// drawn as soon as its own index is in. A failed index hides that image only; the base map's or the drawing's
// shows the load error.
const packEntries = Object.entries(packFolders).filter(([source]) => source.includes(`-${format}-`) || !forced && source.includes("-webp-"));
const packBases = new Map(packEntries), packLoads = new Map();
const BASE_PX = 256;   // an image's permanent base: its finest level that fits one tile this size
function loadIndex(P) {
  if (!packLoads.has(P.url) && packBases.has(P.url)) {
    const p = loadPack(packBases.get(P.url)).then(pk => { P.pk = pk; P.ready = true; render(); return pk; },
      e => { P.failed = true; console.warn(e); throw e; });
    p.catch(() => {}); packLoads.set(P.url, p);
  }
  return packLoads.get(P.url);
}
function pyramid(url, w, h, x0, y0, k, smooth, extra) {
  const maxL = Math.ceil(Math.log2(Math.max(w, h)));
  return { url, w, h, x0, y0, k, smooth, pk: undefined, ready: !packBases.has(url), maxL, ...extra,
    baseL: Math.max(0, maxL - Math.max(0, Math.ceil(Math.log2(Math.max(w, h) / BASE_PX)))) };
}
const basemap = pyramid(`basemap-${format}-${BASEMAP.version}/`, BASEMAP.width, BASEMAP.height, BASEMAP.x0, BASEMAP.y0, BASEMAP.k, true);
const drawing = pyramid(cityTiles ? cityTiles.tiles + "/" : `tiles-${format}-${TILES_VERSION}/`, W, H, 0, 0, 1, false);
if (cityTiles) {
  drawing.baseL = drawing.maxL - cityTiles.levels + 1;
  drawing.padded = true;
  drawing.alphaFrame = true;
}
const alphaFrames = new Set(JSON.parse($("tile-alpha")?.textContent || "[]"));
const alphaFormat = F => !forced && alphaFrames.has(F.prefix + "-" + F.version) && packFolders[`${F.prefix}-webp-${F.version}/`] ? "webp" : format;
const frames = visibleFrames.map(F => pyramid(`${F.prefix}-${alphaFormat(F)}-${F.version}/`, F.width, F.height, F.x0, F.y0, 1, false, { layer: F.layer, alphaFrame: alphaFrames.has(F.prefix + "-" + F.version), fmt: alphaFormat(F) }));
const pyramids = [basemap, drawing, ...frames];
for (const P of [basemap, drawing]) loadIndex(P)?.catch(showMapLoadError);
const indexing = () => pyramids.some(P => packLoads.has(P.url) && !P.ready && !P.failed);
// The other indexes, once the first view is in; then only this application's tile caches are managed: those of
// folders this page no longer names are deleted (as tilepack.js loadPacks does).
function loadAllIndexes() {
  const all = Promise.all(pyramids.map(P => loadIndex(P)).filter(Boolean));
  if (packEntries.length && typeof caches !== "undefined") all.then(pks => {
    const bases = new Set(Object.values(packFolders).map(b => new URL(b, location.href).href));
    const root = new URL("../", pks[0].base).href;
    return caches.keys().then(names => Promise.all(names.filter(n => n.startsWith(`iso-tiles ${root}`) && !bases.has(n.slice(10))).map(n => caches.delete(n))));
  }).catch(() => {});
}
const world = { x0: BASEMAP.x0, y0: BASEMAP.y0, x1: BASEMAP.x0 + BASEMAP.width * BASEMAP.k, y1: BASEMAP.y0 + BASEMAP.height * BASEMAP.k };

// ---------------------------------------------------------------- GL: one textured quad program
const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
let uR, uU, uA;
function setupGL() {   // again after a lost context is restored
const prog = gl.createProgram();
gl.attachShader(prog, sh(gl.VERTEX_SHADER, `#version 300 es
uniform vec4 r; uniform vec4 u; in vec2 p; out vec2 uv;
void main() { uv = p * u.xy + u.zw; gl_Position = vec4(mix(r.xy, r.zw, p), 0, 1); }`));
gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, `#version 300 es
precision mediump float; uniform sampler2D t; uniform float a; in vec2 uv; out vec4 o;
void main() { o = texture(t, uv) * a; }`));
gl.bindAttribLocation(prog, 0, "p"); gl.linkProgram(prog); gl.useProgram(prog);
gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
uR = gl.getUniformLocation(prog, "r"); uU = gl.getUniformLocation(prog, "u"); uA = gl.getUniformLocation(prog, "a");
// the cars layer has soft edges and fades in: upload premultiplied, blend premultiplied
gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
}
setupGL();
function texture(img, smooth, t = gl.createTexture()) {
  gl.bindTexture(gl.TEXTURE_2D, t);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
  // the drawing is pixel art: no smoothing when magnified; the basemap's 4 m pixels are smoothed
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, smooth ? gl.LINEAR : gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  return t;
}
// perf-energy patch v1: the map (every image's tiles) is drawn into a screen-sized texture only when it changes (the view
// moved, a tile came in or is fading, an index loaded: render()). A frame that only moves cars or aircraft
// (renderOverlay()) copies that texture to the screen and draws them over it; idle traffic redrew every tile 30 times a second.
let mapFbo = null, mapTex = null, mapW = 0, mapH = 0, mapDirty = true, mapKey = "";
function mapTarget() {   // binds the map's framebuffer; true when it was (re)made and must be drawn
  if (!mapTex || mapW !== canvas.width || mapH !== canvas.height) {
    mapTex ??= gl.createTexture(); mapFbo ??= gl.createFramebuffer();
    gl.bindTexture(gl.TEXTURE_2D, mapTex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, canvas.width, canvas.height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    for (const [k, val] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, val);
    gl.bindFramebuffer(gl.FRAMEBUFFER, mapFbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, mapTex, 0);
    mapW = canvas.width; mapH = canvas.height;
    return true;
  }
  gl.bindFramebuffer(gl.FRAMEBUFFER, mapFbo);
  return false;
}

// perf-energy glcars v1: cars drawn here from the worker's instance list (traffic.js drawGL): one instanced draw per level
// (ground, bridges) right after the map, in the current view, from a sprite atlas texture that changes only when sprites
// are added. Occlusion masks (alpha 0 or 255) are uploaded once per mask tile and drawn into the stencil (bit 1 ground,
// bit 2 bridges); a level's cars draw where its bit is 0, which is where destination-out with smoothing off kept them.
// Zoomed in (device px per drawing px > 1) sprites are 1 texel per drawing px, snapped to whole drawing px, sampled
// NEAREST: the pixel look of the old upscaled bitmap. ?glcars=0: the old full-screen bitmap path.
const GLC = { prog: null, mprog: null, vao: null, mvao: null, buf: null, atlas: null, aw: 0, ah: 0, masks: new Map(), epoch: 0,
  uploaded: null, u: {}, stats: { frames: 0, bytes: 0, bitmaps: 0, missing: 0 } };
function glcSetup() {   // again after a lost context is restored (lazily, on the next car frame)
  const mk = (vs, fs, attrs) => { const p = gl.createProgram(); gl.attachShader(p, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs));
    attrs.forEach((a, i) => gl.bindAttribLocation(p, i, a)); gl.linkProgram(p); return p; };
  GLC.prog = mk(`#version 300 es
uniform vec4 V; uniform vec2 A; uniform float q, px;
in vec2 p; in vec2 d; in vec4 r; in float al; out vec2 uv; out float a;
void main() { vec2 o = px > 0.5 ? floor(d + 0.5) : d; vec2 xy = o + p * r.zw / q;
  gl_Position = vec4((xy - V.xy) * V.zw, 0, 1); uv = (r.xy + p * r.zw) * A; a = al; }`, `#version 300 es
precision highp float; uniform sampler2D t; in vec2 uv; in float a; out vec4 o;
void main() { o = texture(t, uv) * a; }`, ["p", "d", "r", "al"]);
  GLC.mprog = mk(`#version 300 es
uniform vec4 V; uniform vec4 R; in vec2 p; out vec2 uv;
void main() { uv = p; gl_Position = vec4((R.xy + p * R.zw - V.xy) * V.zw, 0, 1); }`, `#version 300 es
precision highp float; uniform sampler2D t; in vec2 uv; out vec4 o;
void main() { if (texture(t, uv).a < 0.5) discard; o = vec4(0); }`, ["p"]);
  for (const [k, p, names] of [["c", GLC.prog, ["V", "A", "q", "px", "t"]], ["m", GLC.mprog, ["V", "R", "t"]]]) for (const nm of names) GLC.u[k + nm] = gl.getUniformLocation(p, nm);
  const qb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, qb);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
  GLC.mvao = gl.createVertexArray(); gl.bindVertexArray(GLC.mvao);
  gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  GLC.vao = gl.createVertexArray(); gl.bindVertexArray(GLC.vao);
  gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  GLC.buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, GLC.buf);
  for (let i = 1; i <= 3; i++) { gl.enableVertexAttribArray(i); gl.vertexAttribDivisor(i, 1); }
  gl.bindVertexArray(null);
  GLC.atlas = null; GLC.masks.clear(); GLC.uploaded = null;
}
// a car frame's atlas rectangle and new masks (uploaded once); its frees after it is in place
function glcIngest(f) {
  if (gl.isContextLost()) { f.atlas?.close(); for (const [, b] of f.masks) b.close(); return; }
  if (!GLC.prog) glcSetup();
  if (f.atlas) {
    if (!GLC.atlas || GLC.aw !== f.A[0] || GLC.ah !== f.A[1]) {
      if (GLC.atlas) gl.deleteTexture(GLC.atlas);
      GLC.atlas = gl.createTexture(); [GLC.aw, GLC.ah] = f.A;
      gl.bindTexture(gl.TEXTURE_2D, GLC.atlas); gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA8, GLC.aw, GLC.ah);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    }
    gl.bindTexture(gl.TEXTURE_2D, GLC.atlas);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, f.ax, f.ay, gl.RGBA, gl.UNSIGNED_BYTE, f.atlas);   // premultiplied, as the old bitmap
    gltAtlasChanged(f.ax, f.ay, f.atlas.width, f.atlas.height);   // perf-energy gltilt v1
    f.atlas.close(); GLC.stats.bitmaps++;
  }
  for (const [id, b] of f.masks) {
    const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.ALPHA, gl.ALPHA, gl.UNSIGNED_BYTE, b);   // only alpha is read
    for (const [k, val] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, val);
    GLC.masks.set(id, t); b.close(); GLC.stats.bitmaps++;
  }
}
function glcFree(ids) {
  for (const id of ids || []) { const t = GLC.masks.get(id); if (t) { if (!gl.isContextLost()) gl.deleteTexture(t); GLC.masks.delete(id); } }
}
// the cars of car frame c, in the current view, over what is in the default framebuffer
function glcDraw(c, nomask = false, tilt = false) {
  const f = c.gl;
  if (!GLC.prog || !GLC.atlas) return;
  const tl = tilt && gltCarsPrep(f);   // perf-energy gltilt v1
  const prev = gl.getParameter(gl.CURRENT_PROGRAM), U = GLC.u;
  const Vx = v.cx - f.ox, Vy = v.cy - f.oy, sx = 2 * v.s / cw, sy = -2 * v.s / ch;
  const mk = f.mk, nm = nomask ? 0 : mk.length / 4;
  if (nm && !tl) {   // masks into the stencil (with the blur: into gltCarsDraw's occlusion texture)
    gl.enable(gl.STENCIL_TEST); gl.stencilMask(3); gl.clearStencil(0); gl.clear(gl.STENCIL_BUFFER_BIT);
    gl.colorMask(false, false, false, false); gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
    gl.useProgram(GLC.mprog); gl.bindVertexArray(GLC.mvao); gl.uniform4f(U.mV, Vx, Vy, sx, sy); gl.uniform1i(U.mt, 0);
    for (let k = 0; k < nm; k++) {
      const t = GLC.masks.get(mk[4 * k]); if (!t) { GLC.stats.missing++; continue; }
      const bit = mk[4 * k + 3] ? 2 : 1;
      gl.stencilFunc(gl.ALWAYS, bit, bit); gl.stencilMask(bit);
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.uniform4f(U.mR, mk[4 * k + 1] * f.T - f.ox, mk[4 * k + 2] * f.T - f.oy, f.T, f.T);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    gl.colorMask(true, true, true, true); gl.stencilMask(0);
  }
  GLC.stats.maskTex = GLC.masks.size; GLC.stats.lastMasks = nm;
  const pix = v.s * dpr > 1 && f.rq === 1;
  if (tl) gltCarsDraw(f, nm, pix, Vx, Vy, sx, sy);
  else {
  gl.useProgram(GLC.prog); gl.bindVertexArray(GLC.vao); gl.bindBuffer(gl.ARRAY_BUFFER, GLC.buf);
  if (GLC.uploaded !== f.inst) { gl.bufferData(gl.ARRAY_BUFFER, new Uint8Array(f.inst), gl.DYNAMIC_DRAW); GLC.uploaded = f.inst; }
  gl.bindTexture(gl.TEXTURE_2D, GLC.atlas);
  const filt = pix ? gl.NEAREST : gl.LINEAR;
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filt); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filt);
  gl.uniform4f(U.cV, Vx, Vy, sx, sy); gl.uniform2f(U.cA, 1 / GLC.aw, 1 / GLC.ah); gl.uniform1f(U.cq, f.rq); gl.uniform1f(U.cpx, pix ? 1 : 0); gl.uniform1i(U.ct, 0);
  gl.enable(gl.BLEND);
  for (let lv = 0; lv < 2; lv++) {
    const count = lv ? f.n1 : f.n0, off = (lv ? f.n0 : 0) * 20;
    if (!count) continue;
    if (nm) gl.stencilFunc(gl.EQUAL, 0, lv ? 2 : 1);
    gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 20, off);
    gl.vertexAttribPointer(2, 4, gl.UNSIGNED_SHORT, false, 20, off + 8);
    gl.vertexAttribPointer(3, 1, gl.UNSIGNED_SHORT, true, 20, off + 16);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, count);
  }
  }
  gl.disable(gl.BLEND);
  if (nm) { gl.disable(gl.STENCIL_TEST); gl.stencilMask(0xff); }
  gl.bindVertexArray(null); gl.useProgram(prev);
}

// perf-energy gltilt v1: the miniature (tilt-shift) blur in WebGL. The CSS layers (#tilt i: two backdrop blurs under elliptical
// masks) were recomputed by the browser on every frame, 30-60 times a second with cars. Here the same two blurs are made
// from the map texture only when it changes, and kept: B1 = mix(map, blur1(map), mask1) (full resolution), B2 = blur2(B1)
// (half resolution), as the two stacked layers did; a frame is one blit, mix(B1, B2, mask2). Cars near the edges are drawn
// from blurred copies of their sprites (made once per zoom), aircraft through their own layer. Pins and labels stay sharp.
const GLT = { cx: 2, ok: false, fallback: false, on: false, p: null, t: null, S: null, smp: null, dirty: true,
  r: [1.815, 4.84], m: [0.42, 0.76, 0.65, 1.05], E: [0.72, 0.58], key: "", k1: null, k2a: null, k2b: null,
  slots: new Map(), sh: [0, 0, 0], skey: "", sd: new Uint16Array(4096), planesDrew: false,
  valid: false, vk: "", tb: 0, fb: -1, more: false, ema: 0, tm: 0,   // v1.1: kept blurs usable, their view, made at (time, frame), frames after, timer
  stats: { deferred: 0, staleBlits: 0, ema: 0, blits: 0, mapBlurs: 0, passes: 0, slotsMade: 0, slotTexels: 0, slotStale: 0, slotKeys: 0, slotPasses: 0, slotResets: 0, slotsFull: 0, planeBlurs: 0, carDraws: 0, slotCars: 0 } };
window.__tilt = GLT.stats;
if (params.has("gltdbg")) window.__GLT = GLT;   // check scripts only (tools/gltilt_check.mjs)
const SLW = 2048, SLH = 2048;   // the blurred-sprite slots
function gltRead() {   // the CSS layers' radii and stops (the phone media query changes the radii)
  const [a, b] = $("tilt").children, n = (el, k, d) => { const x = parseFloat(getComputedStyle(el).getPropertyValue(k)); return x > 0 ? x : d; };
  GLT.r = [n(a, "--b", 1.815), n(b, "--b", 4.84)];
  GLT.m = [n(a, "--m0", 42) / 100, n(a, "--m1", 76) / 100, n(b, "--m0", 65) / 100, n(b, "--m1", 105) / 100];
}
function gltFallback() {   // a car frame drawn in 2D: the CSS layers again (they blur whatever is under them)
  if (GLT.fallback) return;
  GLT.fallback = true; $("tilt").classList.remove("gl"); gltFree(); renderOverlay();
}
// a Gaussian (sigma in texels of the sampled texture) as a centre tap and pairs of taps merged into linear fetches
function gltTaps(sig) {
  const R = Math.max(1, Math.ceil(3 * sig)), g = i => Math.exp(-i * i / (2 * sig * sig)), w = [g(0)], o = [0];
  for (let i = 1; i <= R && w.length < 32; i += 2) { const a = g(i), b = i + 1 <= R ? g(i + 1) : 0; w.push(a + b); o.push((i * a + (i + 1) * b) / (a + b)); }
  const s = w.reduce((x, y, i) => x + (i ? 2 : 1) * y, 0);
  return { w: new Float32Array(w.map(x => x / s)), o: new Float32Array(o), n: w.length };
}
function gltProg(vs, fs, attrs, names) {
  const p = gl.createProgram();
  gl.attachShader(p, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs));
  attrs.forEach((a, i) => gl.bindAttribLocation(p, i, a)); gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error("tilt shader: " + gl.getProgramInfoLog(p));
  const u = {}; for (const nm of names) u[nm] = gl.getUniformLocation(p, nm);
  return { p, u };
}
const GLT_MASK = `float mask(vec2 m) { vec2 q = (gl_FragCoord.xy / R - .5) / E; return clamp((length(q) - m.x) / (m.y - m.x), 0., 1.); }`;
function gltSetup() {   // programs and vertex arrays (again after a lost context is restored)
  const FS = `#version 300 es
in vec2 p; out vec2 uv; void main() { uv = p; gl_Position = vec4(p * 2. - 1., 0, 1); }`;
  GLT.p = {
    // one direction of a Gaussian; mx 1: mixed with the unblurred b by mask1 (the first CSS layer)
    blur: gltProg(FS, `#version 300 es
precision highp float; uniform sampler2D t, b; uniform vec2 d, R, E, M; uniform float w[32], o[32]; uniform int n, mx;
in vec2 uv; out vec4 c; ${GLT_MASK}
void main() { vec4 s = texture(t, uv) * w[0];
  for (int i = 1; i < 32; i++) { if (i >= n) break; s += (texture(t, uv + d * o[i]) + texture(t, uv - d * o[i])) * w[i]; }
  c = mx == 1 ? mix(texture(b, uv), s, mask(M)) : s; }`, ["p"], ["t", "b", "d", "R", "E", "M", "w", "o", "n", "mx"]),
    // the blit: B1 and B2 (half resolution, linear) mixed by mask2 (the second CSS layer); st 1 (kept blurs older than
    // the map, v1.1): the sharp part from the map m itself, mixed with B1 by mask1, so the middle is current and seamless
    comp: gltProg(FS, `#version 300 es
precision highp float; uniform sampler2D t, b, m; uniform vec2 R, E, M, M1; uniform int st; in vec2 uv; out vec4 c; ${GLT_MASK}
void main() { if (st == 1) { c = mix(mix(texture(m, uv), texture(t, uv), mask(M1)), texture(b, uv), mask(M)); return; }
  c = mix(texture(t, uv), texture(b, uv), mask(M)); }`, ["p"], ["t", "b", "m", "R", "E", "M", "M1", "st"]),
    // a sprite's blurred copy, one direction: box-integrated Gaussian of its texels (texelFetch); kd = slot texels per sprite texel
    gen: gltProg(`#version 300 es
uniform vec2 T; in vec2 p; in vec4 dst; in vec4 src; in vec2 par; flat out vec4 dr; flat out vec4 sr; flat out vec2 pr;
void main() { dr = dst; sr = src; pr = par; gl_Position = vec4((dst.xy + p * dst.zw) / T * 2. - 1., 0, 1); }`, `#version 300 es
precision highp float; precision highp int; uniform highp sampler2D t; uniform int ps; uniform float kd;
flat in vec4 dr; flat in vec4 sr; flat in vec2 pr; out vec4 c;
float Phi(float x) { float z = abs(x) * .70710678, k = 1. / (1. + .3275911 * z);
  float y = 1. - (((((1.061405429 * k - 1.453152027) * k) + 1.421413741) * k - .284496736) * k + .254829592) * k * exp(-z * z);
  return .5 + .5 * sign(x) * y; }
void main() { vec2 q = gl_FragCoord.xy - dr.xy; float M = pr.x, g = pr.y; vec4 s = vec4(0);
  float X = (ps == 0 ? q.x : q.y) - M; int L = int(ps == 0 ? sr.z : sr.w);
  int i0 = max(0, int(floor((X - 4. * g) / kd))), i1 = min(L - 1, int(floor((X + 4. * g) / kd)));
  for (int i = i0; i <= i1; i++) {
    float wt = Phi((X - float(i) * kd) / g) - Phi((X - float(i + 1) * kd) / g);
    s += wt * (ps == 0 ? texelFetch(t, ivec2(int(sr.x) + i, int(sr.y) + int(q.y)), 0) : texelFetch(t, ivec2(int(gl_FragCoord.x), int(dr.y) + i), 0)); }
  c = s; }`, ["p", "dst", "src", "par"], ["T", "t", "ps", "kd"]),
    // cars (glcDraw's program plus the blur): quads grown by the blur margin when the car has slots. Occlusion: the
    // level's masks in a screen texture (O, drawn as glcDraw draws them into the stencil): the sharp part is hidden per
    // pixel as by the stencil; the blurred parts are scaled by the car's visible share (alpha-weighted, 6 x 6 points),
    // so a hidden car leaves no halo and a half-hidden one a soft one, as when the CSS layers blurred the masked cars.
    // The map under the car (mb, same points, weighted by alpha x visible) is taken out of the blurred map where the
    // blurred car covers it: the CSS layers blurred the map with the car on it, not the road beneath (clamped at 0)
    car: gltProg(`#version 300 es
uniform vec4 V; uniform vec2 A, R; uniform float q, px, e, uo; uniform int lvl; uniform sampler2D t, O, Mp;
in vec2 p; in vec2 d; in vec4 r; in float al; in vec4 s1; in vec4 s2;
out vec2 st; out float a; flat out vec4 rr; flat out vec4 g1; flat out vec4 g2; flat out float fv; flat out vec3 mb;
void main() { vec2 o = px > 0.5 ? floor(d + 0.5) : d; float m = s1.x < 65535. ? e : 0.;
  vec2 s = -m + p * (r.zw + 2. * m); gl_Position = vec4((o + s / q - V.xy) * V.zw, 0, 1);
  st = s; a = al; rr = r; g1 = s1; g2 = s2; fv = 1.; mb = vec3(0);
  if (m > 0.) { float sa = 0., sv = 0.; vec3 sm = vec3(0); ivec2 hi = ivec2(R) - 1;
    for (int j = 0; j < 6; j++) for (int i = 0; i < 6; i++) { vec2 f = (vec2(i, j) + .5) / 6.;
      float w = textureLod(t, (r.xy + f * r.zw) * A, 0.).a;
      ivec2 c = clamp(ivec2(((o + f * r.zw / q - V.xy) * V.zw * .5 + .5) * R), ivec2(0), hi);
      float wv = w * (uo > .5 ? 1. - texelFetch(O, c, 0)[lvl] : 1.);
      sa += w; sv += wv; sm += wv * texelFetch(Mp, c, 0).rgb; }
    ivec2 c0 = clamp(ivec2(((o + .5 * r.zw / q - V.xy) * V.zw * .5 + .5) * R), ivec2(0), hi);
    fv = sa > 0. ? sv / sa : (uo > .5 ? 1. - texelFetch(O, c0, 0)[lvl] : 1.);
    mb = sv > 0. ? sm / sv : texelFetch(Mp, c0, 0).rgb; } }`, `#version 300 es
precision highp float; precision highp int; uniform sampler2D t, b, O, B1, HB; uniform vec2 A, S, R, E; uniform vec4 Mk; uniform float kd, M1, M2, uo, cx; uniform int lvl;
in vec2 st; in float a; flat in vec4 rr; flat in vec4 g1; flat in vec4 g2; flat in float fv; flat in vec3 mb; out vec4 o; ${GLT_MASK}
vec4 slot(vec4 g, float M) { vec2 c = g.xy + M + st * kd;
  if (any(lessThan(c, g.xy)) || any(greaterThan(c, g.xy + g.zw))) return vec4(0);
  return texture(b, clamp(c, g.xy + .5, g.xy + g.zw - .5) * S); }
void main() { vec4 c = all(greaterThanEqual(st, vec2(0))) && all(lessThanEqual(st, rr.zw)) ? texture(t, (rr.xy + st) * A) : vec4(0);
  if (uo > .5) c *= 1. - texelFetch(O, ivec2(gl_FragCoord.xy), 0)[lvl];
  if (g1.x < 65535.) { float m1 = mask(Mk.xy), m2 = mask(Mk.zw);
    vec4 q1 = slot(g1, M1), q2 = slot(g2, M2), bl = fv * (m1 * (1. - m2) * q1 + m2 * q2);
    vec2 u = gl_FragCoord.xy / R; vec3 dm = mix(texture(B1, u), texture(HB, u), m2).rgb;   // the blurred map here (the blit)
    float k = cx < .5 ? 0. : cx < 1.5 ? bl.a : fv * (m1 * (1. - m2) * q1.a * (1. - q1.a) + m2 * q2.a * (1. - q2.a));
    c = (1. - m1) * (1. - m2) * c + bl; c.rgb = max(c.rgb + k * (dm - mb), 0.); }
  o = c * a; }`, ["p", "d", "r", "al", "s1", "s2"], ["V", "q", "px", "e", "t", "b", "O", "Mp", "B1", "HB", "A", "S", "R", "E", "Mk", "kd", "M1", "M2", "uo", "cx", "lvl"]),
    // occlusion masks into O (channel per level, chosen by colorMask), where glcDraw's mask program writes the stencil
    occ: gltProg(`#version 300 es
uniform vec4 V; uniform vec4 Q; in vec2 p; out vec2 uv;
void main() { uv = p; gl_Position = vec4((Q.xy + p * Q.zw - V.xy) * V.zw, 0, 1); }`, `#version 300 es
precision highp float; uniform sampler2D t; in vec2 uv; out vec4 o;
void main() { if (texture(t, uv).a < 0.5) discard; o = vec4(1); }`, ["p"], ["V", "Q", "t"]),
  };
  const qb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, qb);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
  const vao = n => { const a = gl.createVertexArray(); gl.bindVertexArray(a); gl.bindBuffer(gl.ARRAY_BUFFER, qb);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    for (let i = 1; i < n; i++) { gl.enableVertexAttribArray(i); gl.vertexAttribDivisor(i, 1); } return a; };
  GLT.qvao = vao(1); GLT.gvao = vao(4); GLT.cvao = vao(6); gl.bindVertexArray(null);
  GLT.gbuf = gl.createBuffer(); GLT.sbuf = gl.createBuffer();
  GLT.smp = gl.createSampler();   // the screen's edges mirrored, as Chrome's backdrop-filter does (measured: 0.5 vs 3/255 in the outer rows)
  for (const [k, val] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.MIRRORED_REPEAT], [gl.TEXTURE_WRAP_T, gl.MIRRORED_REPEAT]]) gl.samplerParameteri(GLT.smp, k, val);
}
function gltTex(w, h, depth, fmt = gl.RGBA8) {   // a target with its framebuffer (and a depth-stencil buffer for the aircraft)
  const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t); gl.texStorage2D(gl.TEXTURE_2D, 1, fmt, w, h);
  for (const [k, val] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, val);
  const fb = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
  let rb = null;
  if (depth) { rb = gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER, rb); gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH24_STENCIL8, w, h);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_STENCIL_ATTACHMENT, gl.RENDERBUFFER, rb); }
  return { t, fb, rb, w, h };
}
const gltDel = o => { if (!o || gl.isContextLost()) return; gl.deleteTexture(o.t); gl.deleteFramebuffer(o.fb); if (o.rb) gl.deleteRenderbuffer(o.rb); };
function gltFree() {   // the blur off: its textures go (programs stay)
  if (GLT.t) for (const k in GLT.t) gltDel(GLT.t[k]);
  if (GLT.S) { gltDel(GLT.S.slot); gltDel(GLT.S.tmp); }
  GLT.t = GLT.S = null; GLT.slots.clear(); GLT.sh = [0, 0, 0]; GLT.skey = ""; GLT.dirty = true; GLT.planesDrew = false; GLT.valid = false;
}
function gltTargets() {   // screen-sized targets; (re)made when the canvas size or the radii change
  const W = canvas.width, H = canvas.height, w2 = Math.max(1, Math.ceil(W / 2)), h2 = Math.max(1, Math.ceil(H / 2));
  if (!GLT.t || GLT.t.A.w !== W || GLT.t.A.h !== H) {
    if (GLT.t) for (const k in GLT.t) gltDel(GLT.t[k]);
    GLT.t = { A: gltTex(W, H), B1: gltTex(W, H), hA: gltTex(w2, h2), hB: gltTex(w2, h2) };
    GLT.planesDrew = false; GLT.dirty = true; GLT.valid = false;
  }
  const key = `${GLT.r},${dpr}`;
  if (key !== GLT.key) {   // sigma = CSS radius in canvas px; blur2 runs at half resolution (less the spread of the halving)
    GLT.key = key; GLT.dirty = true; GLT.valid = false;
    const s2 = Math.sqrt(Math.max(0.25, (GLT.r[1] * dpr) ** 2 - 0.8));
    GLT.k1 = gltTaps(GLT.r[0] * dpr); GLT.k2a = gltTaps(s2); GLT.k2b = gltTaps(s2 / 2);
  }
}
// B1 = mix(src, blur1(src), mask1); B2 = blur2(B1), half resolution: four passes
function gltChain(src, B1, B2) {
  const T = GLT.t, P = GLT.p.blur, U = P.u;
  gl.useProgram(P.p); gl.bindVertexArray(GLT.qvao); gl.disable(gl.BLEND);
  gl.bindSampler(0, GLT.smp); gl.bindSampler(1, GLT.smp);
  gl.uniform1i(U.t, 0); gl.uniform1i(U.b, 1); gl.uniform2f(U.E, GLT.E[0], GLT.E[1]); gl.uniform2f(U.M, GLT.m[0], GLT.m[1]);
  const pass = (dst, s, b, dx, dy, k, mx) => {
    gl.bindFramebuffer(gl.FRAMEBUFFER, dst.fb); gl.viewport(0, 0, dst.w, dst.h);
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, b);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, s);
    gl.uniform2f(U.d, dx, dy); gl.uniform2f(U.R, dst.w, dst.h); gl.uniform1fv(U.w, k.w); gl.uniform1fv(U.o, k.o); gl.uniform1i(U.n, k.n); gl.uniform1i(U.mx, mx);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4); GLT.stats.passes++;
  };
  pass(T.A, src, null, 1 / T.A.w, 0, GLT.k1, 0);
  pass(B1, T.A.t, src, 0, 1 / T.A.h, GLT.k1, 1);
  pass(T.hA, B1.t, null, 1 / T.A.w, 0, GLT.k2a, 0);   // full-resolution taps, written at half resolution
  pass(B2, T.hA.t, null, 0, 1 / T.hA.h, GLT.k2b, 0);
  gltReset();
}
function gltReset() {   // leave the state as the viewer expects it
  gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, null); gl.activeTexture(gl.TEXTURE0);
  gl.bindSampler(0, null); gl.bindSampler(1, null); gl.bindVertexArray(null);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, canvas.width, canvas.height);
}
function gltComposite(B1, B2, cur = null) {   // over what is bound: B1 and B2 mixed by mask2 (cur: the current map, v1.1)
  const P = GLT.p.comp, U = P.u;
  gl.useProgram(P.p); gl.bindVertexArray(GLT.qvao);
  gl.bindSampler(0, GLT.smp); gl.bindSampler(1, GLT.smp);
  if (cur) { gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, cur); gl.bindSampler(2, GLT.smp); }
  gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, B2.t); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, B1.t);
  gl.uniform1i(U.t, 0); gl.uniform1i(U.b, 1); gl.uniform1i(U.m, 2); gl.uniform1i(U.st, cur ? 1 : 0); gl.uniform2f(U.M1, GLT.m[0], GLT.m[1]);
  gl.uniform2f(U.R, canvas.width, canvas.height); gl.uniform2f(U.E, GLT.E[0], GLT.E[1]); gl.uniform2f(U.M, GLT.m[2], GLT.m[3]);
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  if (cur) { gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, null); gl.bindSampler(2, null); gl.activeTexture(gl.TEXTURE0); }
  gltReset();
}
// the frame's map to the screen; false when the blur is not drawn here (off, or the CSS layers do it)
function gltBlit() {
  GLT.on = GLT.ok && !GLT.fallback && !$("tilt").hidden && !gl.isContextLost();
  if (!GLT.on) { if (GLT.t) gltFree(); return false; }
  const prev = gl.getParameter(gl.CURRENT_PROGRAM);
  try { if (!GLT.p) gltSetup(); }
  catch (e) { console.warn(e); gl.useProgram(prev); gltFallback(); return false; }
  gltTargets();
  if (GLT.fb === frameNo - 1) {   // v1.1: the frame after a re-blur, back to back (uploads queued, a tile fading or the view animating): how long that frame took
    if (GLT.more) { const d = tnow - GLT.tb; GLT.ema = GLT.stats.ema = GLT.ema ? GLT.ema * 0.7 + d * 0.3 : d; }
    GLT.fb = -1;
  }
  let cur = null;
  if (GLT.dirty) {
    // v1.1: a slow GPU and the view still (tiles coming in, fading, prefetched): keep the blurs up to iv ms, and make
    // sure a frame comes after that to remake them (it finds the window over and re-blurs)
    const iv = Math.min(2500, Math.max(150, 5 * GLT.ema)), age = tnow - GLT.tb;   // a re-blur is at most ~1/6 of the GPU's time
    if (GLT.valid && GLT.ema > 25 && GLT.vk === mapKey && age < iv) {
      cur = mapTex; GLT.stats.deferred++;
      clearTimeout(GLT.tm); GLT.tm = setTimeout(renderOverlay, iv - age + 8);
    } else {
      const first = !GLT.valid;   // (the first one after setup or new targets is not timed: it may include compiling)
      gltChain(mapTex, GLT.t.B1, GLT.t.hB); GLT.dirty = false; GLT.stats.mapBlurs++;
      Object.assign(GLT, { valid: true, vk: mapKey, tb: tnow, fb: frameNo, more: !first && (uploads.length > 0 || fading || !!anim || !!fling) });
    }
  }   // GLT.dirty stays set until the re-blur
  gl.disable(gl.BLEND); gltComposite(GLT.t.B1, GLT.t.hB, cur); GLT.stats.blits++; if (cur) GLT.stats.staleBlits++;
  gl.useProgram(prev);
  return true;
}
function gltAlloc(w, h) {   // a shelf in the slot texture
  const s = GLT.sh;
  if (s[0] + w > SLW) { s[0] = 0; s[1] += s[2] + 1; s[2] = 0; }
  if (w > SLW || s[1] + h > SLH) return null;
  const at = [s[0], s[1]]; s[0] += w + 1; s[2] = Math.max(s[2], h); return at;
}
function gltAtlasChanged(x, y, w, h) {   // sprites drawn over: their blurred copies are stale
  for (const [k, e] of GLT.slots) { const r = e.r; if (r[0] < x + w && r[0] + r[2] > x && r[1] < y + h && r[1] + r[3] > y) { GLT.slots.delete(k); GLT.stats.slotStale++; } }
}
// before a car frame is drawn: blurred copies for the sprites of cars that reach past the sharp ellipse (made once per
// zoom), and each car's slots; false: draw them the plain way
function gltCarsPrep(f) {
  if (!GLT.on || !GLT.p || gl.isContextLost()) return false;
  const k = v.s * dpr / f.rq, D = GLT.r[0] * dpr / 1.5, kd = k / D;   // device px per sprite texel; per slot texel (blur1 = 1.5 slot texels)
  const s1 = 1.5, s2 = Math.hypot(GLT.r[0], GLT.r[1]) * dpr / D, M1 = Math.ceil(3 * s1), M2 = Math.ceil(3 * s2);
  const key = `${kd},${s2}`;
  if (key !== GLT.skey) { GLT.slots.clear(); GLT.sh = [0, 0, 0]; GLT.skey = key; GLT.stats.slotKeys++; }
  Object.assign(GLT, { kd, M1, M2, s1, s2 });
  const n = f.n0 + f.n1, F = new Float32Array(f.inst), U = new Uint16Array(f.inst);
  if (GLT.sd.length < n * 8) GLT.sd = new Uint16Array(n * 16);
  const sd = GLT.sd, em = M2 * D / (v.s * dpr) + 1, ex = GLT.E[0] * cw, ey = GLT.E[1] * ch, m0 = GLT.m[0];
  let gen = [], cars = 0;
  for (let tries = 0; tries < 2; tries++) {
    let full = false; gen = []; cars = 0;
    for (let i = 0; i < n; i++) {
      const x = U[i * 10 + 4], y = U[i * 10 + 5], w = U[i * 10 + 6], h = U[i * 10 + 7];
      sd[i * 8] = 65535;
      const X0 = (f.ox + F[i * 5] - em - v.cx) * v.s, Y0 = (f.oy + F[i * 5 + 1] - em - v.cy) * v.s;
      const X1 = X0 + (w / f.rq + 2 * em) * v.s, Y1 = Y0 + (h / f.rq + 2 * em) * v.s;
      if (Math.hypot(Math.max(-X0, X1) / ex, Math.max(-Y0, Y1) / ey) <= m0) continue;   // wholly sharp
      const sk = x + y * 4096 + (w + h * 4096) * 16777216;
      let e = GLT.slots.get(sk);
      if (!e) {
        const ws = Math.ceil(w * kd), hs = Math.ceil(h * kd), W1 = ws + 2 * M1, H1 = hs + 2 * M1, W2 = ws + 2 * M2, H2 = hs + 2 * M2;
        const at = full ? null : gltAlloc(W1 + 1 + W2, Math.max(H2, h));   // h: the first pass's rows
        if (!at) { full = true; continue; }
        e = { r: [x, y, w, h], a: [at[0], at[1], W1, H1], b: [at[0] + W1 + 1, at[1], W2, H2] };
        GLT.slots.set(sk, e); gen.push(e);
      }
      sd.set(e.a, i * 8); sd.set(e.b, i * 8 + 4); cars++;
    }
    if (!full) break;
    GLT.stats.slotsFull++;
    if (tries) break;   // still full with only this frame's sprites: the rest are drawn sharp
    GLT.slots.clear(); GLT.sh = [0, 0, 0]; GLT.stats.slotResets++;
  }
  GLT.stats.slotCars = cars;
  if (gen.length) {
    if (!GLT.S) GLT.S = { slot: gltTex(SLW, SLH), tmp: gltTex(SLW, SLH) };
    const A = new Float32Array(gen.length * 20), B = new Float32Array(gen.length * 20);
    gen.forEach((e, j) => {
      for (const [m, g, s, M] of [[0, e.a, s1, M1], [1, e.b, s2, M2]]) {
        const o = (2 * j + m) * 10;
        A.set([g[0], g[1], g[2], e.r[3], ...e.r, M, s], o);   // along x: the sprite's rows
        B.set([g[0], g[1], g[2], g[3], ...e.r, M, s], o);     // along y: the whole slot
      }
    });
    const prev = gl.getParameter(gl.CURRENT_PROGRAM), P = GLT.p.gen;
    gl.useProgram(P.p); gl.bindVertexArray(GLT.gvao); gl.disable(gl.BLEND); gl.bindBuffer(gl.ARRAY_BUFFER, GLT.gbuf);
    gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 40, 0); gl.vertexAttribPointer(2, 4, gl.FLOAT, false, 40, 16); gl.vertexAttribPointer(3, 2, gl.FLOAT, false, 40, 32);
    gl.uniform2f(P.u.T, SLW, SLH); gl.uniform1f(P.u.kd, kd); gl.uniform1i(P.u.t, 0); gl.viewport(0, 0, SLW, SLH);
    for (const [ps, data, src, dst] of [[0, A, GLC.atlas, GLT.S.tmp], [1, B, GLT.S.tmp.t, GLT.S.slot]]) {
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STREAM_DRAW);
      gl.bindFramebuffer(gl.FRAMEBUFFER, dst.fb); gl.bindTexture(gl.TEXTURE_2D, src); gl.uniform1i(P.u.ps, ps);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, gen.length * 2); GLT.stats.slotPasses++;
    }
    GLT.stats.slotsMade += gen.length; for (const e of gen) GLT.stats.slotTexels += e.a[2] * e.a[3] + e.b[2] * e.b[3];
    gltReset(); gl.useProgram(prev);
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, GLT.sbuf); gl.bufferData(gl.ARRAY_BUFFER, sd.subarray(0, n * 8), gl.STREAM_DRAW);
  return true;
}
// glcDraw's car draws with the blur (the stencil is set as there)
function gltCarsDraw(f, nm, pix, Vx, Vy, sx, sy) {
  if (nm) {   // the masks near cars into O: R ground, G bridges
    const W = canvas.width, H = canvas.height, mk = f.mk, Q = GLT.p.occ;
    if (!GLT.t.O || GLT.t.O.w !== W || GLT.t.O.h !== H) { gltDel(GLT.t.O); GLT.t.O = gltTex(W, H, false, gl.RG8); }
    const cc = gl.getParameter(gl.COLOR_CLEAR_VALUE);
    gl.bindFramebuffer(gl.FRAMEBUFFER, GLT.t.O.fb); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); gl.clearColor(cc[0], cc[1], cc[2], cc[3]);
    gl.useProgram(Q.p); gl.bindVertexArray(GLT.qvao); gl.disable(gl.BLEND); gl.uniform4f(Q.u.V, Vx, Vy, sx, sy); gl.uniform1i(Q.u.t, 0);
    for (let k = 0; k < nm; k++) {
      const t = GLC.masks.get(mk[4 * k]); if (!t) { GLC.stats.missing++; continue; }
      const lv = mk[4 * k + 3] ? 1 : 0; gl.colorMask(!lv, !!lv, false, false);
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.uniform4f(Q.u.Q, mk[4 * k + 1] * f.T - f.ox, mk[4 * k + 2] * f.T - f.oy, f.T, f.T);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    gl.colorMask(true, true, true, true); gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  }
  const P = GLT.p.car, U = P.u;
  gl.useProgram(P.p); gl.bindVertexArray(GLT.cvao); gl.bindBuffer(gl.ARRAY_BUFFER, GLC.buf);
  if (GLC.uploaded !== f.inst) { gl.bufferData(gl.ARRAY_BUFFER, new Uint8Array(f.inst), gl.DYNAMIC_DRAW); GLC.uploaded = f.inst; }
  for (const [u, tex] of [[5, mapTex], [4, GLT.t.hB.t], [3, GLT.t.B1.t]]) { gl.activeTexture(gl.TEXTURE0 + u); gl.bindTexture(gl.TEXTURE_2D, tex); gl.bindSampler(u, GLT.smp); }
  gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, nm ? GLT.t.O.t : null);
  gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, GLT.S ? GLT.S.slot.t : null);
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, GLC.atlas);
  const filt = pix ? gl.NEAREST : gl.LINEAR;
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filt); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filt);
  gl.uniform4f(U.V, Vx, Vy, sx, sy); gl.uniform2f(U.A, 1 / GLC.aw, 1 / GLC.ah); gl.uniform1f(U.q, f.rq); gl.uniform1f(U.px, pix ? 1 : 0);
  gl.uniform1f(U.e, GLT.M2 / GLT.kd); gl.uniform1i(U.t, 0); gl.uniform1i(U.b, 1); gl.uniform1i(U.O, 2); gl.uniform1i(U.B1, 3); gl.uniform1i(U.HB, 4); gl.uniform1i(U.Mp, 5); gl.uniform1f(U.uo, nm ? 1 : 0); gl.uniform1f(U.cx, GLT.cx); gl.uniform2f(U.S, 1 / SLW, 1 / SLH);
  gl.uniform2f(U.R, canvas.width, canvas.height); gl.uniform2f(U.E, GLT.E[0], GLT.E[1]); gl.uniform4f(U.Mk, ...GLT.m);
  gl.uniform1f(U.kd, GLT.kd); gl.uniform1f(U.M1, GLT.M1); gl.uniform1f(U.M2, GLT.M2);
  gl.enable(gl.BLEND);
  for (let lv = 0; lv < 2; lv++) {
    const count = lv ? f.n1 : f.n0, i0 = lv ? f.n0 : 0;
    if (!count) continue;
    gl.uniform1i(U.lvl, lv);
    gl.bindBuffer(gl.ARRAY_BUFFER, GLC.buf);
    gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 20, i0 * 20);
    gl.vertexAttribPointer(2, 4, gl.UNSIGNED_SHORT, false, 20, i0 * 20 + 8);
    gl.vertexAttribPointer(3, 1, gl.UNSIGNED_SHORT, true, 20, i0 * 20 + 16);
    gl.bindBuffer(gl.ARRAY_BUFFER, GLT.sbuf);
    gl.vertexAttribPointer(4, 4, gl.UNSIGNED_SHORT, false, 16, i0 * 16);
    gl.vertexAttribPointer(5, 4, gl.UNSIGNED_SHORT, false, 16, i0 * 16 + 8);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, count);
  }
  for (const u of [5, 4, 3, 2, 1]) { gl.activeTexture(gl.TEXTURE0 + u); gl.bindTexture(gl.TEXTURE_2D, null); gl.bindSampler(u, null); }
  gl.activeTexture(gl.TEXTURE0);
  GLT.stats.carDraws++;
}
// aircraft: into their own layer; on a frame that draws one, that layer is blurred the same way and drawn over
function gltPlanes(now) {
  const W = canvas.width, H = canvas.height;
  if (!GLT.t.P || GLT.t.P.w !== W || GLT.t.P.h !== H) {
    for (const k of ["P", "PB1", "PhB"]) gltDel(GLT.t[k]);
    Object.assign(GLT.t, { P: gltTex(W, H, true), PB1: gltTex(W, H), PhB: gltTex(Math.max(1, Math.ceil(W / 2)), Math.max(1, Math.ceil(H / 2))) });
    GLT.planesDrew = true;
  }
  const S = planes.stats, f0 = S.frames;
  gl.bindFramebuffer(gl.FRAMEBUFFER, GLT.t.P.fb);
  if (GLT.planesDrew) { const cc = gl.getParameter(gl.COLOR_CLEAR_VALUE); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); gl.clearColor(cc[0], cc[1], cc[2], cc[3]); }
  planes.frame(now);
  GLT.planesDrew = S.frames !== f0 && S.meshes + S.markers > 0;
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  if (!GLT.planesDrew) return;
  const prev = gl.getParameter(gl.CURRENT_PROGRAM);
  gltChain(GLT.t.P.t, GLT.t.PB1, GLT.t.PhB); GLT.stats.planeBlurs++;
  gl.enable(gl.BLEND); gltComposite(GLT.t.PB1, GLT.t.PhB); gl.disable(gl.BLEND);
  gl.useProgram(prev);
}
const gltRestored = () => { GLT.p = GLT.t = GLT.S = GLT.smp = null; GLT.slots.clear(); GLT.sh = [0, 0, 0]; GLT.skey = GLT.key = ""; GLT.dirty = true; GLT.planesDrew = false; };

// ---------------------------------------------------------------- view (drawing px; s = CSS px per drawing px)
let cw = 1, ch = 1, dpr = 1;
const v = { cx: W / 2, cy: H / 2, s: 0.05 };
let anim = null;   // { s, cx, cy } or { s, ax, ay, sx, sy } (zoom about an anchor)
let fling = null;  // { vx, vy } CSS px per ms
const sMin = () => Math.min(cw / (world.x1 - world.x0), ch / (world.y1 - world.y0));
const sMax = () => 6 / Math.min(devicePixelRatio || 1, 3);   // at most 6 device px per drawing px
const clampS = s => Math.min(sMax(), Math.max(sMin(), s));
function clampView() {
  v.s = clampS(v.s);
  v.cx = Math.min(world.x1, Math.max(world.x0, v.cx)); v.cy = Math.min(world.y1, Math.max(world.y0, v.cy));
}
const bounds = () => ({ x: v.cx - cw / 2 / v.s, y: v.cy - ch / 2 / v.s, width: cw / v.s, height: ch / v.s });
function fitRect(x, y, w, h, now) {
  const t = { s: clampS(Math.min(cw / w, ch / h)), cx: x + w / 2, cy: y + h / 2 };
  if (now) { anim = null; Object.assign(v, t); } else anim = t;
  fling = null; render();
}
// perf-energy lite v1: the canvas renders at most MAX_DPR device px per CSS px (?dpr=2 for full Retina).
const MAX_DPR = +params.get("dpr") || 1.5;
function resize() {
  dpr = Math.min(devicePixelRatio || 1, 3, MAX_DPR); cw = innerWidth; ch = innerHeight;
  canvas.width = over.width = Math.round(cw * dpr); canvas.height = over.height = Math.round(ch * dpr);
  gltRead();   // perf-energy gltilt v1
  render();
}
// The start view is the central drawing; phones fill the screen with it rather than show a thin strip.
function fitDrawing(now) {
  const s = phone ? Math.max(cw / W, ch / H) : Math.min(cw / W, ch / H);
  const t = { s: clampS(s), cx: W / 2, cy: H / 2 };
  if (now) { anim = null; Object.assign(v, t); } else anim = t;
  render();
}
function fitAll() {   // every drawn frame
  const x0 = Math.min(0, ...FRAMES.map(F => F.x0)), y0 = Math.min(0, ...FRAMES.map(F => F.y0));
  const x1 = Math.max(W, ...FRAMES.map(F => F.x0 + F.width)), y1 = Math.max(H, ...FRAMES.map(F => F.y0 + F.height)), m = 0.02 * (x1 - x0);
  fitRect(x0 - m, y0 - m, x1 - x0 + 2 * m, y1 - y0 + 2 * m);
}
let regionRect = [world.x0, world.y0, world.x1 - world.x0, world.y1 - world.y0];
const fitRegion = () => fitRect(...regionRect);
function zoomAt(f, sx = cw / 2, sy = ch / 2) {
  const from = anim?.ax !== undefined && anim.sx === sx && anim.sy === sy ? anim.s : v.s;
  anim = { s: clampS(from * f), ax: v.cx + (sx - cw / 2) / v.s, ay: v.cy + (sy - ch / 2) / v.s, sx, sy };
  fling = null; render();
}

// ---------------------------------------------------------------- tiles
// Loading without black or popping (Nov 18, 2026):
// - every image keeps a permanent base, its finest level that fits one 256 px tile, loaded first and never
//   evicted, so a missing tile always has a stand-in in the right colours;
// - a missing (or still fading) tile is drawn over the best cached coarser tile that covers it, or over its
//   cached finer tiles while zooming out; new tiles fade in;
// - tiles in view and the stand-ins drawn under them are never evicted; the cache is sized by texture memory;
// - a ring of tiles just outside the view is fetched last, so panning finds them ready.
// Moving without loading (P21, Nov 18): tiles for where a zoom or fling is heading and for 0.6 s ahead of a pan
// come before the rest; once the view is in, the ring and the next coarser level are prefetched (the ring as
// textures while memory allows, the rest as bytes in tilepack.js's Cache API store); a larger texture budget keeps
// the last screens; a lost WebGL context is restored instead of breaking the page.
// Each level's last row and column are drawn only as far as the image really reaches: the levels round their
// size up, and drawing that half pixel at full size let a coarse level spill past its image (east's dark
// bottom edge became a black bar over Richmond when zoomed out).
const cache = new Map();   // key -> { tex (null: failed, undefined: loading), used, born, bytes, pre (prefetched) }
// Texture bytes kept beyond what the view needs (P21: 96 MB on phones evicted the last screens, so going back
// re-decoded them). Devices that report 2 GB or less keep the P20 budget; a lost context is recovered below.
const lowMemory = (navigator.deviceMemory || 4) <= 2;
// perf-energy loading v1: computers that report 8 GB or more keep 1 GB of tiles on the GPU (going back to places seen
// re-decoded 517 tiles at 384 MB, 127 at 1 GB). The ring is decoded under 80% of the old budget only, as before.
const OLD_BUDGET = (phone ? (lowMemory ? 96 : 160) : (lowMemory ? 256 : 384)) * 2 ** 20;
const TEX_BUDGET = +params.get("texmb") * 2 ** 20 || (!phone && !lowMemory && navigator.deviceMemory >= 8 ? 1024 * 2 ** 20 : OLD_BUDGET);
const RING_BUDGET = Math.min(TEX_BUDGET, OLD_BUDGET);
const FADE = 180;   // ms
const RING = 1;   // tiles of prefetched margin at the screen's level (only once the view itself is in)
const RUN = 8;    // tiles per range request, when adjacent in a pack
let inflight = 0, inflightView = 0, uploads = [], wanted = [], texBytes = 0, tnow = 0, fading = false;
// Prefetch of the next levels (priority 7) only downloads: tilepack.js keeps every tile it fetches in the Cache
// API, so it later costs a decode, not a download, and GPU memory keeps what was actually seen. The ring (6) is
// decoded too while textures are under 80% of the budget (a pan then shows it at once); else it only downloads.
// No prefetch when the browser asks to save data.
const stored = new Set(), storing = new Set(), bytesOnly = prio => prio === 7 || prio === 6 && texBytes > 0.8 * RING_BUDGET;
const PREFETCH = !navigator.connection?.saveData;
// Background work also waits until the view has been still for 0.3 s: while panning or zooming fast, the ring and
// the next levels it fetched were mostly flown past (Nov 27: a 20 s fast tour fetched ~35% fewer bytes with it).
const BG_STILL = 300;   // ms
let movedAt = -1e9, bgTimer = 0;
const failures = new Map(), pinned = new Set();
// Batches contain at most four adjacent tiles, within one row and one pack.
function fail(key) {
  for (const P of pyramids) if (key.startsWith(P.url)) P.flaky = true;   // perf-energy loading v1: no longer a cover
  const n = (failures.get(key) || 0) + 1; failures.set(key, n);
  if (n <= 3) { cache.delete(key); setTimeout(render, 500 * 2 ** n); }
  else if (cache.has(key)) cache.get(key).tex = null;
}
// Background work (prefetch: the ring, finer and coarser levels, bases out of view; priority 6 and up) waits
// while indexes load or anything the view needs is in flight, and uses at most 4 of the 12 requests: started as
// the first indexes came in, it held up the view's own tiles.
const diag = params.has("diag") ? { f: 0, c: 0, d: 0, idle: false } : null;
if (diag) {
  const el = Object.assign(document.createElement("div"), { id: "diag" });
  Object.assign(el.style, { position: "fixed", left: "8px", bottom: "8px", zIndex: 1000, padding: "4px 8px", borderRadius: "6px",
    background: "rgba(0,0,0,.75)", color: "#fff", font: "12px/1.4 ui-monospace,monospace", pointerEvents: "none" });
  document.body.append(el);
  setInterval(() => { el.textContent = `frames ${diag.f}/s · car frames ${diag.c}/s · decodes ${diag.d}/s · canvas ${canvas.width}x${canvas.height} (x${dpr}) · s ${v.s.toFixed(3)} · cars ${diag.idle ? "paused" : "running"}`; diag.f = diag.c = diag.d = 0; }, 1000);
}
const decodeTile = (blob, P) => (diag && diag.d++, 0) || P.alphaFrame ? createImageBitmap(blob, { premultiplyAlpha: "premultiply" }) : createImageBitmap(blob);
function request() {
  while (inflight < 12 && wanted.length) {
    if (wanted[0][8] >= 6 && (inflight >= 4 || inflightView || indexing() || performance.now() - movedAt < BG_STILL)) break;
    const w = wanted.shift(), [key, url, smooth, , P] = w, view = w[8] < 6;
    if (cache.has(key) || bytesOnly(w[8]) && (stored.has(key) || storing.has(key))) continue;
    if (P.pk) { requestRun(w); continue; }
    if (bytesOnly(w[8])) {   // the browser's HTTP cache keeps it
      storing.add(key); inflight++;
      fetch(url).then(r => r.ok && r.blob()).then(b => { if (b) stored.add(key); }, () => {}).finally(() => { storing.delete(key); inflight--; render(); });
      continue;
    }
    cache.set(key, { tex: undefined, used: 0 }); inflight++; inflightView += view;
    fetch(url).then(r => r.ok ? r.blob() : Promise.reject(new Error(`Tile ${r.status}: ${url}`)))
      .then(b => decodeTile(b, P)).then(bmp => uploads.push([key, bmp, smooth]), () => fail(key))
      .finally(() => { inflight--; inflightView -= view; render(); });
  }
}
function requestRun([, , smooth, , P, l, c, r, prio]) {   // prefetched textures (the ring) are evicted first until drawn
  const only = bytesOnly(prio), view = prio < 6;
  const same = w => w[4] === P && w[5] === l && w[7] === r && bytesOnly(w[8]) === only;
  const want = new Set(wanted.filter(w => same(w) && !cache.has(w[0]) && !(only && (stored.has(w[0]) || storing.has(w[0])))).map(w => w[6]));
  let c0 = c, c1 = c;
  while (c1 - c0 + 1 < RUN && want.has(c1 + 1) && adjacent(P.pk, l, r, c1)) c1++;
  while (c1 - c0 + 1 < RUN && want.has(c0 - 1) && adjacent(P.pk, l, r, c0 - 1)) c0--;
  const keys = [];
  for (let x = c0; x <= c1; x++) {
    const key = `${P.url}${l}/${x}_${r}`; keys.push(key);
    if (only) storing.add(key); else cache.set(key, { tex: undefined, used: 0, pre: prio >= 6 });
  }
  wanted = wanted.filter(w => !(same(w) && w[6] >= c0 && w[6] <= c1));
  inflight++; inflightView += view;
  if (only) {
    getRun(P.pk, l, r, c0, c1).then(() => keys.forEach(k => stored.add(k)), e => console.warn(e))
      .finally(() => { keys.forEach(k => storing.delete(k)); inflight--; render(); });
    return;
  }
  getRun(P.pk, l, r, c0, c1).then(blobs => Promise.all(blobs.map((b, i) =>
    decodeTile(b, P).then(bmp => uploads.push([keys[i], bmp, smooth]), () => fail(keys[i])))),
    e => { console.warn(e); keys.forEach(fail); }).finally(() => { inflight--; inflightView -= view; render(); });
}
// A read-only diagnostic used by the packed/unpacked screenshot check.
window.__tiles = { get idle() { return !anim && !fling && !inflight && !uploads.length && !fading && !indexing() && !wanted.some(w => !cache.has(w[0])); },
  get failures() { return [...failures.values()].reduce((a, n) => a + n, 0); },
  get textureMB() { return texBytes / 2 ** 20; } };
function evict(frame) {
  if (texBytes <= TEX_BUDGET) return;
  const old = [...cache].filter(([k, c]) => c.tex && c.used < frame && !pinned.has(k)).sort((a, b) => a[1].used - b[1].used);
  for (const [k, c] of old) {
    if (texBytes <= TEX_BUDGET) break;
    gl.deleteTexture(c.tex); texBytes -= c.bytes; cache.delete(k);
  }
}
const clip = (x, y) => [((x - v.cx) * v.s) / (cw / 2), -((y - v.cy) * v.s) / (ch / 2)];
// u, w: the share of the texture drawn (the last tile of a row or column can end inside its last pixel)
function quad(tex, x0, y0, x1, y1, a = 1, u = 1, w = 1, u0 = 0, v0 = 0) {
  const [ax, ay] = clip(x0, y0), [bx, by] = clip(x1, y1);
  gl.bindTexture(gl.TEXTURE_2D, tex); gl.uniform4f(uR, ax, ay, bx, by); gl.uniform4f(uU, u, w, u0, v0); gl.uniform1f(uA, a);
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
}
const alpha = t => Math.min(1, (tnow - t.born) / FADE);
// A stand-in (a coarser level stretched over the screen's) is smoothed rather than drawn as blocks.
function drawTile(P, l, c, r, t, smooth) {
  const f = 2 ** (P.maxL - l), s = f * P.k, ew = P.w / f, eh = P.h / f;   // the image's true size at this level
  // tiles carry one pixel of overlap on inner edges; drawn in place, so neighbours overlap exactly
  const ax = c * TILE - (c > 0), ay = r * TILE - (r > 0);
  const bx = Math.min(Math.ceil(ew), (c + 1) * TILE + 1), by = Math.min(Math.ceil(eh), (r + 1) * TILE + 1);
  const ex = Math.min(bx, ew), ey = Math.min(by, eh), a = alpha(t);
  if (a < 1) { fading = true; gl.enable(gl.BLEND); }
  gl.bindTexture(gl.TEXTURE_2D, t.tex); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, smooth ? gl.LINEAR : gl.NEAREST);
  quad(t.tex, P.x0 + ax * s, P.y0 + ay * s, P.x0 + ex * s, P.y0 + ey * s, a, (ex - ax) / (bx - ax), (ey - ay) / (by - ay));
  if (a < 1) gl.disable(gl.BLEND);
}
const tileKey = (P, l, c, r) => `${P.url}${l}/${c}_${r}`;

// perf-energy loading v1: tiles nobody can see. An opaque frame (not in tile-alpha) is drawn without blending and fills its
// rectangle at every level, so a tile whose drawn rectangle lies inside one drawn after it (basemap, "below" frames
// with the basemap, the drawing, "above" frames in FRAMES order) is covered at every pixel once that frame paints
// there. Such a tile is not drawn while the cover's textures there are all faded in, and not requested or prefetched
// while the cover (its index in) has textures over the whole tile, or they are on their way (in flight, or asked for
// in this frame at the same or a higher priority): what shows meanwhile is what showed before the tile came in (its
// own coarser tiles, the layers under it). A cover whose index or one of whose tiles failed no longer
// counts. Which covers hold a tile is worked out once per tile (P.hid). ?hidden=keep loads and draws them as before.
const HIDE = params.get("hidden") !== "keep";
const drawOrder = [basemap, ...frames.filter(P => P.layer === "below"), drawing, ...frames.filter(P => P.layer === "above")];
for (const P of pyramids) { P.rect = [P.x0, P.y0, P.x0 + P.w * P.k, P.y0 + P.h * P.k]; P.covers = []; P.hid = []; }
if (HIDE) drawOrder.forEach((P, i) => {
  const [x0, y0, x1, y1] = P.rect;
  P.covers = drawOrder.slice(i + 1).filter(C => !C.alphaFrame && C.rect[0] < x1 && C.rect[2] > x0 && C.rect[1] < y1 && C.rect[3] > y0);
});
function tileRect(P, l, c, r) {   // what drawTile fills, overlap included, in drawing px
  const f = 2 ** (P.maxL - l), s = f * P.k;
  return [P.x0 + (c * TILE - (c > 0)) * s, P.y0 + (r * TILE - (r > 0)) * s,
          P.x0 + Math.min((c + 1) * TILE + 1, P.w / f) * s, P.y0 + Math.min((r + 1) * TILE + 1, P.h / f) * s];
}
function hiders(P, l, c, r) {   // the later opaque frames whose rectangle holds this tile, or null
  const h = P.hid[l] ??= new Map(), i = r * 65536 + c;
  let list = h.get(i);
  if (list === undefined) {
    const [x0, y0, x1, y1] = tileRect(P, l, c, r);
    list = P.covers.filter(C => C.rect[0] <= x0 && C.rect[1] <= y0 && C.rect[2] >= x1 && C.rect[3] >= y1);
    h.set(i, list = list.length ? list : null);
  }
  return list;
}
// Does ok(key) hold for all of C's tiles over the rectangle at one level from lo to hi? (coarse first: fewest tiles)
function hasTiles(C, [x0, y0, x1, y1], hi, lo, ok) {
  for (let l = lo; l <= hi; l++) {
    const f = 2 ** (C.maxL - l), S = f * C.k * TILE;
    const c0 = Math.max(0, Math.floor((x0 - C.x0) / S)), c1 = Math.min(Math.ceil(Math.ceil(C.w / f) / TILE) - 1, Math.ceil((x1 - C.x0) / S) - 1);
    const r0 = Math.max(0, Math.floor((y0 - C.y0) / S)), r1 = Math.min(Math.ceil(Math.ceil(C.h / f) / TILE) - 1, Math.ceil((y1 - C.y0) / S) - 1);
    let all = true;
    for (let r = r0; all && r <= r1; r++) for (let c = c0; c <= c1; c++) if (!ok(tileKey(C, l, c, r))) { all = false; break; }
    if (all) return true;
  }
  return false;
}
// the coarsest stand-in drawPyramid draws for C at level L ("above" frames: three levels)
const lowest = (C, L) => C.layer === "above" ? Math.max(C.baseL, L - 3) : C.baseL;
const faded = key => { const t = cache.get(key); return !!t?.tex && alpha(t) >= 1; };
// Not drawn this frame: a cover drawn after it paints all of the tile that is in view with faded-in textures.
function painted(P, l, c, r) {
  const h = hiders(P, l, c, r);
  if (!h) return false;
  const [x0, y0, x1, y1] = tileRect(P, l, c, r), b = bounds();
  const rect = [Math.max(x0, b.x), Math.max(y0, b.y), Math.min(x1, b.x + b.width), Math.min(y1, b.y + b.height)];
  for (const C of h) {
    if (!C.ready || C.failed || C.layer === "below" && !basemapOn) continue;
    const L = Math.max(C.baseL, levelFor(C));
    if (hasTiles(C, rect, L, lowest(C, L), faded)) return true;
  }
  return false;
}
// The tiles this frame asks for, less those a cover (index in) has, is fetching or asks for (same or higher priority,
// decoded if this one would be) over the whole tile, at the level matching it (or one finer) down to the coarsest
// stand-in it would draw there.
function unseen(need) {
  const hid = need.map(w => w[4].covers.length ? hiders(w[4], w[5], w[6], w[7]) : null);
  if (!hid.some(Boolean)) return need;
  const asked = new Map();
  for (const w of need) if (!(asked.get(w[0]) <= w[8])) asked.set(w[0], w[8]);
  return need.filter(([key, , , , P, l, c, r, prio], i) => {
    const h = hid[i];   // (a key asked twice is kept or dropped alike: coming only loosens as prio grows)
    if (!h) return true;
    const only = bytesOnly(prio), rect = tileRect(P, l, c, r), px = 2 ** (P.maxL - l) * P.k;   // drawing px per pixel
    const coming = k => {
      const t = cache.get(k), q = asked.get(k);
      return t ? t.tex !== null : q <= prio && (only || !bytesOnly(q)) || only && (stored.has(k) || storing.has(k));
    };
    for (const C of h) {
      if (!C.ready || C.failed || C.flaky) continue;
      const L = Math.max(C.baseL, Math.min(C.maxL, Math.ceil(C.maxL - Math.log2(px / C.k) - 1e-9)));
      if (hasTiles(C, rect, Math.min(C.maxL, L + 1), lowest(C, L), coming)) return false;
    }
    return true;
  });
}
// The level that matches the screen (or another view: { cx, cy, s })
const levelFor = (P, w = v) => Math.max(0, Math.min(P.maxL, Math.ceil(P.maxL + Math.log2(w.s * P.k * dpr) - 0.1)));
const boundsOf = w => ({ x: w.cx - cw / 2 / w.s, y: w.cy - ch / 2 / w.s, width: cw / w.s, height: ch / w.s });
// Tile columns and rows of level l over the view, m tiles of margin
function span(P, l, m = 0, w = v) {
  const b = boundsOf(w), f = 2 ** (P.maxL - l), s = f * P.k * TILE;
  const cols = Math.ceil(Math.ceil(P.w / f) / TILE), rows = Math.ceil(Math.ceil(P.h / f) / TILE);
  return [Math.max(0, Math.floor((b.x - P.x0) / s) - m), Math.min(cols - 1, Math.floor((b.x + b.width - P.x0) / s) + m),
          Math.max(0, Math.floor((b.y - P.y0) / s) - m), Math.min(rows - 1, Math.floor((b.y + b.height - P.y0) / s) + m)];
}
// need entries: [key, url, smooth, distance², P, level, column, row, priority]; lower priority first:
// 0 bases in view, 2 quick stand-ins (two levels coarser), 3 where a zoom or fling is heading, 4 the screen's level,
// 5 ahead of a pan; background: 6 the ring outside the view, 7 the next coarser level for a zoom out (and on
// desktops the next finer one at the centre), 8 bases out of view. The basemap one step behind the others (it is mostly hidden).
function want(P, l, c, r, prio, need) {
  const diskLevel = P.padded ? P.maxL - l : l;
  if (P.padded && !available[diskLevel]?.has(`${c}_${r}`)) return;
  const key = tileKey(P, l, c, r);
  if (cache.has(key) || bytesOnly(prio) && (stored.has(key) || storing.has(key))) return;
  const f = 2 ** (P.maxL - l) * P.k, dx = P.x0 + (c + 0.5) * TILE * f - v.cx, dy = P.y0 + (r + 0.5) * TILE * f - v.cy;
  need.push([key, `${P.url}${diskLevel}/${c}_${r}.${P.fmt || format}`, P.smooth, dx * dx + dy * dy, P, l, c, r, prio + (P === basemap)]);
}
function wantBase(P, need, prio) {
  if (!P.ready) return;
  pinned.add(tileKey(P, P.baseL, 0, 0)); want(P, P.baseL, 0, 0, prio, need);
}
// The tiles of another view (where the camera is heading)
function wantView(P, w, prio, need) {
  const b = boundsOf(w);
  if (b.x + b.width < P.x0 || b.y + b.height < P.y0 || b.x > P.x0 + P.w * P.k || b.y > P.y0 + P.h * P.k) return;
  if (!P.ready) { loadIndex(P); return; }
  const L = Math.max(P.baseL, levelFor(P, w)), [c0, c1, r0, r1] = span(P, L, 0, w);
  for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) want(P, L, c, r, prio, need);
}
let ahead = [];   // [view, priority]: set each frame
// Draws what it has of an image for the view and lists the tiles it lacks.
// RGBA overlays must reveal the lower map at zero alpha. Each target cell uses
// one ready level, with its overlap trimmed, so translucent water never blends twice.
function drawAlphaCells(P, level, c0, c1, r0, r1, frame, gone) {
  const cell = TILE * 2 ** (P.maxL - level);
  gl.enable(gl.BLEND);
  for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) {
    if (gone?.has(r * 65536 + c) || (P.padded && !available[P.maxL - level].has(`${c}_${r}`))) continue;
    for (let l = level; l >= P.baseL; l--) {
      const shift = level - l, col = c >> shift, row = r >> shift;
      const tile = cache.get(tileKey(P, l, col, row));
      if (!tile?.tex) continue;
      const step = 2 ** (P.maxL - l);
      const ax = col * TILE - (!P.padded && col > 0), ay = row * TILE - (!P.padded && row > 0);
      const tw = P.padded ? TILE : Math.min(Math.ceil(P.w / step), (col + 1) * TILE + 1) - ax;
      const th = P.padded ? TILE : Math.min(Math.ceil(P.h / step), (row + 1) * TILE + 1) - ay;
      const x = c * cell, y = r * cell, endX = Math.min(x + cell, P.w), endY = Math.min(y + cell, P.h);
      tile.used = frame;
      gl.bindTexture(gl.TEXTURE_2D, tile.tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, l < level ? gl.LINEAR : gl.NEAREST);
      quad(tile.tex, P.x0 + x * P.k, P.y0 + y * P.k, P.x0 + endX * P.k, P.y0 + endY * P.k,
           1, (endX - x) / (step * tw), (endY - y) / (step * th), (x / step - ax) / tw, (y / step - ay) / th);
      break;
    }
  }
  gl.disable(gl.BLEND);
}
function drawPyramid(P, frame, need) {
  for (const [w, prio] of ahead) wantView(P, w, prio, need);
  const b = bounds(), vx0 = b.x, vy0 = b.y, vx1 = b.x + b.width, vy1 = b.y + b.height;
  if (vx1 < P.x0 || vy1 < P.y0 || vx0 > P.x0 + P.w * P.k || vy0 > P.y0 + P.h * P.k) { wantBase(P, need, 8); return; }
  if (!P.ready) { loadIndex(P); return; }
  wantBase(P, need, 0);
  // below its base the whole image is under ~128 px: the base itself is drawn
  const L = Math.max(P.baseL, levelFor(P)), [c0, c1, r0, r1] = span(P, L), [fc0, fc1, fr0, fr1] = L < P.maxL ? span(P, L + 1) : [];
  const under = new Map(), finer = [], top = [];
  const ready = t => t?.tex && alpha(t) >= 1;
  const gone = P.covers.length ? new Set() : null;   // cells a later opaque frame paints this frame
  for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) {
    if (gone && painted(P, L, c, r)) { gone.add(r * 65536 + c); continue; }
    const t = cache.get(tileKey(P, L, c, r));
    if (t?.tex) { t.used = frame; top.push([L, c, r, t]); if (alpha(t) >= 1) continue; }
    else if (t === undefined) want(P, L, c, r, anim ? 5 : 4, need);   // while zooming, the target's tiles first
    // zooming out: the finer tiles still cached
    let covered = 0;
    if (!t?.tex && L < P.maxL) {
      for (let y = 2 * r; y <= 2 * r + 1; y++) for (let x = 2 * c; x <= 2 * c + 1; x++) {
        if (x < fc0 || x > fc1 || y < fr0 || y > fr1) { covered++; continue; }   // out of view: nothing to cover
        const k = cache.get(tileKey(P, L + 1, x, y));
        if (k?.tex) { k.used = frame; finer.push([L + 1, x, y, k]); if (alpha(k) >= 1) covered++; }
      }
    }
    if (covered === 4) continue;
    // the best coarser tiles cached, down to the first fully shown one; an "above" layer only uses near ones, else
    // the sharper image under it shows until its own tiles fade in (its blurred base looked like a smudge)
    for (let l = L - 1; l >= (P.layer === "above" ? Math.max(0, L - 3) : 0); l--) {
      const s = L - l, key = tileKey(P, l, c >> s, r >> s), a = cache.get(key);
      if (!a?.tex) continue;
      a.used = frame; under.set(key, [l, c >> s, r >> s, a]);
      if (ready(a)) break;
    }
  }
  // quick stand-ins two levels coarser (one or two tiles cover a phone screen), and keep what is in view
  const q = Math.max(P.baseL, L - 2);
  if (q < L) {
    const [s0, s1, t0, t1] = span(P, q);
    for (let r = t0; r <= t1; r++) for (let c = s0; c <= s1; c++) {
      const t = cache.get(tileKey(P, q, c, r));
      if (t) t.used = frame; else want(P, q, c, r, 2, need);
    }
  }
  // background, once the view is in: the ring just outside it, the next coarser level over what a 2x zoom out
  // shows, and on desktops the next finer level over the middle third of the screen (on a phone it cost ~3 MB in
  // the P21 tour for little: zooming in reaches new detail anyway)
  const [g0, g1, h0, h1] = span(P, L, RING);
  for (let r = h0; r <= h1; r++) for (let c = g0; c <= g1; c++)
    if (PREFETCH && (r < r0 || r > r1 || c < c0 || c > c1)) want(P, L, c, r, 6, need);   // not kept from eviction
  // Large 1024px contributor tiles cost four times the decoded pixels. Fetch a finer level on zoom.
  if (PREFETCH && TILE <= 512 && !phone && L < P.maxL) {
    const [a0, a1, b0, b1] = span(P, L + 1, 0, { cx: v.cx, cy: v.cy, s: v.s * 3 });
    for (let r = b0; r <= b1; r++) for (let c = a0; c <= a1; c++) want(P, L + 1, c, r, 7, need);
  }
  if (PREFETCH && L - 1 >= P.baseL) {
    const [a0, a1, b0, b1] = span(P, L - 1, 0, { cx: v.cx, cy: v.cy, s: v.s / 2 });
    for (let r = b0; r <= b1; r++) for (let c = a0; c <= a1; c++) want(P, L - 1, c, r, 7, need);
  }
  if (P.alphaFrame) { drawAlphaCells(P, L, c0, c1, r0, r1, frame, gone); return; }
  for (const [l, c, r, t] of [...under.values()].sort((a, b) => a[0] - b[0])) drawTile(P, l, c, r, t, true);
  for (const [l, c, r, t] of finer) drawTile(P, l, c, r, t, P.smooth);
  for (const [l, c, r, t] of top) drawTile(P, l, c, r, t, P.smooth);
}
// The drawing is opaque, so while the view lies well inside it (half a screen of margin, so the
// basemap is back before any of it can show) the basemap and UBC are neither drawn nor loaded.
let basemapOn = true;
function insideDrawing() {
  const b = bounds();
  return b.x - b.width / 2 >= 0 && b.y - b.height / 2 >= 0 && b.x + 1.5 * b.width <= W && b.y + 1.5 * b.height <= H;
}

// ---------------------------------------------------------------- overlays (2D canvas over the map)
let rings = null, nextAreas = [], who = null, whoOn = false;
let pin = null, pinHit = null;   // a supporter's pin (PINS) and its tap area in CSS px
const PIN_MIN_S = 0.02;   // CSS px per drawing px: about the central drawing filling a laptop screen, halved
const pinLogo = new Image();
// Only the segments of a closed dashed ring near the view are stroked, each run starting at its own place in the
// dash pattern, so the dashes in view lie where a whole-ring stroke puts them. Dashing the whole Metro outline
// (840 points, ~1.5 M drawing px long) on every frame of a pan cost the GPU process ~6 ms a frame (Nov 27).
function strokeInView(r, period, m) {
  const b = bounds(), x0 = b.x - m, y0 = b.y - m, x1 = b.x + b.width + m, y1 = b.y + b.height + m;
  let cum = 0, run = false;
  for (let i = 0, n = r.length; i < n; i++) {
    const [ax, ay] = r[i], [bx, by] = r[(i + 1) % n];
    if (Math.max(ax, bx) >= x0 && Math.min(ax, bx) <= x1 && Math.max(ay, by) >= y0 && Math.min(ay, by) <= y1) {
      if (!run) { octx.beginPath(); octx.lineDashOffset = cum % period; octx.moveTo(ax, ay); run = true; }
      octx.lineTo(bx, by);
    } else if (run) { octx.stroke(); run = false; }
    cum += Math.hypot(bx - ax, by - ay);
  }
  if (run) octx.stroke();
  octx.lineDashOffset = 0;
}
function drawOverlays() {
  octx.setTransform(1, 0, 0, 1, 0, 0); octx.clearRect(0, 0, over.width, over.height);
  const s = v.s, ox = (cw / 2 - v.cx * s) * dpr, oy = (ch / 2 - v.cy * s) * dpr;   // drawing px -> device px
  if (basemapOn && rings) {   // Metro Vancouver's outline (scripts/basemap.py), kilometres outside the frame
    octx.setTransform(s * dpr, 0, 0, s * dpr, ox, oy);
    octx.lineWidth = 1.25 / s; octx.setLineDash([5 / s, 4 / s]); octx.lineJoin = "round";
    octx.strokeStyle = "rgba(255, 181, 71, 0.6)";
    for (const r of rings) strokeInView(r, 9 / s, 20 / s);
  }
  if (basemapOn && nextAreas.length) {   // areas rendered and queued for drawing (next.json)
    octx.setTransform(dpr, 0, 0, dpr, 0, 0);
    for (const { rect: [x, y, rw, rh] } of nextAreas) {
      const sx = ox / dpr + x * s, sy = oy / dpr + y * s, sw = rw * s, sh = rh * s;
      octx.fillStyle = "rgba(168, 212, 255, 0.07)"; octx.fillRect(sx, sy, sw, sh);
      octx.lineWidth = 1.5; octx.setLineDash([6, 5]); octx.strokeStyle = "rgba(168, 212, 255, 0.85)";
      octx.strokeRect(sx + 0.75, sy + 0.75, sw - 1.5, sh - 1.5);
      if (sw > 150 && sh > 40) {
        octx.setLineDash([]);
        octx.font = "600 12px -apple-system, BlinkMacSystemFont, Inter, sans-serif";
        octx.textBaseline = "top";
        const label = "Coming soon", tw = octx.measureText(label).width;
        const lx = Math.max(sx, 0) + 10, ly = Math.max(sy, 0) + 10;
        if (lx + tw < sx + sw - 6 && ly + 16 < sy + sh) {
          octx.fillStyle = "rgba(14, 22, 32, 0.75)"; octx.fillRect(lx - 6, ly - 4, tw + 12, 22);
          octx.fillStyle = "#cfe6ff"; octx.fillText(label, lx, ly + 1);
        }
      }
    }
  }
  if (whoOn && who) {   // tile edges, tinted by the model that drew each tile (scripts/provenance.py)
    octx.setTransform(s * dpr, 0, 0, s * dpr, ox, oy); octx.setLineDash([]);
    const T = who.tile;
    for (const [i, j, k] of who.tiles) { octx.fillStyle = who.models[k].color + "55"; octx.fillRect(i * T, j * T, T, T); }
    octx.lineWidth = 1 / s; octx.strokeStyle = "rgba(0,0,0,0.35)";
    for (const [i, j] of who.tiles) octx.strokeRect(i * T, j * T, T, T);
  }
  // A supporter's office, after its pin button in the panel was clicked; tapping it opens their site.
  // Hidden when zoomed out past the central drawing, smaller and without its label at neighbourhood zoom.
  if (pin && s >= PIN_MIN_S) {
    octx.setTransform(dpr, 0, 0, dpr, 0, 0); octx.setLineDash([]);
    const z = 0.55 + 0.45 * Math.max(0, Math.min(1, Math.log(s / 0.04) / Math.log(0.25 / 0.04))), label = s >= 0.1;
    const px = ox / dpr + pin.x * s, py = oy / dpr + pin.y * s, r = 13 * z, hy = py - 24 * z, b = Math.acos(13 / 24);
    octx.fillStyle = "rgba(0, 0, 0, 0.3)"; octx.beginPath(); octx.ellipse(px, py, 6 * z, 2.5 * z, 0, 0, 2 * Math.PI); octx.fill();
    octx.shadowColor = "rgba(0, 0, 0, 0.45)"; octx.shadowBlur = 6 * z; octx.shadowOffsetY = 1;
    octx.fillStyle = "#fff"; octx.beginPath(); octx.moveTo(px, py);
    octx.arc(px, hy, r, Math.PI / 2 + b, 2.5 * Math.PI - b); octx.closePath(); octx.fill();
    let x1 = px + r;
    if (label) {
      octx.font = "600 12px -apple-system, BlinkMacSystemFont, Inter, sans-serif"; octx.textBaseline = "middle";
      const lx = px + r + 6, lw = octx.measureText(pin.label).width + 16;
      octx.fillStyle = "rgba(14, 22, 32, 0.85)"; octx.beginPath(); octx.roundRect(lx, hy - 11, lw, 22, 11); octx.fill();
      octx.shadowColor = "transparent";
      octx.fillStyle = "#e8eef5"; octx.fillText(pin.label, lx + 8, hy + 0.5);
      x1 = lx + lw;
    }
    octx.shadowColor = "transparent";
    if (pinLogo.complete && pinLogo.naturalWidth) octx.drawImage(pinLogo, px - 8 * z, hy - 8 * z, 16 * z, 16 * z);
    // at least a 24 px target on phones, even when the pin is drawn small
    const pad = Math.max(0, 12 - r);
    pinHit = [px - r - pad, hy - r - pad, x1 + pad, Math.max(hy + r, py) + pad];
  } else pinHit = null;
}

// ---------------------------------------------------------------- traffic
// In a worker (traffic-worker.js), which sends back each frame of cars as a bitmap for the view it
// was drawn for. ?traffic=main runs it on the page as before (the check scripts read its internals).
let cars = null, carTex = null, traffic = null;
const viewHandlers = [];
const item = {   // the drawing, in the shape traffic.js and the check scripts expect (OpenSeadragon's)
  imageToViewerElementCoordinates: p => ({ x: (p.x - v.cx) * v.s + cw / 2, y: (p.y - v.cy) * v.s + ch / 2 }),
  imageToViewportRectangle: (x, y, width, height) => ({ x, y, width, height }),
  getBounds: () => ({ x: 0, y: 0, width: W, height: H }),
};
const viewer = {
  canvas: $("cars"),
  addHandler: (name, fn) => { if (name === "update-viewport") viewHandlers.push(fn); },
  viewport: { fitBounds: (r, now) => fitRect(r.x, r.y, r.width, r.height, now), getBounds: () => bounds() },
  world: { getItemAt: i => [{ get opacity() { return basemapOn ? 1 : 0; }, getBounds: () => ({ x: world.x0, y: world.y0, width: world.x1 - world.x0, height: world.y1 - world.y0 }) },
    item, { getBounds: () => ({ x: UBC.x0, y: UBC.y0, width: UBC.width, height: UBC.height }) }][i] },
};
async function trafficOnPage() {
  // traffic.js builds its points with OpenSeadragon.Point; the only part of it it needs
  window.OpenSeadragon ??= { Point: class { constructor(x, y) { this.x = x; this.y = y; } } };
  gltFallback();   // perf-energy gltilt v1: its cars are on their own canvas, under the CSS blur
  traffic = await features.traffic.start(viewer, item);
  render();
}
function trafficInWorker() {
  const stats = {};
  const worker = features.traffic.worker();
  traffic = { enabled: true, setEnabled(on) { this.enabled = on; worker.postMessage({ enabled: on }); if (!on) cars = null; render(); return on; } };
  window.__traffic = { viewer, item, stats, get cars() { return stats.cars; }, get fps() { return stats.fps; }, get ms() { return stats.ms; }, get time() { return stats.time; }, get enabled() { return traffic.enabled; } };
  let failed = false;
  const fail = e => { if (failed) return; failed = true; console.warn("traffic worker:", e); worker.terminate(); cars = null; trafficOnPage(); };
  worker.onerror = e => fail(e.message || "error");
  worker.onmessage = ({ data }) => {
    if (data.error) return fail(data.error);
    if (data.stats) { Object.assign(stats, data.stats); return; }
    if (data.ready) { lastSent = ""; render(); return; }
    if (data.empty) { glcFree(data.free); cars = null; render(); return; }
    if (data.gl) {   // perf-energy glcars v1: an instance list (and, with ?glcmp, the bitmap too)
      if (data.epoch !== GLC.epoch) { data.gl.atlas?.close(); for (const [, b] of data.gl.masks) b.close(); data.bmp?.close(); glcFree(data.free); ackCars(data.seq); return; }
      glcIngest(data.gl);
      const st = GLC.stats; st.frames++; st.bytes += data.gl.inst.byteLength + data.gl.mk.byteLength;
      if (diag) diag.c++;
      if (data.bmp) { carTex = texture(data.bmp, false, carTex || undefined); data.bmp.close(); }
      cars = data; glcFree(data.free); renderOverlay(); return;
    }
    if (data.free) glcFree(data.free);
    if (!data.bmp) return;
    gltFallback();   // perf-energy gltilt v1: a full-screen car bitmap (legacy data): the CSS layers blur it
    if (diag) diag.c++;
    carTex = texture(data.bmp, false, carTex || undefined); data.bmp.close();
    cars = data; renderOverlay();
  };
  // after a restored context: textures are gone; the worker sends the atlas and masks again (frames of the old epoch are dropped)
  glcRestored = () => { GLC.prog = GLC.atlas = GLC.uploaded = null; GLC.masks.clear(); GLC.epoch++; worker.postMessage({ resend: GLC.epoch }); };
  window.__traffic.gl = GLC.stats;
  worker.postMessage({ gl: GLCARS, phone, ...features.traffic.options });
  ackCars = seq => worker.postMessage({ ack: seq });
  // Cars pause after IDLE_MS without input (the last frame stays on screen) and while the tab is hidden; input restarts them.
  const IDLE_MS = 1000 * (params.has("idle") ? +params.get("idle") || 0 : 20);
  let idle = false, idleTimer = 0;
  const vis = () => { worker.postMessage({ paused: document.hidden || idle }); if (diag) diag.idle = idle; };
  const wake = () => {
    clearTimeout(idleTimer); if (IDLE_MS > 0) idleTimer = setTimeout(() => { idle = true; vis(); }, IDLE_MS);
    if (idle) { idle = false; vis(); }
  };
  for (const t of ["pointerdown", "pointermove", "wheel", "keydown", "touchstart"]) addEventListener(t, wake, { capture: true, passive: true });
  document.addEventListener("visibilitychange", vis); wake(); vis();
  sendView = () => worker.postMessage({ view: { vx: v.cx - cw / 2 / v.s, vy: v.cy - ch / 2 / v.s, s: v.s, cw, ch, dpr, ahead: ahead.map(([a]) => [a.cx, a.cy, a.s]) } });
}
let sendView = () => {}, lastSent = "", ackCars = () => {}, ackedSeq = 0, glcRestored = () => {};
// cars in WebGL (perf-energy glcars v1) unless ?glcars=0, ?lanes (a 2D debug view) or no stencil buffer; ?glcmp: both ways
const GLCARS = params.get("glcars") === "0" || params.has("lanes") || !gl.getContextAttributes()?.stencil ? 0 : params.has("glcmp") ? 2 : 1;
const offscreenOK = typeof OffscreenCanvas !== "undefined" && !!new OffscreenCanvas(1, 1).getContext("2d");
// perf-energy gltilt v1: the blur in WebGL when every car is drawn there (or there are none); ?gltilt=0 keeps the CSS layers.
// #tilt's hidden attribute (Blur button, B, ?tilt=off, localStorage "iso-tilt") stays the on/off state; a change redraws.
GLT.ok = params.get("gltilt") !== "0" && (!features.traffic || params.get("traffic") === "off" || (GLCARS > 0 && params.get("traffic") !== "main" && offscreenOK));
$("tilt").classList.toggle("gl", GLT.ok);
new MutationObserver(() => renderOverlay()).observe($("tilt"), { attributes: true, attributeFilter: ["hidden"] });
// Started once the first view's tiles are in (at most 4 s): on a phone its data (~0.4 MB) slowed them.
const whenIdle = [loadAllIndexes];
setTimeout(loadAllIndexes, 6000);   // in case the first view never settles
if (features.traffic && params.get("traffic") !== "off") {
  let started = false;
  const go = () => { if (started) return; started = true; if (params.get("traffic") === "main" || !offscreenOK) trafficOnPage(); else trafficInWorker(); };
  whenIdle.push(go); setTimeout(go, 4000);
}

// ---------------------------------------------------------------- frame
let frameNo = 0, pending = false, last = performance.now();
function render() { mapDirty = true; if (!pending) { pending = true; requestAnimationFrame(frame); } }
// cars or aircraft moved: the map itself is unchanged
function renderOverlay() { if (!pending) { pending = true; requestAnimationFrame(frame); } }
let lost = false, pan = { x: 0, y: 0 }, prevView = null;
canvas.addEventListener("webglcontextlost", e => { e.preventDefault(); lost = true; });
canvas.addEventListener("webglcontextrestored", () => {   // every texture is gone: start the cache again
  lost = false; setupGL();
  for (const [, bmp] of uploads) bmp.close();
  uploads = []; cache.clear(); texBytes = 0; carTex = null; cars = null; lastSent = ""; mapTex = mapFbo = null; glcRestored(); gltRestored(); render();
});
// Where the camera is heading: a zoom or fit animation's end, or where a fling coasts to (its speed decays
// with a 250 ms time constant), and 0.6 s ahead of a pan.
function heading() {
  const out = [];
  if (anim) out.push([anim.ax !== undefined ? { s: anim.s, cx: anim.ax - (anim.sx - cw / 2) / anim.s, cy: anim.ay - (anim.sy - ch / 2) / anim.s }
    : { s: anim.s, cx: anim.cx, cy: anim.cy }, 3]);
  if (fling) out.push([{ s: v.s, cx: v.cx - fling.vx * 250 / v.s, cy: v.cy - fling.vy * 250 / v.s }, 3]);
  else if (Math.hypot(pan.x, pan.y) * v.s > 0.05) out.push([{ s: v.s, cx: v.cx + pan.x * 600, cy: v.cy + pan.y * 600 }, 5]);
  return out;
}
function frame(now) {
  pending = false; if (diag) diag.f++;
  if (lost) return;
  const dt = Math.min(100, now - last); last = now;
  if (anim) {
    const k = 1 - Math.exp(-dt / 90);
    v.s = Math.exp(Math.log(v.s) + (Math.log(anim.s) - Math.log(v.s)) * k);
    if (anim.ax !== undefined) { v.cx = anim.ax - (anim.sx - cw / 2) / v.s; v.cy = anim.ay - (anim.sy - ch / 2) / v.s; }
    else { v.cx += (anim.cx - v.cx) * k; v.cy += (anim.cy - v.cy) * k; }
    if (Math.abs(Math.log(v.s / anim.s)) < 1e-3 && (anim.ax !== undefined || Math.hypot(anim.cx - v.cx, anim.cy - v.cy) * v.s < 0.5)) anim = null;
  }
  if (fling) {
    v.cx -= (fling.vx * dt) / v.s; v.cy -= (fling.vy * dt) / v.s;
    const d = Math.exp(-dt / 250); fling.vx *= d; fling.vy *= d;
    if (Math.hypot(fling.vx, fling.vy) < 0.01) fling = null;
  }
  clampView();
  // pan velocity in drawing px per ms, smoothed; zooming resets it
  if (prevView && prevView.s === v.s && dt > 0) { const k = Math.min(1, dt / 120); pan.x += ((v.cx - prevView.cx) / dt - pan.x) * k; pan.y += ((v.cy - prevView.cy) / dt - pan.y) * k; }
  else pan = { x: 0, y: 0 };
  prevView = { cx: v.cx, cy: v.cy, s: v.s }; ahead = heading();
  frameNo++;
  tnow = now; fading = false;
  // uploads: at least 2 a frame, more while under ~6 ms (a decoded 512 px tile takes ~1 ms to upload)
  const t0 = performance.now();
  for (let i = 0; uploads.length && (i < 2 || performance.now() - t0 < 6); i++) {
    const [key, bmp, smooth] = uploads.shift(), c = cache.get(key);
    if (c) { c.tex = texture(bmp, smooth); c.bytes = bmp.width * bmp.height * 4; c.born = now; c.used = c.pre ? 0 : frameNo; texBytes += c.bytes; }
    bmp.close();
  }
  gl.viewport(0, 0, canvas.width, canvas.height);
  const vkey = `${v.cx},${v.cy},${v.s},${cw},${ch}`;
  if (mapTarget() || mapDirty || vkey !== mapKey || anim || fling) {   // the map, into its texture
    mapDirty = false; mapKey = vkey; GLT.dirty = true;
    const need = [];
    basemapOn = !cityTiles && !insideDrawing();
    background(cityTiles || basemapOn ? BG_BASEMAP : BG_DRAWING); gl.clear(gl.COLOR_BUFFER_BIT);
    if (!cityTiles && !basemapOn) for (const P of [basemap, ...frames]) if (P === basemap || P.layer === "below") wantBase(P, need, 8);   // ready for a zoom-out
    if (basemapOn) { drawPyramid(basemap, frameNo, need); for (const P of frames) if (P.layer === "below") drawPyramid(P, frameNo, need); }
    drawPyramid(drawing, frameNo, need);
    for (const P of frames) if (P.layer === "above") drawPyramid(P, frameNo, need);   // culled by its bounds
    // By priority (see want), each nearest the screen centre first: listed as drawn, the basemap's tiles queued
    // ahead of the drawing and left it black for seconds.
    wanted = unseen(need).sort((a, b) => a[8] - b[8] || a[3] - b[3]); request(); evict(frameNo);
  }
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);   // the map's texture to the screen (bottom-up rows: plain copy)
  if (!gltBlit()) {   // perf-energy gltilt v1: with the blur on, the kept blurs mixed by the masks
  gl.disable(gl.BLEND); gl.bindTexture(gl.TEXTURE_2D, mapTex);
  gl.uniform4f(uR, -1, -1, 1, 1); gl.uniform4f(uU, 1, 1, 0, 0); gl.uniform1f(uA, 1);
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }
  if (traffic?.enabled && cars) {
    if (cars.gl) glcDraw(cars, false, GLT.on);
    else {
      gl.enable(gl.BLEND);
      quad(carTex, cars.vx, cars.vy, cars.vx + cars.cw / cars.s, cars.vy + cars.ch / cars.s);
      gl.disable(gl.BLEND);
    }
    if (cars.seq && cars.seq !== ackedSeq) { ackedSeq = cars.seq; ackCars(cars.seq); }
  }
  if (GLT.on && planes?.enabled) gltPlanes(now); else   // perf-energy gltilt v1: blurred at the edges like the map
  planes?.frame(now);   // live aircraft (planes-v5/planes.js, loaded only while the Planes toggle is on)
  const key = `${v.cx},${v.cy},${v.s},${cw},${ch}`;
  if (key !== lastSent) { lastSent = key; movedAt = performance.now(); clearTimeout(bgTimer); bgTimer = setTimeout(render, BG_STILL + 20); sendView(); drawOverlays(); for (const fn of viewHandlers) fn(); }
  if (anim || fling || uploads.length || fading || Math.hypot(pan.x, pan.y) * v.s > 0.05) render();
  if (whenIdle.length && window.__tiles.idle) whenIdle.splice(0).forEach(f => f());
}

// ?glcmp (check scripts): the same car frame drawn the old way (bitmap) and the new way, over the cached map, read back.
// Returns car-pixel counts (differs from the map by > 8 in a channel), agreement, and side-by-side crops as PNG data.
if (params.has("glcmp")) window.__carsCompare = (crops = [], zoom = 2) => {
  const c = cars;
  if (!c || !c.gl || !carTex || !mapTex) return { error: "no car frame yet" };
  const W0 = canvas.width, H0 = canvas.height;
  const shot = mode => {
    gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, W0, H0); gl.disable(gl.BLEND); gl.bindTexture(gl.TEXTURE_2D, mapTex);
    gl.uniform4f(uR, -1, -1, 1, 1); gl.uniform4f(uU, 1, 1, 0, 0); gl.uniform1f(uA, 1); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    if (mode === "2d") { gl.enable(gl.BLEND); quad(carTex, c.vx, c.vy, c.vx + c.cw / c.s, c.vy + c.ch / c.s); gl.disable(gl.BLEND); }
    else if (mode !== "map") glcDraw(c, mode === "glnomask");
    const px = new Uint8Array(W0 * H0 * 4); gl.readPixels(0, 0, W0, H0, gl.RGBA, gl.UNSIGNED_BYTE, px); return px;
  };
  const M = shot("map"), A = shot("2d"), B = shot("gl"), N = shot("glnomask");
  const car = (X, i) => Math.max(Math.abs(X[i] - M[i]), Math.abs(X[i + 1] - M[i + 1]), Math.abs(X[i + 2] - M[i + 2])) > 8;
  const r = { a: 0, b: 0, both: 0, onlyA: 0, onlyB: 0, nomask: 0, hidA: 0, hidB: 0, hidBoth: 0, sad: 0, union: 0, max: 0,
    view: { frame: [c.vx, c.vy, c.s], now: [v.cx - cw / 2 / v.s, v.cy - ch / 2 / v.s, v.s] }, canvas: [W0, H0], cars: c.gl.n0 + c.gl.n1, masks: c.gl.mk.length / 4 };
  const G = 100 * dpr, gw = Math.ceil(W0 / G), grid = new Array(gw * Math.ceil(H0 / G)).fill(null).map(() => [0, 0]);   // 100 CSS px cells: [car px, hidden px]
  for (let i = 0; i < M.length; i += 4) {
    const a = car(A, i), b = car(B, i), n = car(N, i), p = i / 4, cell = grid[Math.floor((H0 - 1 - Math.floor(p / W0)) / G) * gw + Math.floor((p % W0) / G)];
    if (a || b) cell[0]++; if (n && !b) cell[1]++;
    r.a += a; r.b += b; r.both += a && b; r.onlyA += a && !b; r.onlyB += b && !a; r.nomask += n;
    if (n) { r.hidA += !a; r.hidB += !b; r.hidBoth += !a && !b; }
    if (a || b) { r.union++; const d = (Math.abs(A[i] - B[i]) + Math.abs(A[i + 1] - B[i + 1]) + Math.abs(A[i + 2] - B[i + 2])) / 3; r.sad += d; r.max = Math.max(r.max, d); }
  }
  r.meanAbsOnCars = +(r.sad / Math.max(1, r.union)).toFixed(2); delete r.sad; r.grid = { cols: gw, cell: 100, cells: grid };
  r.crops = crops.map(([x, y, w, h]) => {   // CSS px -> device px; rows of readPixels are bottom-up
    const X0 = Math.round(x * dpr), Y0 = Math.round(y * dpr), w2 = Math.round(w * dpr), h2 = Math.round(h * dpr);
    const cv = document.createElement("canvas"); cv.width = w2 * 3 * zoom + 2 * zoom; cv.height = h2 * zoom;
    const cx = cv.getContext("2d"); cx.imageSmoothingEnabled = false; cx.fillStyle = "#f0f"; cx.fillRect(0, 0, cv.width, cv.height);
    const id = new ImageData(w2, h2), put = (S, k, diff) => {
      for (let yy = 0; yy < h2; yy++) for (let xx = 0; xx < w2; xx++) {
        const i = ((H0 - 1 - (Y0 + yy)) * W0 + X0 + xx) * 4, o = (yy * w2 + xx) * 4;
        for (let ch2 = 0; ch2 < 3; ch2++) id.data[o + ch2] = diff ? Math.min(255, 4 * Math.abs(A[i + ch2] - B[i + ch2])) : S[i + ch2];
        id.data[o + 3] = 255;
      }
      const t = document.createElement("canvas"); t.width = w2; t.height = h2; t.getContext("2d").putImageData(id, 0, 0);
      cx.drawImage(t, k * (w2 * zoom + zoom), 0, w2 * zoom, h2 * zoom);
    };
    put(A, 0); put(B, 1); put(null, 2, true);
    return cv.toDataURL("image/png");
  });
  render();
  return r;
};
// a view in the URL (#x,y,s in drawing px, as borodutch's tabs link it) opens there
function fromHash() {
  const [x, y, s] = location.hash.slice(1).split(",").map(Number);
  if ([x, y, s].every(Number.isFinite) && s > 0) { anim = null; Object.assign(v, { cx: x, cy: y, s }); render(); return true; }
}
addEventListener("hashchange", fromHash);

// ---------------------------------------------------------------- input
const pts = new Map();
let lastMove = null, down = null, lastClick = null;
canvas.addEventListener("pointerdown", e => {
  canvas.setPointerCapture(e.pointerId); pts.set(e.pointerId, [e.clientX, e.clientY]); anim = fling = null; lastMove = null;
  down = pts.size === 1 ? { x: e.clientX, y: e.clientY, t: e.timeStamp } : null;
});
canvas.addEventListener("pointermove", e => {
  const p = pts.get(e.pointerId); if (!p) return;
  if (pts.size === 1) {
    const dx = e.clientX - p[0], dy = e.clientY - p[1];
    v.cx -= dx / v.s; v.cy -= dy / v.s;
    const dtm = Math.max(1, e.timeStamp - (lastMove?.t ?? e.timeStamp - 16));
    lastMove = { vx: dx / dtm, vy: dy / dtm, t: e.timeStamp };
  } else if (pts.size === 2) {   // pinch: zoom about the midpoint and follow it
    const [a, b] = [...pts.values()], o = a === p ? b : a;
    const m0 = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], d0 = Math.hypot(a[0] - b[0], a[1] - b[1]);
    const m1 = [(e.clientX + o[0]) / 2, (e.clientY + o[1]) / 2], d1 = Math.hypot(e.clientX - o[0], e.clientY - o[1]);
    const ax = v.cx + (m0[0] - cw / 2) / v.s, ay = v.cy + (m0[1] - ch / 2) / v.s;
    v.s = clampS(v.s * (d1 / Math.max(1, d0)));
    v.cx = ax - (m1[0] - cw / 2) / v.s; v.cy = ay - (m1[1] - ch / 2) / v.s;
  }
  p[0] = e.clientX; p[1] = e.clientY;
  render();
});
const up = e => {
  if (!pts.delete(e.pointerId)) return;
  if (!pts.size && lastMove && e.timeStamp - lastMove.t < 60 && Math.hypot(lastMove.vx, lastMove.vy) > 0.2) { fling = lastMove; render(); }
  lastMove = null;
  // a tap: picks a tile in the tile-edges view; two taps zoom in
  if (down && !pts.size && e.type === "pointerup" && Math.hypot(e.clientX - down.x, e.clientY - down.y) < 6 && e.timeStamp - down.t < 500) {
    if (lastClick && e.timeStamp - lastClick.t < 300 && Math.hypot(e.clientX - lastClick.x, e.clientY - lastClick.y) < 30) { zoomAt(2, e.clientX, e.clientY); lastClick = null; }
    else { lastClick = { x: e.clientX, y: e.clientY, t: e.timeStamp }; pick(e.clientX, e.clientY); }
  }
  down = null;
};
canvas.addEventListener("pointerup", up); canvas.addEventListener("pointercancel", up);
// Zoom follows how far the wheel or touchpad moved: a touchpad sends dozens of tiny events per
// gesture (a pinch arrives as ctrl + wheel), and a mouse notch (deltaY ~100) is ~1.28x.
canvas.addEventListener("wheel", e => {
  e.preventDefault();
  const px = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1;
  zoomAt(Math.min(2, Math.max(0.5, Math.exp(-e.deltaY * px * (e.ctrlKey ? 0.01 : 0.0025)))), e.clientX, e.clientY);
}, { passive: false });
// Safari on a Mac sends a touchpad pinch as gesture events; on iPhone a touch pinch also arrives
// as pointers, which already zoom, so gestures only count while no pointer is down
let gScale = 1;
addEventListener("gesturestart", e => { e.preventDefault(); gScale = 1; });
addEventListener("gesturechange", e => { e.preventDefault(); if (!pts.size) zoomAt(e.scale / gScale, e.clientX, e.clientY); gScale = e.scale; });
function pick(x, y) {
  if (pinAt(x, y)) { open(pin.url, "_blank", "noopener"); return; }
  if (!whoOn || !who) return;
  const px = v.cx + (x - cw / 2) / v.s, py = v.cy + (y - ch / 2) / v.s;
  const i = Math.floor(px / who.tile), j = Math.floor(py / who.tile);
  const t = who.tiles.find(t => t[0] === i && t[1] === j);
  $("whoTile").textContent = t ? `Tile ${i}, ${j}: ${who.models[t[2]].label}, ${who.models[t[2]].via}, ${t[3]}` : "Not drawn yet";
}

const toggle = (id, fn) => { const b = $(id); b.onclick = () => b.setAttribute("aria-pressed", String(fn())); };
toggle("about", () => !$("info").classList.toggle("min"));
if (features.traffic) toggle("trafficBtn", () => traffic ? traffic.setEnabled(!traffic.enabled) : true);
// Live aircraft (preview, planes-v5/): OFF by default and remembered on this device ("iso-planes"); ?planes=1 / ?planes=0 override it.
// Its module and data are fetched only once the toggle is on; with it off, nothing else runs (frame: a null check).
let planes = null, planesLoad = null;
function setPlanes(on) {
  if (planes) planes.setEnabled(on);
  else if (on && !planesLoad) planesLoad = features.planes.load()
    .then(m => m.start({ gl, canvas, v, render: renderOverlay, feed: features.planes.feed, occlusion: features.planes.occlusion, get cw() { return cw; }, get ch() { return ch; }, get dpr() { return dpr; },
      fly: (x, y, s) => { anim = { s: clampS(s ?? v.s), cx: x, cy: y }; fling = null; render(); } }))
    .then(p => { planes = p; if ($("planesBtn").getAttribute("aria-pressed") !== "true") p.setEnabled(false); render(); },
      e => { console.warn("planes:", e); planesLoad = null; $("planesBtn").setAttribute("aria-pressed", "false"); });
  return on;
}
if (features.planes) toggle("planesBtn", () => {
  const on = $("planesBtn").getAttribute("aria-pressed") !== "true";
  try { localStorage.setItem("iso-planes", on ? "on" : "off"); } catch {}
  return setPlanes(on);
});
addEventListener("keydown", e => { if (features.planes && !e.metaKey && !e.ctrlKey && !e.altKey && (e.key === "p" || e.key === "P")) $("planesBtn").click(); });
if (features.planes) { let on = params.get("planes");
  if (on === "1" || on === "0") on = on === "1"; else try { on = localStorage.getItem("iso-planes") === "on"; } catch { on = false; }
  if (on) { $("planesBtn").setAttribute("aria-pressed", "true"); let go = () => { go = () => {}; setPlanes($("planesBtn").getAttribute("aria-pressed") === "true"); }; whenIdle.push(() => go()); setTimeout(() => go(), 4000); } }
$("tiltBtn").setAttribute("aria-pressed", String(!$("tilt").hidden));
toggle("tiltBtn", () => {   // the miniature blur; the choice is remembered on this device
  const on = $("tilt").hidden; $("tilt").hidden = !on;
  try { localStorage.setItem("iso-tilt", on ? "on" : "off"); } catch {}
  return on;
});
if (features.provenance) toggle("gridBtn", () => {
  whoOn = !whoOn;
  $("who").hidden = !whoOn;
  $("whoTile").textContent = "";
  lastSent = ""; render();
  return whoOn;
});
$("fit").onclick = fitAll;
$("zoomIn").onclick = () => zoomAt(1.6);
$("zoomOut").onclick = () => zoomAt(1 / 1.6);
if ($("progress")) $("progress").onclick = fitRegion;
addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;   // browser shortcuts (new tab, reload, reset zoom)
  if (e.key === "0") fitAll();
  else if (e.key === "+" || e.key === "=") zoomAt(1.6);
  else if (e.key === "-" || e.key === "_") zoomAt(1 / 1.6);
  else if (e.key === "r" || e.key === "R") fitRegion();
  else if ((e.key === "n" || e.key === "N") && nextAreas.length) fitNext();
  else if (features.provenance && (e.key === "g" || e.key === "G")) $("gridBtn").click();
  else if (e.key === "i" || e.key === "I") $("about").click();
  else if (features.traffic && (e.key === "t" || e.key === "T")) $("trafficBtn").click();
  else if (e.key === "b" || e.key === "B") $("tiltBtn").click();
});
addEventListener("resize", resize);
if (phone) $("about").click();
resize(); if (!fromHash()) fitDrawing(true);

// Supporters' offices (2015 Main St: OSM building way 163658896, 3 storeys; placed on its roof like
// scripts/hotspots.py to_px). The pin only appears when someone asks for it from the panel, or with ?pin=<id>.

pinLogo.onload = () => { lastSent = ""; render(); };
const pinAt = (x, y) => pinHit && x >= pinHit[0] && x <= pinHit[2] && y >= pinHit[1] && y <= pinHit[3];
function showPin(id) {
  pin = PINS[id]; pinLogo.src = pin.logo;
  const w = phone ? 1400 : 2400;
  fitRect(pin.x - w / 2, pin.y - 0.4 * w, w, 0.8 * w);
  if (phone && !$("info").classList.contains("min")) $("about").click();
  lastSent = ""; render();
}
for (const b of document.querySelectorAll("[data-pin]")) b.onclick = () => showPin(b.dataset.pin);
canvas.addEventListener("pointermove", e => { if (!pts.size) canvas.style.cursor = pinAt(e.clientX, e.clientY) ? "pointer" : ""; });
if (PINS[params.get("pin")]) showPin(params.get("pin"));

// ---------------------------------------------------------------- panel data
// The fund (fund.json, updated by hand): what donations and sponsors raised and what running the map cost.
if ($("fundNote")) fetch("fund.json").then(r => r.json()).then(f => {
  const money = v => "CA$" + Math.round(v).toLocaleString("en");
  $("fundNote").innerHTML = `Donations only pay for running the map: GPU time, credits, hosting and the domain. So far: <b>${money(f.raised)}</b> raised · <b>${money(f.spent)}</b> spent.`;
}).catch(() => {});
// How much is drawn (scripts/coverage.py).
if ($("progress")) fetch("coverage.json").then(r => r.json()).then(c => {
  const pct = c.metro_pct < 1 ? c.metro_pct.toFixed(2) : c.metro_pct.toFixed(1);
  $("pct").textContent = `${pct}%`;
  document.querySelector("#progress .fill").style.width = `${c.metro_pct}%`;
  $("progress").hidden = false;
  $("progressNote").textContent = `${c.drawn_land_km2.toFixed(1)} of ${Math.round(c.metro_land_km2).toLocaleString("en")} km² of land · ${c.city_pct.toFixed(1)}% of the City of Vancouver.`;
}).catch(() => {});
// Metro Vancouver's outline (scripts/basemap.py, rings in drawing pixels); R zooms out to it.
if ($("progress")) fetch("region.json").then(r => r.json()).then(j => {
  rings = j.rings;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const r of rings) for (const [x, y] of r) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); }
  const px = (x1 - x0) * 0.04, py = (y1 - y0) * 0.06;    // breathing room around the outline
  regionRect = [x0 - px, y0 - py, x1 - x0 + 2 * px, y1 - y0 + 2 * py];
  lastSent = ""; render();
}).catch(() => {});
// Areas rendered and queued for drawing (next.json, rects in drawing pixels): a dashed blue outline
// with a faint tint and a label, so visitors can see what's coming. Only an outline: the renders
// themselves are Google's and are never published.
function fitNext() {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const { rect: [x, y, w, h] } of nextAreas) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x + w); y1 = Math.max(y1, y + h); }
  // the drawn map too, so the new area is seen next to what it continues
  x0 = Math.min(x0, 0); y0 = Math.min(y0, 0); x1 = Math.max(x1, W); y1 = Math.max(y1, H);
  const m = 0.04 * (x1 - x0);
  fitRect(x0 - m, y0 - m, x1 - x0 + 2 * m, y1 - y0 + 2 * m);
}
if ($("nextBtn")) fetch("next.json").then(r => r.json()).then(({ areas }) => {
  nextAreas = areas || [];
  if (!nextAreas.length) return;
  $("nextBtn").onclick = fitNext;
  $("nextNote").hidden = false;
  lastSent = ""; render();
}).catch(() => {});
// Which model drew each tile (scripts/provenance.py), for the tile-edges view.
if ($("whoList")) fetch("provenance.json").then(r => r.json()).then(p => {
  who = p;
  const list = $("whoList");
  for (const [k, m] of p.models.entries()) {
    const n = p.tiles.filter(t => t[2] === k).length;
    list.insertAdjacentHTML("beforeend", `<div class="row"><span class="sw" style="background:${m.color}"></span><span>${m.label}</span><span class="n">${n}</span><span class="via">${m.via}</span></div>`);
  }
}).catch(() => {});
// Expose the actual backend only after the renderer and its input controls have initialized.
document.documentElement.dataset.renderer = "isoworld-webgl2";
if (params.has("diag")) window.__camera = () => ({...v, cw, ch});
