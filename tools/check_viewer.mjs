// Exercise a finished build served locally or from a preview URL.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";

const { chromium } = createRequire(new URL("../renderer/package.json", import.meta.url))("playwright");
const sha256 = value => createHash("sha256").update(value).digest("hex");
const digest = sha256(await readFile(new URL("../web/shared/viewer.js", import.meta.url)));
const camera = page => page.evaluate(() => window.__camera());

async function checkPrimary(page) {
  await page.waitForFunction(() => document.documentElement.dataset.renderer === "isoworld-webgl2"
    && window.__tiles?.textureMB > 0 && window.__tilt?.mapBlurs > 0);
  const script = await page.evaluate(() => [...document.scripts].map(s => s.textContent)
    .find(s => s.includes("// BEGIN shared Isoworld renderer ")));
  const [, hash, source] = script.match(/\/\/ BEGIN shared Isoworld renderer ([a-f0-9]{64})\n([\s\S]*?)\/\/ END shared Isoworld renderer/);
  assert.equal(hash, digest);
  assert.equal(sha256(source), digest);
  assert.ok(await page.evaluate(() => document.getElementById("map").getContext("webgl2") instanceof WebGL2RenderingContext));

  await page.locator("#tiltBtn").click();
  await page.waitForFunction(() => !window.__GLT.on && document.getElementById("tilt").hidden);
  await page.keyboard.press("b");
  await page.waitForFunction(() => window.__GLT.on);

  const start = await camera(page), x = 730, y = 402;
  const ground = c => [c.cx + (x - c.cw / 2) / c.s, c.cy + (y - c.ch / 2) / c.s];
  await page.mouse.move(x, y);
  await page.mouse.wheel(0, -180);
  await page.waitForFunction(s => window.__camera().s > s * 1.4, start.s);
  const zoomed = await camera(page);
  assert.ok(ground(start).every((coord, i) => Math.abs(coord - ground(zoomed)[i]) * zoomed.s < 1), "cursor zoom drift");
  await page.mouse.down();
  await page.mouse.move(x - 90, y - 20, { steps: 8 });
  await page.mouse.up();
  await page.waitForFunction(c => Math.abs(window.__camera().cx - c.cx) * c.s > 40, zoomed);
  assert.equal(await page.evaluate(() => window.__tiles.failures), 0);
  return [start.cx, start.cy, start.s].join(",");
}

async function checkPinch(page) {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => window.__tiles?.textureMB > 0 && window.__camera);
  const start = await camera(page);
  const session = await page.context().newCDPSession(page);
  const touch = (type, touchPoints) => session.send("Input.dispatchTouchEvent", { type, touchPoints });
  const fingers = gap => [{ x: 195-gap, y: 400, id: 1 }, { x: 195+gap, y: 400, id: 2 }];
  await touch("touchStart", fingers(45));
  for (const gap of [52, 62, 70, 78]) await touch("touchMove", fingers(gap));
  await touch("touchEnd", []);
  await page.waitForFunction(s => window.__camera().s > s * 1.5, start.s);
  const end = await camera(page);
  const yAtMidpoint = c => c.cy + (400 - c.ch / 2) / c.s;
  assert.ok(Math.abs(end.cx - start.cx) * end.s < 1, "horizontal pinch drift");
  assert.ok(Math.abs(yAtMidpoint(end) - yAtMidpoint(start)) * end.s < 1, "vertical pinch drift");
  assert.equal(await page.evaluate(() => window.__tiles.failures), 0);
}

const url = new URL(process.argv[2]);
url.search = "?diag=1&gltdbg=1&traffic=off&planes=0";
const browser = await chromium.launch({
  executablePath: process.env.ISOWORLD_CHROMIUM || undefined,
  args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
});
try {
  for (const fallback of [false, true]) {
    const page = await browser.newPage({ hasTouch: true, viewport: { width: 1100, height: 700 } });
    const errors = [];
    page.on("pageerror", error => {
      if (!fallback || error.message !== "WebGL 2 is not available") errors.push(error.message);
    });
    page.on("response", r => { if (r.status() >= 400) errors.push(r.status() + " " + r.url()); });
    if (fallback) await page.addInitScript(() => {
      const original = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function(type, ...args) {
        return type === "webgl2" ? null : original.call(this, type, ...args);
      };
    });
    await page.goto(url.href, { waitUntil: "domcontentloaded" });
    if (fallback) {
      await page.waitForURL(u => /\/classic(?:\.html)?$/.test(u.pathname) && u.search === url.search && u.hash === url.hash);
      await page.waitForFunction(() => window.OpenSeadragon?.getViewer("map")?.tileCache.numTilesLoaded() > 0);
    } else {
      url.hash = await checkPrimary(page);
      await checkPinch(page);
    }
    for (const name of ["World map", "Contribute a city"]) {
      assert.equal(await page.getByRole("link", { name, exact: true }).isVisible(), true, name);
    }
    assert.deepEqual(errors, []);
    await page.close();
  }
  console.log(JSON.stringify({ passed: true, url: url.origin + url.pathname, renderer: digest,
    webgl2: true, cursorZoom: true, drag: true, touchPinch: true, blur: true, fallback: true }));
} finally {
  await browser.close();
}
