// The contribute page: pick a rectangle of tiles, see what it costs, open the claim, copy the agent text.
// No tracking. External requests: Leaflet (cdnjs), OpenStreetMap tiles, Nominatim on search, the registry.
import { REPO, REGISTRY_URL, DONATE_URL } from "./config.js";
import { toPx, ground, tileQuad, snap, quadsOverlap, TILE, MPP } from "./projection.js";

const SECONDS_PER_TILE = 38;          // 16 GB RTX 5070 Ti, measured
const DOLLARS_PER_TILE = 0.01;        // rented RTX 4090
const TILE_KM2 = (TILE * MPP / 1000) * (TILE * MPP / 1000 / Math.sin(Math.PI / 6));
const MAX_TILES = 10000, MAX_SIDE = 200, MAX_OFFSET = 300, MAX_NORTH = 45, MAX_SOUTH = 95;     // as in tools/registry.py
const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const COLOURS = { mine: "#ffb547", claimed: "#ff8f8f", "pilot-approved": "#c9a6ff", published: "#7fe0a0" };

const $ = (id) => document.getElementById(id);
const fields = ["city", "name", "area", "gpu", "x0", "y0", "x1", "y1"].reduce((o, k) => (o[k] = $(k), o), {});
$("donate").href = DONATE_URL;

// ---------------------------------------------------------------- map

const map = L.map("map", { zoomControl: false, worldCopyJump: true }).setView([30, 10], 3);
L.control.zoom({ position: "topright" }).addTo(map);
const wide = matchMedia("(min-width: 701px)");
const fit = (bounds, opts = {}) => map.fitBounds(bounds, { paddingTopLeft: [wide.matches ? 410 : 10, 10], paddingBottomRight: [10, 10], ...opts });
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
}).addTo(map);
const canvas = L.canvas({ padding: 0.3 });
const gridLayer = L.layerGroup().addTo(map);
const claimsLayer = L.layerGroup().addTo(map);
const mineLayer = L.layerGroup().addTo(map);

const state = {
  cities: [],          // from the registry
  city: null,          // the chosen registry city, or null for a new one
  camera: null,        // [lat, lon]
  cameraAuto: true,    // new city: the camera follows the rectangle until the contributor moves it
  corners: null,       // the two dragged corners, [lat, lon] each
  rect: null,          // [x0, y0, x1, y1] in tiles
};
let cameraMarker = null;

// ---------------------------------------------------------------- registry

async function loadRegistry() {
  let url = REGISTRY_URL;
  const override = new URLSearchParams(location.search).get("registry");     // local testing: same-origin paths only
  if (override) {
    const u = new URL(override, location.href);
    if (u.origin === location.origin) url = u.href;
  }
  try {
    const r = await fetch(url, { cache: "no-cache" });
    if (!r.ok) throw new Error(r.status);
    const index = await r.json();
    if (index.schema !== 1 || !Array.isArray(index.cities)) throw new Error("schema");
    state.cities = index.cities;
    const n = state.cities.reduce((s, c) => s + c.areas.length, 0);
    $("registryNote").textContent = state.cities.length
      ? `${state.cities.length} ${state.cities.length === 1 ? "city" : "cities"} and ${n} ${n === 1 ? "area" : "areas"} claimed so far.`
      : "No areas claimed yet. Yours could be the first.";
  } catch {
    $("registryNote").textContent = "Could not load the claimed areas. Check the open claims on GitHub before you claim.";
    $("registryNote").classList.add("warn");
  }
  for (const c of [...state.cities].sort((a, b) => a.name.localeCompare(b.name))) {
    const o = document.createElement("option");
    o.value = c.city;
    o.textContent = c.name;
    $("citySel").append(o);
  }
  drawClaims();
}

function drawClaims() {
  claimsLayer.clearLayers();
  for (const c of state.cities) {
    const [lat0, lon0] = c.camera;
    L.circleMarker(c.camera, { radius: 4, color: "#fff", weight: 1.5, fillColor: "#0e1620", fillOpacity: 1 })
      .bindTooltip(text(`${c.name}: camera target`)).on("click", () => chooseCity(c.city)).addTo(claimsLayer);
    for (const a of c.areas) {
      const colour = COLOURS[a.state] || COLOURS.claimed;
      L.polygon(tileQuad(lat0, lon0, ...a.tiles), { color: colour, weight: 1.5, fillOpacity: 0.18 })
        .bindTooltip(text(`${c.name} / ${a.area}: ${a.state.replace("-", " ")} (#${a.issue}, ${a.contributor})`))
        .on("click", () => chooseCity(c.city)).addTo(claimsLayer);
    }
  }
}

