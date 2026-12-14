// The contribute page: find a city, drag a rectangle of tiles, see what it costs, open the claim, copy the agent text.
// No tracking. External requests: Leaflet (cdnjs), OpenStreetMap tiles, the registry, and Nominatim only when the
// contributor asks for a full search. Typing is matched against places.json, a city list served with the page
// (tools/build_places.py): Nominatim's policy forbids search-as-you-type, and no keystroke leaves the browser.
import { REPO, REGISTRY_URL, DONATE_URL } from "./config.js";
import { toPx, ground, tileQuad, snap, quadsOverlap, TILE, MPP } from "./projection.js";

const SECONDS_PER_TILE = 50;          // 16 GB RTX 5070 Ti: whole-area draw of Barcelona port, Dec 2, 2026 (46 s in full blocks, 54 s over all 77 tiles)
const DOLLARS_PER_TILE = 0.01;        // rented RTX 4090
const TILE_KM2 = (TILE * MPP / 1000) * (TILE * MPP / 1000 / Math.sin(Math.PI / 6));
const MIN_TILES = 50, MIN_PUBLISH_TILES = 200, MAX_TILES = 2500, MAX_SIDE = 200, MAX_OFFSET = 300, MAX_NORTH = 45, MAX_SOUTH = 95;     // as in tools/registry.py
const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const still = matchMedia("(prefers-reduced-motion: reduce)");
const COLOURS = { mine: "#ffb547", claimed: "#ff8f8f", "pilot-approved": "#c9a6ff", published: "#7fe0a0" };

const $ = (id) => document.getElementById(id);
const fields = ["city", "name", "area", "gpu", "x0", "y0", "x1", "y1"].reduce((o, k) => (o[k] = $(k), o), {});
$("donate").href = DONATE_URL;

// ---------------------------------------------------------------- map

const map = L.map("map", { zoomControl: false, worldCopyJump: true }).setView([30, 10], 3);
L.control.zoom({ position: "topright" }).addTo(map);
const wide = matchMedia("(min-width: 761px)");
const fit = (bounds, opts = {}) => map.flyToBounds(bounds, {       // keeps the place clear of the panel
  paddingTopLeft: [wide.matches ? Math.round($("head").getBoundingClientRect().right) + 24 : 16, 24], paddingBottomRight: [24, 24],
  duration: still.matches ? 0 : 1.3, ...opts });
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
    state.cities = index.cities.sort((a, b) => a.name.localeCompare(b.name));
  } catch {
    $("known").replaceChildren("Could not load the claimed areas. Check the open claims on GitHub before you claim.");
    $("known").classList.add("warn");
    $("known").hidden = false;
  }
  knownCities();
  drawClaims();
  restoreClaim();
}

function knownCities() {          // the cities already on the map, one tap away
  if (!state.cities.length) return;
  const more = state.cities.length - 6;
  $("known").replaceChildren("On the map", ...state.cities.slice(0, 6).map((c) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = c.name;
    b.setAttribute("aria-pressed", String(state.city === c));
    b.onclick = () => { chooseCity(state.city === c ? "" : c.city); q.value = state.city ? c.name : ""; paintMenu(); };
    return b;
  }), more > 0 ? `and ${more} more` : "");
  $("known").hidden = false;
}

