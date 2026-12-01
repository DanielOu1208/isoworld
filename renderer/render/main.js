import * as THREE from 'three';
import { TilesRenderer } from '3d-tiles-renderer';
import { GoogleCloudAuthPlugin } from '3d-tiles-renderer/plugins';

const params = new URLSearchParams(location.search);
const KEY = params.get('key');
const LAT = +params.get('lat');
const LON = +params.get('lon');
const H = +(params.get('h') ?? 0);
const AZ = +(params.get('az') ?? 0);         // compass bearing the camera looks toward
const EL = +(params.get('el') ?? 30);        // degrees below horizontal
const MPP = +(params.get('mpp') ?? 0.25);    // metres of view per pixel
const W = +(params.get('w') ?? 2048);
const HGT = +(params.get('hgt') ?? 2048);
const ERR = +(params.get('err') ?? 4);
// A shot is done after STABLE settled frames in a row and at least MINFRAMES frames in all.
const MINFRAMES = +(params.get('minframes') ?? 300);
const STABLE = +(params.get('stable') ?? 90);
// How far back along the view the camera sits, and its far plane (metres). An orthographic view is the
// same from any distance, but ground more than about BACK / cos 30 deg south of the target falls behind
// the camera and is cut off: 5000 reaches only ~5.8 km south (41st Ave). Defaults keep old renders exact.
const BACK = +(params.get('back') ?? 5000);
const FAR = +(params.get('far') ?? 20000);
// A big map is many shots from this one camera: the frustum moves by whole pixels across a
// global GW x GH image, so neighbouring shots line up exactly.
const GW = +(params.get('gw') ?? W);
const GH = +(params.get('gh') ?? HGT);
let SX = +(params.get('sx') ?? 0);
let SY = +(params.get('sy') ?? 0);
// Where the target (camera centre) sits in the global image. Growing a map keeps the old
// target and moves it off-centre, so every old pixel renders exactly where it did before.
const CX = +(params.get('cx') ?? GW / 2);
const CY = +(params.get('cy') ?? GH / 2);

const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(1);
renderer.setSize(W, HGT);
renderer.setClearColor(0x9ec9e8);
document.body.appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.add(new THREE.AmbientLight(0xffffff, 3));

const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, FAR);
function setFrustum() {
  camera.left = (SX - CX) * MPP;
  camera.right = (SX + W - CX) * MPP;
  camera.top = (CY - SY) * MPP;
  camera.bottom = (CY - SY - HGT) * MPP;
  camera.updateProjectionMatrix();
}
setFrustum();

const tiles = new TilesRenderer();
tiles.registerPlugin(new GoogleCloudAuthPlugin({ apiToken: KEY, useRecommendedSettings: false }));
tiles.errorTarget = ERR;
tiles.lruCache.minSize = 6000;
tiles.lruCache.maxSize = 12000;
tiles.lruCache.maxBytesSize = 2.5e9;
tiles.lruCache.minBytesSize = 1.5e9;
scene.add(tiles.group);

// Put the target at the world origin in an east-north-up frame, so camera maths stays
// in small numbers instead of Earth-centred coordinates (float32 jitter otherwise).
const enu = new THREE.Matrix4();
tiles.ellipsoid.getEastNorthUpFrame(LAT * THREE.MathUtils.DEG2RAD, LON * THREE.MathUtils.DEG2RAD, H, enu);
tiles.group.matrix.copy(enu).invert();
tiles.group.matrixAutoUpdate = false;
tiles.group.updateMatrixWorld(true);

const az = THREE.MathUtils.degToRad(AZ), el = THREE.MathUtils.degToRad(EL);
const dir = new THREE.Vector3(Math.sin(az) * Math.cos(el), Math.cos(az) * Math.cos(el), -Math.sin(el));
camera.position.copy(dir).multiplyScalar(-BACK);
camera.up.set(0, 0, 1);
camera.lookAt(0, 0, 0);
camera.updateMatrixWorld(true);
camera.updateProjectionMatrix();

tiles.setCamera(camera);
tiles.setResolutionFromRenderer(camera, renderer);

let stable = 0, frames = 0, retries = 0;
window.__state = { done: false, progress: 0 };
window.__paused = false;
function loop() {
  if (window.__paused) { requestAnimationFrame(loop); return; }
  camera.updateMatrixWorld();
  tiles.update();
  renderer.render(scene, camera);
  frames++;
  const { queued, downloading, parsing, failed } = tiles.stats;
  const busy = queued + downloading + parsing;
  const settled = busy === 0 && !tiles.isLoading && tiles.visibleTiles.size > 0;
  // A failed tile leaves a hole (or a coarser tile) silently: ask for it again, up to 5 times.
  if (settled && failed > 0 && retries < 5 && stable > 30) {
    // resetFailedTiles can throw on tiles that were never initialised; a throw here would
    // stop the render loop for good, so count the attempt and carry on either way.
    try { tiles.resetFailedTiles(); } catch (e) { console.warn('resetFailedTiles', e.message); }
    retries++; stable = 0;
  }
  stable = settled ? stable + 1 : 0;
  window.__state = { done: stable > STABLE && frames > MINFRAMES && (failed === 0 || retries >= 5), progress: tiles.loadProgress, visible: tiles.visibleTiles.size, frames, busy, failed, retries };
  requestAnimationFrame(loop);
}
loop();
window.__capture = () => renderer.domElement.toDataURL('image/png');
window.__setShot = (sx, sy) => {
  SX = sx; SY = sy;
  setFrustum();
  stable = 0; frames = 0; retries = 0;
  window.__state = { done: false };
  window.__paused = false;
};