function text(s) {           // tooltips from registry data go in as text, never HTML
  const el = document.createElement("span");
  el.textContent = s;
  return el;
}

// ---------------------------------------------------------------- choosing a city and a camera

$("citySel").addEventListener("change", (e) => chooseCity(e.target.value));

function chooseCity(slug) {
  state.city = state.cities.find((c) => c.city === slug) || null;
  $("citySel").value = state.city ? state.city.city : "";
  fields.city.readOnly = fields.name.readOnly = !!state.city;
  if (state.city) {
    state.camera = state.city.camera;
    fields.city.value = state.city.city;
    fields.name.value = state.city.name;
    const pts = state.city.areas.flatMap((a) => tileQuad(...state.city.camera, ...a.tiles));
    if (pts.length) fit(L.latLngBounds(pts).pad(0.4));
    else map.setView(state.camera, 13);
  } else {
    state.cameraAuto = true;
    state.camera = null;
    if (state.corners) state.camera = centre(state.corners);
    for (const k of ["city", "name"]) fields[k].value = fields[k].dataset.mine || "";
  }
  resnap();
}

function centre([a, b]) {
  return [round4((a[0] + b[0]) / 2), round4((a[1] + b[1]) / 2)];
}
const round4 = (v) => Math.round(v * 1e4) / 1e4;

function fmtDeg(v) {         // as registry.py writes it: at least 4 decimals
  const s = String(v);
  const d = s.includes(".") ? s.split(".")[1].length : 0;
  return d >= 4 ? s : v.toFixed(4);
}

function placeCameraMarker() {
  if (cameraMarker) cameraMarker.remove();
  cameraMarker = null;
  if (!state.camera) return;
  const fixed = !!state.city;
  cameraMarker = L.marker(state.camera, {
    draggable: !fixed, keyboard: !fixed, title: fixed ? "The city's camera target (fixed)" : "Camera target: drag to move",
    icon: L.divIcon({ className: "", html: `<div class="camera-pin${fixed ? " fixed" : ""}"></div>`, iconSize: [0, 0] }),
  }).addTo(map);
  cameraMarker.on("dragend", () => {
    const p = cameraMarker.getLatLng();
    state.camera = [round4(p.lat), round4(p.lng)];
    state.cameraAuto = false;
    resnap();
  });
}

function cameraLine() {
  const el = $("cameraLine");
  el.replaceChildren();
  if (!state.camera) {
    el.textContent = "The camera target is set by your first rectangle.";
    return;
  }
  const where = `${fmtDeg(state.camera[0])}, ${fmtDeg(state.camera[1])}`;
  if (state.city) {
    el.textContent = `Camera target ${where}: fixed for ${state.city.name}, shared by all its areas.`;
    return;
  }
  el.append(`Camera target ${where}. It is set once for a new city and shared by every later area. Drag the marker to move it`);
  if (!state.cameraAuto) {
    el.append(", or ");
    const b = document.createElement("button");
    b.className = "link";
    b.textContent = "centre it on the rectangle";
    b.onclick = () => { state.cameraAuto = true; state.camera = centre(state.corners); resnap(); };
    el.append(b);
  }
  el.append(".");
}

function nearbyCity() {
  const el = $("nearby");
  el.hidden = true;
  if (state.city || !state.camera) return;
  const near = state.cities.find((c) => Math.hypot(...enuKm(c.camera, state.camera)) < 40);
  if (!near) return;
  el.replaceChildren(`${near.name} is already on the map nearby. If your area belongs to it, `);
  const b = document.createElement("button");
  b.className = "link";
  b.textContent = `use ${near.name}'s camera`;
  b.onclick = () => chooseCity(near.city);
  el.append(b, " so the tiles line up.");
  el.hidden = false;
}

function enuKm(a, b) {
  const [x, y] = toPx(a[0], a[1], b[0], b[1]);
  return [x * MPP / 1000, y * MPP / 1000 / Math.sin(Math.PI / 6)];
}