function drawClaims() {
  claimsLayer.clearLayers();
  for (const c of state.cities) {
    const [lat0, lon0] = c.camera;
    L.circleMarker(c.camera, { radius: 4, color: "#fff", weight: 1.5, fillColor: "#0e1620", fillOpacity: 1 })
      .bindTooltip(text(`${c.name}: camera target`)).on("click", () => chooseCity(c.city)).addTo(claimsLayer);
    if (c.drawn) {                 // ground drawn before this registry: one shape, without borders between its rectangles
      L.polygon(c.drawn.map((r) => [tileQuad(lat0, lon0, ...r)]), { renderer: canvas, stroke: false, fillColor: "#2fbf6b", fillOpacity: 0.6 })
        .bindTooltip(text(`${c.name}: already drawn`), { sticky: true }).on("click", () => chooseCity(c.city)).addTo(claimsLayer);
    }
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

function chooseCity(slug) {
  state.city = state.cities.find((c) => c.city === slug) || null;
  knownCities();
  fields.city.readOnly = fields.name.readOnly = !!state.city;
  if (state.city) {
    state.camera = state.city.camera;
    dropFarRect(state.camera);
    fields.city.value = state.city.city;
    fields.name.value = state.city.name;
    const pts = [...state.city.areas.map((a) => a.tiles), ...(state.city.drawn || [])].flatMap((r) => tileQuad(...state.city.camera, ...r));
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
    return;
  }
  const where = `${fmtDeg(state.camera[0])}, ${fmtDeg(state.camera[1])}`;
  if (state.city) {
    el.textContent = `Camera target ${where}, fixed for ${state.city.name}.`;
    return;
  }
  el.append(`Camera target ${where}, shared by every later area of the city. Drag the pin to move it`);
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
  const el = $("nearby"), note = $("cityNote");
  el.hidden = true;
  note.hidden = !state.city;
  if (state.city) note.textContent = `${state.city.name} is already on the map. Your area joins it and shares its camera.`;
  if (state.city || !state.camera) return;
  const near = state.cities.find((c) => Math.hypot(...enuKm(c.camera, state.camera)) < 40);
  if (!near) return;
  el.replaceChildren(`${near.name} is on the map nearby. If your area belongs to it, `);
  const b = document.createElement("button");
  b.className = "link";
  b.textContent = `join ${near.name}`;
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
  $("drawBanner").hidden = !on;
  drawLabel();
  $("map").classList.toggle("drawing", on);
  if (on) map.dragging.disable(); else map.dragging.enable();
  if (on && !wide.matches) $("map").scrollIntoView({ behavior: "smooth", block: "start" });
}

function drawLabel() {
  const on = $("drawBtn").getAttribute("aria-pressed") === "true";
  $("drawLabel").textContent = on ? "Cancel" : state.rect ? "Draw it again" : "Draw a rectangle";
  $("drawBtn").classList.toggle("again", !on && !!state.rect);
  $("clearBtn").hidden = on || !state.rect;
}
addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("map").classList.contains("drawing")) { dragFrom = null; setDrawing(false); }
});
$("clearBtn").addEventListener("click", () => {
  state.corners = null;
  if (!state.city) { state.camera = null; state.cameraAuto = true; }
  resnap();
});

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
  const p = map.mouseEventToLatLng(e), from = dragFrom;
  dragFrom = null;
  setCorners([from, [p.lat, p.lng]]);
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
  const c = capRect(r, true, true);
  state.capped = !!c;
  state.rect = c || r;
  state.corners = cornersOf(state.rect);
  render();
});

function cornersOf(r) {         // a point inside each corner tile
  return [ground(...state.camera, (r[0] + 0.01) * TILE, (r[1] + 0.01) * TILE), ground(...state.camera, (r[2] - 0.01) * TILE, (r[3] - 0.01) * TILE)];
}

// One area holds at most MAX_TILES tiles. A bigger rectangle is cut back towards the corner the drag started from,
// keeping its shape. Returns the smaller rectangle, or null when it already fits.
function capRect([x0, y0, x1, y1], fromWest, fromNorth) {
  const w = x1 - x0, h = y1 - y0;
  if (w * h <= MAX_TILES) return null;
  let w2 = Math.min(w, Math.max(1, Math.floor(w * Math.sqrt(MAX_TILES / (w * h)))));
  let h2 = Math.min(h, Math.floor(MAX_TILES / w2));
  if (h2 < 1) { h2 = 1; w2 = MAX_TILES; }
  return [fromWest ? x0 : x1 - w2, fromNorth ? y0 : y1 - h2, fromWest ? x0 + w2 : x1, fromNorth ? y0 + h2 : y1];
}

