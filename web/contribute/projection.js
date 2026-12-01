// The one camera, mirrored from isoworld/frame.py (SPEC.md, "Coordinates"). Keep the two in step:
// tests/projection.test.mjs checks this file against tests/projection_vectors.json, as the Python tests do.

export const MPP = 0.16666667;          // metres per pixel
export const TILE = 1024;               // px
const PITCH = 30 * Math.PI / 180;
const SIN_P = Math.sin(PITCH), COS_P = Math.cos(PITCH);
const A = 6378137.0, E2 = 6.69437999014e-3, R_MEAN = 6371000.0;
const RAD = Math.PI / 180;

function radii(lat0) {
  const s = Math.sin(lat0 * RAD);
  return [A * (1 - E2) / (1 - E2 * s * s) ** 1.5, A / Math.sqrt(1 - E2 * s * s)];   // meridional, prime vertical
}

/** East and north metres of (lat, lon) from the camera target, in its tangent plane. */
export function enu(lat0, lon0, lat, lon) {
  const [m, n] = radii(lat0);
  return [(lon - lon0) * RAD * n * Math.cos(lat0 * RAD), (lat - lat0) * RAD * m];
}

export function latlon(lat0, lon0, e, n_) {
  const [m, n] = radii(lat0);
  return [lat0 + n_ / m / RAD, lon0 + e / (n * Math.cos(lat0 * RAD)) / RAD];
}

/** How far the ellipsoid surface sits below the target's tangent plane at (e, n), in metres. */
export function drop(e, n) {
  return (e * e + n * n) / (2 * R_MEAN);
}

/** City pixel of a point at ellipsoidal height h (metres). */
export function toPx(lat0, lon0, lat, lon, h = 0) {
  const [e, n] = enu(lat0, lon0, lat, lon);
  const z = h - drop(e, n);
  return [e / MPP, -(n * SIN_P + z * COS_P) / MPP];
}

/** (lat, lon) of the point seen at city pixel (x, y) whose tangent-plane height is z. */
export function toGround(lat0, lon0, x, y, z) {
  const e = x * MPP;
  const n = (-y * MPP - z * COS_P) / SIN_P;
  return latlon(lat0, lon0, e, n);
}

// ---- helpers for the page (not in frame.py)

/** (lat, lon) seen at city pixel (x, y) on ground at ellipsoidal height h; the browser knows no heights, so h = 0.
 *  Iterates toGround because the tangent-plane height depends on where the point is (Earth's curvature). */
export function ground(lat0, lon0, x, y, h = 0) {
  let z = h, p;
  for (let i = 0; i < 4; i++) {
    p = toGround(lat0, lon0, x, y, z);
    const [e, n] = enu(lat0, lon0, p[0], p[1]);
    z = h - drop(e, n);
  }
  return p;
}

/** Ground corners (lat, lon) of a half-open tile rectangle, clockwise from the top-left. */
export function tileQuad(lat0, lon0, x0, y0, x1, y1) {
  return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]].map(([x, y]) => ground(lat0, lon0, x * TILE, y * TILE));
}

/** The smallest tile rectangle holding both points (lat, lon) at height 0. */
export function snap(lat0, lon0, a, b) {
  const [ax, ay] = toPx(lat0, lon0, a[0], a[1]);
  const [bx, by] = toPx(lat0, lon0, b[0], b[1]);
  const x0 = Math.floor(Math.min(ax, bx) / TILE) + 0, y0 = Math.floor(Math.min(ay, by) / TILE) + 0;   // + 0: no -0
  return [x0, y0, Math.max(x0 + 1, Math.ceil(Math.max(ax, bx) / TILE)), Math.max(y0 + 1, Math.ceil(Math.max(ay, by) / TILE))];
}

/** Separating-axis test for two convex quads of (lat, lon); touching edges do not overlap.
 *  Same rule as tools/registry.py quads_overlap. */
export function quadsOverlap(a, b) {
  const k = Math.cos((a[0][0] + b[0][0]) / 2 * RAD);
  a = a.map(([la, lo]) => [la, lo * k]);
  b = b.map(([la, lo]) => [la, lo * k]);
  for (const poly of [a, b]) {
    for (let i = 0; i < poly.length; i++) {
      const [px, py] = poly[i], [qx, qy] = poly[(i + 1) % poly.length];
      const nx = qy - py, ny = px - qx, eps = 1e-12 * (Math.abs(nx) + Math.abs(ny));
      const pa = a.map(([x, y]) => nx * x + ny * y), pb = b.map(([x, y]) => nx * x + ny * y);
      if (Math.max(...pa) <= Math.min(...pb) + eps || Math.max(...pb) <= Math.min(...pa) + eps) return false;
    }
  }
  return true;
}