// ---------------------------------------------------------------- dragging a rectangle

let dragFrom = null;
$("drawBtn").addEventListener("click", () => setDrawing($("drawBtn").getAttribute("aria-pressed") !== "true"));

function setDrawing(on) {
  $("drawBtn").setAttribute("aria-pressed", String(on));
  $("map").classList.toggle("drawing", on);
  if (on) map.dragging.disable(); else map.dragging.enable();
  if (on && !wide.matches) $("map").scrollIntoView({ behavior: "smooth", block: "start" });
}

const box = map.getContainer();
box.addEventListener("pointerdown", (e) => {
  if (!$("map").classList.contains("drawing") || e.button !== 0) return;
  if (e.target.closest(".leaflet-control")) return;
  e.preventDefault();
  e.stopPropagation();
  box.setPointerCapture(e.pointerId);
  const p = map.mouseEventToLatLng(e);
  dragFrom = [p.lat, p.lng];
}, true);
box.addEventListener("pointermove", (e) => {
  if (!dragFrom) return;
  const p = map.mouseEventToLatLng(e);
  setCorners([dragFrom, [p.lat, p.lng]]);
});
box.addEventListener("pointerup", (e) => {
  if (!dragFrom) return;
  const p = map.mouseEventToLatLng(e);
  setCorners([dragFrom, [p.lat, p.lng]]);
  dragFrom = null;
  setDrawing(false);
});

function setCorners(corners) {
  state.corners = corners;
  if (!state.city && state.cameraAuto) state.camera = centre(corners);
  resnap();
}

// typed tile numbers: keep them, and remember a point inside each corner tile for later camera moves
for (const k of ["x0", "y0", "x1", "y1"]) fields[k].addEventListener("change", () => {
  const r = ["x0", "y0", "x1", "y1"].map((k) => Math.round(Number(fields[k].value)));
  if (!state.camera || r.some((v) => !Number.isFinite(v)) || r[2] <= r[0] || r[3] <= r[1]) return render();
  state.corners = [ground(...state.camera, (r[0] + 0.01) * TILE, (r[1] + 0.01) * TILE), ground(...state.camera, (r[2] - 0.01) * TILE, (r[3] - 0.01) * TILE)];
  state.rect = r;
  render();
});

function resnap() {
  state.rect = state.corners && state.camera ? snap(...state.camera, ...state.corners) : null;
  render();
}

// ---------------------------------------------------------------- what the rectangle means

function problems() {
  const out = [];
  const [x0, y0, x1, y1] = state.rect;
  const n = (x1 - x0) * (y1 - y0);
  if (n > MAX_TILES) out.push(`${n.toLocaleString()} tiles is over the limit of ${MAX_TILES.toLocaleString()}.`);
  if (x1 - x0 > MAX_SIDE || y1 - y0 > MAX_SIDE) out.push(`A side is longer than ${MAX_SIDE} tiles.`);
  if (Math.abs(state.rect[0]) > MAX_OFFSET || Math.abs(state.rect[2]) > MAX_OFFSET || state.rect[1] < -MAX_NORTH || state.rect[3] > MAX_SOUTH)
    out.push(`The rectangle must lie within ${MAX_OFFSET} tiles east or west, ${MAX_NORTH} north and ${MAX_SOUTH} south of the camera target.`);
  if (x1 - x0 < 3 || y1 - y0 < 3) out.push("Make it at least 3 by 3 tiles, the size of one pilot block.");
  const mine = tileQuad(...state.camera, ...state.rect), hits = [];
  for (const c of state.cities) for (const a of c.areas) {
    const hit = state.city && c.city === state.city.city
      ? x0 < a.tiles[2] && a.tiles[0] < x1 && y0 < a.tiles[3] && a.tiles[1] < y1
      : quadsOverlap(mine, tileQuad(...c.camera, ...a.tiles));
    if (hit) hits.push(`${c.name} / ${a.area} (${a.state.replace("-", " ")})`);
  }
  if (hits.length) out.push(`It overlaps ${hits.join(" and ")}. Pick another place.`);
  for (const k of ["city", "area"]) {
    const v = fields[k].value.trim();
    if (v && (!SLUG.test(v) || v.length > 40)) out.push(`The ${k} slug may use lowercase letters, digits and single hyphens.`);
  }
  if (state.city && state.city.areas.some((a) => a.area === fields.area.value.trim())) out.push(`${state.city.name} already has an area called "${fields.area.value.trim()}".`);
  if (!state.city && state.cities.some((c) => c.city === fields.city.value.trim())) out.push(`The slug "${fields.city.value.trim()}" is taken: choose that city in the list above, or another slug.`);
  return out;
}