function resnap() {
  let r = state.corners && state.camera ? snap(...state.camera, ...state.corners) : null;
  const [a, b] = state.corners || [];
  const c = r && capRect(r, a[1] <= b[1], a[0] >= b[0]);
  state.capped = !!c;
  if (c) {
    r = c;
    if (!dragFrom) {                 // the drag is over: the cut rectangle is the selection from here on
      state.corners = cornersOf(r);
      if (!state.city && state.cameraAuto) {          // a new city's camera sits in the middle of what is kept
        state.camera = centre(state.corners);
        r = snap(...state.camera, ...state.corners);
        r = capRect(r, true, true) || r;
      }
    }
  }
  state.rect = r;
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
  if (n < MIN_TILES) out.push(`Make it at least ${MIN_TILES} tiles.`);
  const mine = tileQuad(...state.camera, ...state.rect), hits = [];
  for (const c of state.cities) for (const a of c.areas) {
    const hit = state.city && c.city === state.city.city
      ? x0 < a.tiles[2] && a.tiles[0] < x1 && y0 < a.tiles[3] && a.tiles[1] < y1
      : quadsOverlap(mine, tileQuad(...c.camera, ...a.tiles));
    if (hit) hits.push(`${c.name} / ${a.area} (${a.state.replace("-", " ")})`);
  }
  for (const c of state.cities) {
    const same = state.city && c.city === state.city.city;
    const hit = (c.drawn || []).some((r) => same ? x0 < r[2] && r[0] < x1 && y0 < r[3] && r[1] < y1 : quadsOverlap(mine, tileQuad(...c.camera, ...r)));
    if (hit) out.push(`Part of it is already drawn (${c.name}, the green area). Pick ground outside it.`);
  }
  if (hits.length) out.push(`It overlaps ${hits.join(" and ")}. Pick another place.`);
  const slug = fields.city.value.trim();
  if (slug && (!SLUG.test(slug) || slug.length > 40)) out.push("The city slug may use lowercase letters, digits and single hyphens.");
  if (fields.area.value.trim() && !areaSlug()) out.push("The area name needs a letter or a digit.");
  if (state.city && state.city.areas.some((a) => a.area === areaSlug())) out.push(`${state.city.name} already has an area called "${areaSlug()}".`);
  const taken = !state.city && state.cities.find((c) => c.city === slug);
  if (taken) out.push(`${taken.name} is already on the map: pick it above, or change the city slug.`);
  return out;
}

function duration(s) {
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return h >= 48 ? `${Math.round(s / 86400 * 10) / 10} days` : h ? `${h}h ${String(m).padStart(2, "0")}m` : `${Math.max(1, m)} min`;
}

// The three big numbers shrink to fit their box: "20.5 days" is wider than "3h 18m".
function fitStats() {
  for (const dd of document.querySelectorAll(".stats dd")) {
    dd.style.fontSize = "";
    let size = parseFloat(getComputedStyle(dd).fontSize);
    while (dd.scrollWidth > dd.clientWidth && size > 12) dd.style.fontSize = `${--size}px`;
  }
}
addEventListener("resize", fitStats);

// A rectangle drawn without a search still gets its names from the bundled city list. The city is the largest place
// whose reach covers the rectangle (a big city reaches further than a small one), so a suburb is named after its
// metropolis; the area is the suburb, or else where the rectangle lies in the city. Both stay guesses until the
// contributor types.
function placesAround(at) {
  let big = null, near = null, score = Infinity;
  for (const p of places || []) {
    if (Math.abs(p.lat - at[0]) > 1.2 || Math.abs(p.lon - at[1]) > 3) continue;
    const d = Math.hypot(...enuKm(at, [p.lat, p.lon])), reach = 4 * (p.pop / 50) ** 0.4;      // km; pop is in thousands: 50,000 people reach 4 km, 10 million 33 km
    if (d < reach && (!big || p.pop > big.pop)) big = { ...p, reach };
    if (d < Math.max(reach * 1.5, 12) && d / reach < score) { near = { ...p, reach }; score = d / reach; }
  }
  return [big || near, near];
}