// Height pass: each pixel's height in the east-north-up frame, packed into R (coarse) and
// G (fine) as 16 bits over -100..900 m, about 1.5 cm per step.
const heightVersion = params.get('height_format') ?? '1';
if (!['1', '2'].includes(heightVersion)) throw new Error('Unsupported height format');
const bias = Number(params.get('height_code_bias_m'));
const span = Number(params.get('height_code_span_m'));
if (heightVersion === '2' && (!params.has('height_code_bias_m') || !Number.isFinite(bias) || !Number.isFinite(span) || span <= 0))
  throw new Error('Missing affine height encoding');
const uniforms = { heightBias: { value: bias }, heightSpan: { value: span } };
const packV2 = 'float v = clamp(floor((vZ + heightBias) * (65535.0 / heightSpan) + 0.5), 1.0, 65535.0);';
const heightMaterial = new THREE.ShaderMaterial({
  uniforms,
  vertexShader: `varying float vZ;
    void main() { vec4 w = modelMatrix * vec4(position, 1.0); vZ = w.z; gl_Position = projectionMatrix * viewMatrix * w; }`,
  fragmentShader: `uniform float heightBias; uniform float heightSpan; varying float vZ;
    void main() { ${heightVersion === '2' ? packV2 : 'float v = clamp((vZ + 100.0) / 1000.0, 0.0, 1.0) * 65535.0;'}
      float hi = floor(v / 256.0); float lo = v - hi * 256.0;
      gl_FragColor = vec4(hi / 255.0, lo / 255.0, 0.0, 1.0); }`,
  side: THREE.DoubleSide,
});
// A linear RGBA8 data attachment. Pixel centres have one depth-tested sample.
const targetOptions = { samples: 0, minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter,
  generateMipmaps: false, colorSpace: THREE.NoColorSpace, depthBuffer: true };
const dataTarget = heightVersion === '2' ? new THREE.WebGLRenderTarget(W, HGT, targetOptions) : null;
if (dataTarget) {
  heightMaterial.blending = THREE.NoBlending;
  heightMaterial.toneMapped = false;
}
function readData(target, material, bytes) {
  const prior = renderer.getRenderTarget();
  const background = renderer.getClearColor(new THREE.Color()).clone();
  const alpha = renderer.getClearAlpha();
  const override = scene.overrideMaterial;
  try {
    scene.overrideMaterial = material;
    renderer.setRenderTarget(target);
    renderer.setClearColor(0, 0);
    renderer.clear();
    renderer.render(scene, camera);
    renderer.readRenderTargetPixels(target, 0, 0, W, HGT, bytes);
    return bytes;
  } finally {
    renderer.setRenderTarget(prior);
    renderer.setClearColor(background, alpha);
    scene.overrideMaterial = override;
  }
}
function dataPNG() {
  const bytes = readData(dataTarget, heightMaterial, new Uint8Array(W * HGT * 4));
  if (params.has('verify_height_edges')) {
    // Independent floating-point surface attachment. B carries the *unpacked* quantized integer,
    // R is true ENU height, and G is coverage. No screenshots or colour decode in this oracle.
    const target = new THREE.WebGLRenderTarget(W, HGT, { ...targetOptions, type: THREE.FloatType });
    const material = heightMaterial.clone();
    material.fragmentShader = `uniform float heightBias; uniform float heightSpan; varying float vZ;
      void main() { ${packV2} gl_FragColor=vec4(vZ,1.0,v,1.0); }`;
    try {
      const samples = readData(target, material, new Float32Array(bytes.length));
      let bad = 0, edges = 0, badEdges = 0, missing = 0, endpoints = 0, min = Infinity, max = -Infinity;
      const edge = (a,b) => samples[a+1] !== samples[b+1] || Math.abs(samples[a]-samples[b]) > 2;
      for (let i = 0; i < bytes.length; i += 4) {
        const q = bytes[i]*256+bytes[i+1], valid = samples[i+1] === 1;
        const mismatch = q !== (valid ? samples[i+2] : 0) || bytes[i+2] !== 0;
        const atEdge = (i%(4*W) && edge(i,i-4)) || (i>=4*W && edge(i,i-4*W));
        if (atEdge) { edges++; if (mismatch) badEdges++; }
        if (mismatch) bad++;
        if (valid) { min=Math.min(min,samples[i]); max=Math.max(max,samples[i]); if(q===1||q===65535) endpoints++; }
        else missing++;
      }
      window.__heightProof = { bad, edges, badEdges, missing, endpoints, min, max, samples: W*HGT };
      if (bad || endpoints || !edges) throw new Error('height attachment comparison failed '+JSON.stringify(window.__heightProof));
    } finally { material.dispose(); target.dispose(); }
  }
  const canvas = document.createElement('canvas'); canvas.width=W; canvas.height=HGT;
  const ctx = canvas.getContext('2d'); const pixels = ctx.createImageData(W,HGT);
  for (let y=0; y<HGT; y++) {
    const row = bytes.subarray((HGT-1-y)*4*W,(HGT-y)*4*W);
    pixels.data.set(row,y*4*W);
  }
  for (let i=3;i<pixels.data.length;i+=4) pixels.data[i]=255;
  ctx.putImageData(pixels,0,0);
  return canvas.toDataURL('image/png');
}
window.__captureHeight = () => {
  if (dataTarget) return dataPNG();
  const clear = renderer.getClearColor(new THREE.Color()).getHex();
  scene.overrideMaterial = heightMaterial;
  renderer.setClearColor(0x000000);
  renderer.outputColorSpace = THREE.LinearSRGBColorSpace;
  renderer.render(scene, camera);
  const url = renderer.domElement.toDataURL('image/png');
  scene.overrideMaterial = null;
  renderer.setClearColor(clear);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  return url;
};