function duration(s) {
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return h >= 48 ? `about ${Math.round(s / 86400 * 10) / 10} days` : h ? `about ${h} h ${String(m).padStart(2, "0")} min` : `about ${Math.max(1, m)} min`;
}

function render() {
  mineLayer.clearLayers();
  placeCameraMarker();
  cameraLine();
  nearbyCity();
  drawGrid();
  $("selection").hidden = !state.rect;
  if (!state.rect) return updateAgentText();
  const [x0, y0, x1, y1] = state.rect;
  const cam = state.camera;
  ["x0", "y0", "x1", "y1"].forEach((k, i) => { fields[k].value = state.rect[i]; });

  const n = (x1 - x0) * (y1 - y0);
  L.polygon(tileQuad(...cam, ...state.rect), { color: COLOURS.mine, weight: 2, fillOpacity: 0.12, interactive: false }).addTo(mineLayer);
  if (n <= 2500) {                // the tile grid inside the rectangle
    for (let x = x0 + 1; x < x1; x++) L.polyline([ground(...cam, x * TILE, y0 * TILE), ground(...cam, x * TILE, y1 * TILE)], { renderer: canvas, color: COLOURS.mine, weight: 0.7, opacity: 0.6, interactive: false }).addTo(mineLayer);
    for (let y = y0 + 1; y < y1; y++) L.polyline([ground(...cam, x0 * TILE, y * TILE), ground(...cam, x1 * TILE, y * TILE)], { renderer: canvas, color: COLOURS.mine, weight: 0.7, opacity: 0.6, interactive: false }).addTo(mineLayer);
  }

  $("sTiles").textContent = `${n.toLocaleString()} (${x1 - x0} × ${y1 - y0})`;
  $("sArea").textContent = `${(n * TILE_KM2).toLocaleString(undefined, { maximumFractionDigits: n * TILE_KM2 < 10 ? 2 : 1 })} km²`;
  $("sTime").textContent = `${duration(n * SECONDS_PER_TILE)} on an RTX 5070 Ti`;
  $("sCost").textContent = `about $${(n * DOLLARS_PER_TILE).toFixed(2)} on an RTX 4090`;
  $("sGoogle").textContent = "within Google's free 1,000 a month (a 5,731-tile area used 37)";

  const size = $("sizeNote");
  size.className = "note";
  if (n < 100) size.textContent = "Small. A first area of 100 to 500 tiles shows more of the city.";
  else if (n <= 500) { size.textContent = "A good size for a first area."; size.classList.add("ok"); }
  else if (n <= 3000) size.textContent = "Large for a first area. 100 to 500 tiles is a good start; you can claim the rest later.";
  else { size.textContent = "Over 3,000 tiles: a long draw. Claim a smaller area first and the rest later."; size.classList.add("warn"); }

  const p = problems();
  $("problem").hidden = !p.length;
  $("problem").textContent = p.join(" ");
  $("claimBtn").disabled = p.length > 0;
  updateAgentText();
}

// ---------------------------------------------------------------- the claim and the agent text

for (const k of ["city", "name", "area", "gpu"]) fields[k].addEventListener("input", () => {
  if (!state.city && (k === "city" || k === "name")) fields[k].dataset.mine = fields[k].value;
  if (state.rect) render(); else updateAgentText();
});

$("claimBtn").addEventListener("click", () => {
  const missing = ["city", "name", "area"].filter((k) => !fields[k].value.trim());
  if (missing.length) {
    $("problem").hidden = false;
    $("problem").textContent = `Fill in the ${missing.join(", ")} first.`;
    fields[missing[0]].focus();
    return;
  }
  const v = (k) => fields[k].value.trim();
  const q = new URLSearchParams({
    template: "claim.yml", title: `Claim: ${v("name")} / ${v("area")}`,
    city: v("city"), name: v("name"), area: v("area"), lat: fmtDeg(state.camera[0]), lon: fmtDeg(state.camera[1]),
    x0: state.rect[0], y0: state.rect[1], x1: state.rect[2], y1: state.rect[3], gpu: v("gpu"),
  });
  window.open(`https://github.com/${REPO}/issues/new?${q}`, "_blank", "noopener");
});