function guessNames() {
  if (state.city || claim || !state.rect || !state.corners) return;
  const open = (f) => !f.value || f.dataset.guess === "1";
  if (!open(fields.name) && !open(fields.area)) return;
  const at = centre(state.corners), [city, near] = placesAround(at);
  if (!city) return;
  if (open(fields.name)) { nameCity(city.name, false); fields.name.dataset.guess = "1"; }
  if (open(fields.area)) {
    const [east, south] = enuKm([city.lat, city.lon], at);
    const compass = ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"];
    fields.area.value = near.name !== city.name ? slugify(near.name)
      : Math.hypot(east, south) < city.reach * 0.3 ? "centre" : compass[(Math.round(Math.atan2(-south, east) / (Math.PI / 4)) + 8) % 8];
    fields.area.dataset.guess = "1";
  }
}

function render() {
  guessNames();
  mineLayer.clearLayers();
  placeCameraMarker();
  cameraLine();
  nearbyCity();
  drawGrid();
  drawLabel();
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

  const tag = L.tooltip({ permanent: true, direction: "top", className: "size-tag", offset: [0, -2] });       // the size, on the rectangle itself
  tag.setLatLng(ground(...cam, (x0 + x1) / 2 * TILE, y0 * TILE)).setContent(text(`${x1 - x0} × ${y1 - y0}`)).addTo(mineLayer);

  $("sTiles").textContent = n.toLocaleString();
  $("sDims").replaceChildren(el("b", "", `${x1 - x0} × ${y1 - y0}`), el("b", "", `${(n * TILE_KM2).toLocaleString(undefined, { maximumFractionDigits: n * TILE_KM2 < 10 ? 1 : 0 })} km²`));
  $("sTime").textContent = duration(n * SECONDS_PER_TILE);
  const cost = n * DOLLARS_PER_TILE;
  $("sCost").textContent = cost < 100 ? `$${cost.toFixed(2)}` : `$${Math.round(cost).toLocaleString()}`;
  fitStats();

  const size = $("sizeNote");
  size.className = "hint";
  if (n < MIN_TILES) size.textContent = `Minimum area size is ${MIN_TILES} tiles. A new city needs at least ${MIN_PUBLISH_TILES} tiles in total to go live.`;
  else if (!state.city && n < MIN_PUBLISH_TILES) size.textContent = `A new city needs at least ${MIN_PUBLISH_TILES} tiles in total to go live on its own subdomain. Start with ${MIN_PUBLISH_TILES} to 500 tiles, or add another piece later.`;
  else if (n <= 500) { size.textContent = "A good size for a first area."; size.classList.add("ok"); }
  else size.textContent = `Large for a first area. A city is drawn in pieces: start with ${MIN_PUBLISH_TILES} to 500 tiles, then claim the next piece beside it.`;
  if (state.capped) { size.textContent = `One area can have at most ${MAX_TILES.toLocaleString()} tiles for now, so the rectangle stops there. A city is drawn in pieces: claim the next piece beside it later.`; size.classList.add("warn"); }

  // The 3D check belongs to this ground: another rectangle has to be checked again. Google Earth's search link finds
  // the ground height itself; a link with a fixed camera height starts underground in high cities.
  const [midLat, midLon] = ground(...cam, (x0 + x1) / 2 * TILE, (y0 + y1) / 2 * TILE);
  const where = [...cam, ...state.rect].join();
  $("earthLink").href = `https://earth.google.com/web/search/${midLat.toFixed(5)},${midLon.toFixed(5)}`;
  if ($("has3d").dataset.where !== where) { $("has3d").checked = false; $("has3d").dataset.where = where; }

  const p = problems();
  $("problem").hidden = !p.length;
  $("problem").textContent = p.join("\n");
  $("claimBtn").disabled = p.length > 0;
  updateAgentText();
  paintSteps();
}

// ---------------------------------------------------------------- the claim and the agent text

const areaSlug = () => slugify(fields.area.value);

function nameCity(name, typed) {      // a new city's name, and its slug until the contributor writes their own
  delete fields.name.dataset.guess;
  if (!typed) fields.name.value = name;
  fields.name.dataset.mine = name;
  fields.name.dataset.auto = typed ? "" : "1";
  if (fields.city.dataset.typed !== "1") fields.city.value = fields.city.dataset.mine = slugify(name);
}

