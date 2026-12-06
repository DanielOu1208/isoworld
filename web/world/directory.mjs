import gazetteer from "../contribute/places.json" with { type: "json" };

const descriptions = {
  vancouver: { title: "Metro Vancouver", scope: "Greater Vancouver", credit: "@imnotchalk" },
  barcelona: { areas: { port: "Port Vell & Barceloneta" } },
  york: { areas: { centre: "City centre & inner suburbs" } }
};
// Published independently of the contributor claim registry. Coordinates use the airport viewer's camera anchor.
const standaloneMaps = [{
  id: "nrt", title: "Narita Airport (NRT)", country: "Japan", scope: "Chiba",
  camera: [35.7690, 140.3890], url: "https://nrt.isoworld.xyz/",
  image: "https://nrt.isoworld.xyz/preview.jpg", credit: "@imnotchalk"
}];
const countries = new Intl.DisplayNames(["en"], { type: "region" });
const slug = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const escape = value => String(value).replace(/[&<>"']/g, c => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[c]);

function country(city) {
  const [lat, lon] = city.camera;
  const nearby = gazetteer.places.filter(p => Math.abs(p[3] - lat) < 0.5 && Math.abs(p[4] - lon) < 0.8);
  const distance = p => (p[3]-lat)**2 + ((p[4]-lon)*Math.cos(lat*Math.PI/180))**2;
  nearby.sort((a,b) => distance(a)-distance(b));
  const place = nearby.find(p => p[0] === city.name) || nearby[0];
  if (!place) return "";
  return place[1] === "GB" ? gazetteer.regions[place[2]] || "United Kingdom" : countries.of(place[1]);
}

export function listings(registry) {
  const live = [], pilots = [];
  for (const c of registry.cities) {
    if (!slug.test(c.city) || !Array.isArray(c.camera) || !c.camera.every(Number.isFinite)) continue;
    const published = c.areas.filter(a => a.state === "published");
    const legacy = c.city === "vancouver" && c.drawn?.length > 0;
    const display = Object.hasOwn(descriptions, c.city) ? descriptions[c.city] : {};
    const entry = { id: c.city, title: display.title || c.name, country: country(c), camera: c.camera };
    const authors = areas => [...new Set(areas.map(a => "@" + a.contributor))].join(", ");
    if (legacy || published.length) {
      live.push({ ...entry, url: `https://${c.city}.isoworld.xyz/`, credit: display.credit || authors(published),
        scope: [display.scope, ...published.map(a => Object.hasOwn(display.areas || {}, a.area) ? display.areas[a.area] : a.area.replaceAll("-", " "))].filter(Boolean).join(" · "),
        image: Object.hasOwn(descriptions, c.city) ? `/atlas/${c.city}.webp` : `https://${c.city}.isoworld.xyz/directory.webp` });
    } else {
      const areas = c.areas.filter(a => a.state === "pilot-approved");
      if (areas.length) pilots.push({ ...entry, areas });
    }
  }
  for (const map of standaloneMaps) {
    if (!live.some(city => city.id === map.id)) live.push(map);
  }
  live.sort((a,b) => Number(b.id === "vancouver") - Number(a.id === "vancouver") || a.title.localeCompare(b.title));
  return { live, pilots };
}

export function page(registry) {
  const {live, pilots} = listings(registry);
  const rows = live.map(c => `<a class="city" href="${c.url}" data-city="${c.id}" data-lat="${c.camera[0]}" data-lon="${c.camera[1]}">
    <img width="80" height="80" src="${escape(c.image)}" alt="">
    <span class="city-copy"><strong>${escape(c.title)}</strong><span>${escape([c.scope,c.country].filter(Boolean).join(" · "))}</span><small>${escape(c.credit)}</small></span><span class="arrow" aria-hidden="true">↗</span></a>`).join("");
  const progress = pilots.map(c => `<li><strong>${escape(c.title)}</strong> · ${c.areas.map(a =>
    `<a href="https://github.com/DanielOu1208/isoworld/issues/${Number(a.issue)}">Pilot by @${escape(a.contributor)}</a>`).join(", ")}</li>`).join("");
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="theme-color" content="#0e1620"><title>World map · Isoworld</title>
  <meta name="description" content="Explore illustrated city maps drawn by Isoworld contributors around the world.">
  <link rel="canonical" href="https://isoworld.xyz/"><link rel="icon" href="/atlas/icon.svg">
  <script>
  function restoreCamera() {
    const values = location.hash.slice(1).split(",");
    if (values.length === 3 && values.every(v => v.trim() && Number.isFinite(Number(v))) && Number(values[2]) > 0)
      location.replace("https://vancouver.isoworld.xyz/"+location.search+location.hash);
  }
  restoreCamera(); addEventListener("hashchange", restoreCamera);
  </script>
  <link rel="stylesheet" href="/atlas/world.css"><script type="module" src="/atlas/globe.js"></script></head>
  <body><header><a class="brand" href="/" aria-label="Isoworld home"><img src="/atlas/icon.svg" width="29" height="29" alt="">Isoworld</a>
  <a class="contribute" href="https://contribute.isoworld.xyz/">Contribute a city <span aria-hidden="true">↗</span></a></header>
  <main><section class="catalog"><h1>World map</h1><p class="intro">Explore the world in isometric drawings.</p>
  <h2>Published maps <span>${live.length}</span></h2><div class="cities">${rows}</div>
  ${pilots.length ? `<section class="progress"><h2>In progress</h2><ul>${progress}</ul></section>` : ""}</section>
  <section class="atlas" aria-label="Interactive globe" hidden><div class="sphere"><canvas aria-hidden="true"></canvas><div class="pins"></div></div>
  <div class="globe-controls"><span>Drag to rotate</span><button aria-label="Rotate globe west">←</button><button aria-label="Rotate globe east">→</button><button aria-label="Reset globe">Reset</button></div></section></main><footer>Built with Qwen · York and Barcelona thumbnails cropped from <a href="https://creativecommons.org/licenses/by-nc-sa/4.0/">CC BY-NC-SA drawings</a><br>Land outlines from <a href="https://www.naturalearthdata.com/">Natural Earth</a> · Place names from <a href="https://www.geonames.org/">GeoNames</a> (<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>)</footer></body></html>`;
}