function updateAgentText() {
  const city = fields.city.value.trim() || "<city>", area = fields.area.value.trim() || "<area>";
  $("agentText").textContent = [
    "Help me draw part of a city for isoworld.xyz.",
    "",
    `Repository: https://github.com/${REPO}`,
    `My area: cities/${city}/${area}.toml (it appears in the repository once my claim is approved)`,
    "",
    "Clone the repository, read AGENTS.md and follow it.",
    "",
    "One hard rule: if a check fails, stop and report it in my claim issue. Never edit the pipeline to get past a check.",
    "",
    "Only I supply my Google Map Tiles API key, my GitHub login, and approval for any spending. Ask me for them when you need them.",
  ].join("\n");
}

$("copyBtn").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("agentText").textContent);
    $("copied").textContent = "Copied.";
  } catch {
    getSelection().selectAllChildren($("agentText"));
    $("copied").textContent = "Selected: press Ctrl+C or ⌘C.";
  }
  setTimeout(() => { $("copied").textContent = ""; }, 2500);
});

// ---------------------------------------------------------------- place search (Nominatim: on submit only, at most once a second)

let lastSearch = 0;
$("search").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("q").value.trim();
  if (!q || Date.now() - lastSearch < 1100) return;
  lastSearch = Date.now();
  $("go").disabled = true;
  setTimeout(() => { $("go").disabled = false; }, 1100);
  const out = $("results");
  out.replaceChildren(text("Searching…"));
  try {
    const r = await fetch("https://nominatim.openstreetmap.org/search?" + new URLSearchParams({ q, format: "jsonv2", limit: "5" }));
    const found = await r.json();
    out.replaceChildren(...(found.length ? found.map(resultButton) : [text("Nothing found.")]));
  } catch {
    out.replaceChildren(text("Search failed. Pan the map instead."));
  }
});

function resultButton(f) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = f.display_name;
  b.onclick = () => {
    const [s, n, w, e] = f.boundingbox.map(Number);
    fit([[s, w], [n, e]], { maxZoom: 14 });
    $("results").replaceChildren();
    if (!state.city && !fields.name.value && f.name) {
      fields.name.value = fields.name.dataset.mine = f.name;
      fields.city.value = fields.city.dataset.mine = slugify(f.name);
    }
    updateAgentText();
  };
  return b;
}

function slugify(s) {
  return s.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40);
}

// ---------------------------------------------------------------- the city's tile grid when zoomed in

function drawGrid() {
  gridLayer.clearLayers();
  if (!state.camera || map.getZoom() < 14) return;
  const b = map.getBounds(), cam = state.camera;
  const px = [b.getNorthWest(), b.getNorthEast(), b.getSouthWest(), b.getSouthEast()].map((p) => toPx(...cam, p.lat, p.lng));
  const tx0 = Math.floor(Math.min(...px.map((p) => p[0])) / TILE), tx1 = Math.ceil(Math.max(...px.map((p) => p[0])) / TILE);
  const ty0 = Math.floor(Math.min(...px.map((p) => p[1])) / TILE), ty1 = Math.ceil(Math.max(...px.map((p) => p[1])) / TILE);
  if (tx1 - tx0 > 120 || ty1 - ty0 > 120) return;
  const style = { renderer: canvas, color: "#0e1620", weight: 0.6, opacity: 0.35, interactive: false };
  for (let x = tx0; x <= tx1; x++) L.polyline([ground(...cam, x * TILE, ty0 * TILE), ground(...cam, x * TILE, ty1 * TILE)], style).addTo(gridLayer);
  for (let y = ty0; y <= ty1; y++) L.polyline([ground(...cam, tx0 * TILE, y * TILE), ground(...cam, tx1 * TILE, y * TILE)], style).addTo(gridLayer);
}
map.on("moveend", drawGrid);

loadRegistry();
updateAgentText();