for (const k of ["city", "name", "area", "gpu"]) fields[k].addEventListener("input", () => {
  delete fields[k].dataset.guess;
  if (!state.city && k === "name") nameCity(fields.name.value, true);
  if (!state.city && k === "city") { fields.city.dataset.mine = fields.city.value; fields.city.dataset.typed = fields.city.value ? "1" : ""; }
  if (state.rect) render(); else updateAgentText();
});

$("has3d").addEventListener("change", () => { if (state.rect) render(); });

$("claimBtn").addEventListener("click", () => {
  const missing = ["name", "area", "city"].filter((k) => !fields[k].value.trim());
  if (missing.length) {
    $("problem").hidden = false;
    $("problem").textContent = `Fill in the ${missing.map((k) => ({ name: "city", area: "area name", city: "city slug" })[k]).join(" and the ")} first.`;
    if (missing[0] === "city") fields.city.closest("details").open = true;
    fields[missing[0]].focus();
    return;
  }
  if (!$("has3d").checked) {
    $("problem").hidden = false;
    $("problem").textContent = "Check your area in Google Earth first, then tick the box: only places with 3D buildings can be drawn.";
    $("has3d").focus();
    return;
  }
  const v = (k) => fields[k].value.trim();
  const q = new URLSearchParams({
    template: "claim.yml", title: `Claim: ${v("name")} / ${areaSlug()}`,
    city: v("city"), name: v("name"), area: areaSlug(), lat: fmtDeg(state.camera[0]), lon: fmtDeg(state.camera[1]),
    x0: state.rect[0], y0: state.rect[1], x1: state.rect[2], y1: state.rect[3], gpu: v("gpu"),
  });
  window.open(`https://github.com/${REPO}/issues/new?${q}`, "_blank", "noopener");
  claim = { city: v("city"), name: v("name"), area: areaSlug(), tiles: (state.rect[2] - state.rect[0]) * (state.rect[3] - state.rect[1]),
            rect: state.rect, camera: state.camera, corners: state.corners, copied: false };
  store.set(claim);
  paintSteps();
  updateAgentText();
  $("step2").scrollIntoView({ block: "nearest", behavior: still.matches ? "auto" : "smooth" });
});

// The page remembers the claim it opened, in this browser only, so coming back after the approval shows the next step.
const store = {
  get() { try { return JSON.parse(localStorage.getItem("isoworld.claim")); } catch { return null; } },
  set(v) { try { localStorage.setItem("isoworld.claim", JSON.stringify(v)); } catch { /* private window: the page still works */ } },
};
let claim = store.get();
if (claim && !(claim.city && claim.area && Array.isArray(claim.rect) && Array.isArray(claim.camera) && Array.isArray(claim.corners))) claim = null;

function registered() {          // the claim's entry in the registry: there once we have approved it
  return claim ? state.cities.find((c) => c.city === claim.city)?.areas.find((a) => a.area === claim.area) || null : null;
}

// One step is open at a time. Later steps show only their title; finished ones a tick and one line.
function paintSteps() {
  const reg = registered(), st = reg?.state;
  const now = !claim ? 1 : st === "published" || st === "pilot-approved" ? 4 : reg && claim.copied ? 3 : 2;
  for (let i = 1; i <= 4; i++) $(`step${i}`).className = `step ${i < now ? "done" : i === now ? "now" : "later"}`;
  if (claim && now > 2) $("step2").classList.add("keep");          // the text stays at hand while the area is being drawn
  $("s1open").hidden = !!claim;
  $("s1done").hidden = !claim;
  if (!claim) return;
  $("s1text").textContent = `${claim.name} / ${claim.area}, ${claim.tiles.toLocaleString()} tiles.`;
  $("claimStatus").className = reg ? "ok" : "";
  $("claimStatus").textContent = st === "pilot-approved" ? "Your test tiles are approved. Paste this into your coding agent to draw the whole area."
    : reg ? "Your claim is approved. Paste this into Claude Code, Codex or similar."
    : "Finish the claim on GitHub. We answer on your issue. Once it is approved, paste this into Claude Code, Codex or similar.";
  $("liveText").textContent = st === "published" ? "Your area is on the map. Claim the next piece beside it whenever you like."
    : "Your agent draws the whole area and uploads the tiles. We publish them on the city's own subdomain.";
}

