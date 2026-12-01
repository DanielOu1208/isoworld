// node --test tests/projection.test.mjs : web/contribute/projection.js against the shared vectors.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { toPx, toGround, ground, snap, tileQuad, quadsOverlap, MPP, TILE } from "../web/contribute/projection.js";

const vectors = JSON.parse(readFileSync(new URL("./projection_vectors.json", import.meta.url)));

test("toPx matches every vector to a millipixel", () => {
  for (const v of vectors) {
    const [x, y] = toPx(v.lat0, v.lon0, v.lat, v.lon, v.h);
    assert.ok(Math.abs(x - v.x) < 1e-3 && Math.abs(y - v.y) < 1e-3, `${JSON.stringify(v)} gave ${x}, ${y}`);
  }
});

test("toGround inverts toPx given the tangent-plane height", () => {
  for (const v of vectors) {
    const [x, y] = toPx(v.lat0, v.lon0, v.lat, v.lon, v.h);
    const [lat, lon] = ground(v.lat0, v.lon0, x, y, v.h);
    assert.ok(Math.abs(lat - v.lat) < 1e-9 && Math.abs(lon - v.lon) < 1e-9);
  }
  assert.deepEqual(toGround(10, 20, 0, 0, 0), [10, 20]);
});

test("a tile is about 171 m by 341 m on flat ground", () => {
  const [lat0, lon0] = [41.387, 2.17];
  const q = tileQuad(lat0, lon0, 0, 0, 1, 1);
  const m = 111320;
  const ew = (q[1][1] - q[0][1]) * m * Math.cos(lat0 * Math.PI / 180), ns = (q[0][0] - q[3][0]) * 111000;
  assert.ok(Math.abs(ew - TILE * MPP) < 1, `east-west ${ew}`);
  assert.ok(Math.abs(ns - 341.3) < 2, `north-south ${ns}`);
});

test("snap covers both points and the rectangle quads overlap test", () => {
  const [lat0, lon0] = [41.387, 2.17];
  assert.deepEqual(snap(lat0, lon0, [41.387, 2.17], [41.387, 2.17]).map(v => v + 0), [0, 0, 1, 1]);
  const a = tileQuad(lat0, lon0, 0, 0, 10, 10), b = tileQuad(lat0, lon0, 10, 0, 20, 10), c = tileQuad(lat0, lon0, 5, 5, 15, 15);
  assert.equal(quadsOverlap(a, b), false);    // shared edge only
  assert.equal(quadsOverlap(a, c), true);
});