$("editClaim").addEventListener("click", () => {
  claim = null;
  store.set(null);
  paintSteps();
  updateAgentText();
});

function restoreClaim() {        // after the registry has loaded
  if (!claim) return paintSteps();
  if (state.cities.some((c) => c.city === claim.city)) {
    chooseCity(claim.city);
    if (!registered()) { state.corners = claim.corners; resnap(); }
  } else {
    nameCity(claim.name, false);
    fields.city.value = fields.city.dataset.mine = claim.city;
    state.cameraAuto = false;
    state.camera = claim.camera;
    state.corners = claim.corners;
    resnap();
    fit(L.latLngBounds(tileQuad(...claim.camera, ...claim.rect)).pad(0.6));
  }
  fields.area.value = claim.area;
  paintSteps();
  updateAgentText();
}

function updateAgentText() {
  const city = claim?.city || fields.city.value.trim() || "<city>", area = claim?.area || areaSlug() || "<area>";
  const st = registered()?.state;
  $("agentText").textContent = [
    st === "pilot-approved" ? "Help me draw the rest of my area for isoworld.xyz. My test tiles are approved." : "Help me draw part of a city for isoworld.xyz.",
    "",
    `Repository: https://github.com/${REPO}`,
    `My area: cities/${city}/${area}.toml` + (registered() ? "" : " (it appears in the repository once my claim is approved)"),
    "",
    "Clone the repository, read AGENTS.md and follow it. If my computer has no suitable GPU, docs/RENTING.md explains how to rent one.",
    "",
    "One hard rule: if a check fails, stop and report it in my claim issue. Never edit the pipeline to get past a check.",
    "",
    "Only I supply my Google Map Tiles API key, my GitHub login, and approval for any spending. Ask me for them when you need them.",
  ].join("\n");
}

$("copyBtn").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("agentText").textContent);
    $("copied").textContent = $("copyLabel").textContent = "Copied";
    $("copyBtn").classList.add("done");
    if (claim && !claim.copied) { claim.copied = true; store.set(claim); paintSteps(); }
  } catch {
    getSelection().selectAllChildren($("agentText"));
    $("copied").textContent = $("copyLabel").textContent = "Press Ctrl+C or ⌘C";
  }
  setTimeout(() => { $("copied").textContent = ""; $("copyLabel").textContent = "Copy"; $("copyBtn").classList.remove("done"); }, 2500);
});

// ---------------------------------------------------------------- finding a city
// Typing searches the cities on the map and the list in places.json at once. "Search every place" asks Nominatim:
// only on that explicit choice, and at most once a second.

const q = $("q"), menu = $("results");
const fold = (s) => s.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();
const people = new Intl.NumberFormat("en", { notation: "compact", maximumSignificantDigits: 2 });
const country = (() => {
  try { const names = new Intl.DisplayNames(["en"], { type: "region" }); return (cc) => { try { return names.of(cc); } catch { return cc; } }; }
  catch { return (cc) => cc; }
})();

let places = null, placesLoading = null;      // [{name, key, cc, region, lat, lon, pop}], largest first
function loadPlaces() {
  placesLoading ||= fetch("places.json").then((r) => r.json()).then((d) => {
    places = d.places.map(([name, cc, region, lat, lon, pop]) => ({ name, key: fold(name), cc, region: d.regions[region], lat, lon, pop }));
  }).catch(() => { places = []; }).then(() => { paintMenu(); if (state.rect) render(); });
}

let options = [], active = -1, open = false, found = null, busy = false, lastSearch = 0;

function suggest() {
  const raw = q.value.trim(), k = fold(raw), out = [];
  for (const c of state.cities) if (!k || fold(c.name).includes(k) || c.city.includes(k)) out.push({ kind: "city", c });
  out.length = Math.min(out.length, 5);
  if (k.length < 2) return out;
  if (found && found.q === raw) return out.concat(found.items.map((f) => ({ kind: "osm", f })));
  const first = [], inside = [];
  for (const p of places || []) {
    if (state.cities.some((c) => fold(c.name) === p.key && Math.hypot(...enuKm(c.camera, [p.lat, p.lon])) < 40)) continue;     // already listed above
    if (p.key.startsWith(k)) first.push(p);
    else if (k.length >= 3 && (p.key.includes(" " + k) || p.key.includes("-" + k))) inside.push(p);
  }
  for (const p of first.concat(inside).slice(0, 6)) out.push({ kind: "place", p, k });
  return out.concat({ kind: "more", raw });
}

function paintMenu() {
  const raw = q.value.trim();
  $("search").classList.toggle("filled", !!q.value);
  $("search").classList.toggle("busy", busy);
  $("clearQ").hidden = !q.value || busy;
  options = open ? suggest() : [];
  const searched = found && found.q === raw && raw.length >= 2;
  if (active >= options.length || active < 0) active = options.length ? 0 : -1;
  const rows = [];
  let last = "";
  options.forEach((o, i) => {
    const group = o.kind === "city" ? "On the map" : o.kind === "place" ? "Cities" : o.kind === "osm" ? "Places" : "";
    if (group && group !== last) rows.push(el("div", "group", group));
    last = group;
    rows.push(optionRow(o, i));
  });
  if (searched && !found.items.length) rows.push(el("div", "empty", found.failed ? "The search failed. Pan the map instead." : `Nothing found for "${raw}".`));
  menu.replaceChildren(...rows);
  menu.hidden = !rows.length;
  q.setAttribute("aria-expanded", String(!menu.hidden));
  if (active >= 0 && !menu.hidden) q.setAttribute("aria-activedescendant", `opt-${active}`); else q.removeAttribute("aria-activedescendant");
}

function el(tag, cls, ...kids) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  e.append(...kids);
  return e;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  svg.setAttribute("class", "ico");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function marked(name, k) {            // the typed letters, picked out in the name
  const at = fold(name).indexOf(k);
  if (at < 0 || fold(name).length !== name.length) return [name];
  return [name.slice(0, at), el("mark", "", name.slice(at, at + k.length)), name.slice(at + k.length)];
}

function optionRow(o, i) {
  let row;
  if (o.kind === "city") {
    const n = o.c.areas.length;
    row = el("div", "opt", icon("tiles"), el("span", "main", el("b", "", o.c.name), el("small", "", o.c.drawn && !n ? "already drawn" : `${n} ${n === 1 ? "area" : "areas"} claimed`)), el("span", "tag on", "on the map"));
  } else if (o.kind === "place") {
    const where = [o.p.region, country(o.p.cc)].filter(Boolean).join(", ");
    row = el("div", "opt", icon("pin"), el("span", "main", el("b", "", ...marked(o.p.name, o.k)), el("small", "", where)), el("span", "tag", people.format(o.p.pop * 1000)));
  } else if (o.kind === "osm") {
    const [head, ...rest] = o.f.display_name.split(", ");
    row = el("div", "opt", icon("pin"), el("span", "main", el("b", "", o.f.name || head), el("small", "", rest.join(", "))), el("span", "tag", (o.f.addresstype || o.f.type || "").replace(/_/g, " ")));
  } else {
    row = el("div", "opt more", icon("globe"), el("span", "main", el("span", "", "Search every place for ", el("b", "", `"${o.raw}"`))), el("kbd", "", "Enter"));
    if (options.length > 1) row.lastChild.remove();          // Enter takes the first row
  }
  row.id = `opt-${i}`;
  row.setAttribute("role", "option");
  row.setAttribute("aria-selected", String(i === active));
  row.addEventListener("mousedown", (e) => e.preventDefault());        // keep the focus in the box
  row.addEventListener("mousemove", () => { if (active !== i) { active = i; for (const r of menu.querySelectorAll(".opt")) r.setAttribute("aria-selected", String(r === row)); } });
  row.addEventListener("click", () => pick(o));
  return row;
}

function pick(o) {
  if (o.kind === "more") return searchEverywhere(o.raw);
  if (o.kind === "city") {
    q.value = o.c.name;
    chooseCity(o.c.city);
  } else if (o.kind === "place") {
    goTo(o.p.name, L.latLng(o.p.lat, o.p.lon).toBounds(18000), 13);
  } else {
    const [s, n, w, e] = o.f.boundingbox.map(Number);
    goTo(o.f.name || o.f.display_name.split(", ")[0], [[s, w], [n, e]], 14);
  }
  open = false;
  paintMenu();
  q.blur();
}

function goTo(name, bounds, maxZoom) {        // somewhere in the chosen city, or else a new city
  const c = L.latLngBounds(bounds).getCenter(), at = [c.lat, c.lng];
  q.value = name;
  if (state.city && Math.hypot(...enuKm(state.city.camera, at)) < 40) return fit(bounds, { maxZoom });
  if (state.city) chooseCity("");
  dropFarRect(at);
  if (!fields.name.value || fields.name.dataset.auto === "1") nameCity(name, false);
  fit(bounds, { maxZoom });
  resnap();
}

function dropFarRect(at) {            // a rectangle left behind in another city is no use here
  if (!state.corners || Math.hypot(...enuKm(at, centre(state.corners))) < 80) return;
  state.corners = null;
  if (!state.city) { state.camera = null; state.cameraAuto = true; }
}

async function searchEverywhere(raw) {
  if (busy) return;
  busy = true;
  paintMenu();
  const wait = 1100 - (Date.now() - lastSearch);
  if (wait > 0) await new Promise((r) => setTimeout(r, wait));
  lastSearch = Date.now();
  try {
    const r = await fetch("https://nominatim.openstreetmap.org/search?" + new URLSearchParams({ q: raw, format: "jsonv2", limit: "6" }));
    if (!r.ok) throw new Error(r.status);
    found = { q: raw, items: await r.json() };
  } catch {
    found = { q: raw, items: [], failed: true };
  }
  busy = false;
  active = Math.max(0, suggest().findIndex((o) => o.kind === "osm"));
  paintMenu();
}

q.addEventListener("focus", () => { loadPlaces(); open = true; active = 0; paintMenu(); q.select(); });
(window.requestIdleCallback || setTimeout)(loadPlaces);          // so Enter right after typing already has the city list
q.addEventListener("blur", () => { open = false; paintMenu(); });
q.addEventListener("input", () => { open = true; active = 0; paintMenu(); });
q.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    if (!open) { open = true; return paintMenu(); }
    if (!options.length) return;
    active = (active + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length;
    paintMenu();
    $(`opt-${active}`)?.scrollIntoView({ block: "nearest" });
  } else if (e.key === "Escape") {
    if (open && !menu.hidden) { open = false; paintMenu(); } else q.blur();
  }
});
$("search").addEventListener("submit", (e) => {
  e.preventDefault();
  if (!open) { open = true; paintMenu(); }
  if (options[active]) pick(options[active]);
});
$("clearQ").addEventListener("mousedown", (e) => e.preventDefault());
$("clearQ").addEventListener("click", () => { q.value = ""; found = null; q.focus(); open = true; paintMenu(); });
addEventListener("keydown", (e) => {          // "/" jumps to the search
  if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName)) return;
  e.preventDefault();
  q.focus();
});

function slugify(s) {
  return fold(s).replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40);
}

// ---------------------------------------------------------------- the little drawing in the corner

{
  const art = ["......g......", "..b...g..r...", "..b.c.g..r.c.", "t.b.c.gb.r.ct", "ttbbcbgbrrcct", "ppdddddddddpp", "sssssssssssss", "ssswsssssswss"];
  const colours = { g: "#8fb3cf", b: "#e2d2b3", c: "#a9a59c", r: "#d9825b", t: "#3f7d4c", p: "#86b86c", d: "#5b6675", s: "#0b5596", w: "#2f7fc0" };
  let i = 0;
  $("pixels").append(...art.join("").split("").map((ch) => {
    const px = document.createElement("i");
    if (ch === ".") { px.style.visibility = "hidden"; return px; }
    px.style.setProperty("--c", colours[ch]);
    px.style.setProperty("--i", i++);
    if (ch === "w") px.className = "sea";
    return px;
  }));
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
paintSteps();
