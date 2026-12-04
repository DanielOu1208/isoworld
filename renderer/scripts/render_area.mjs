// Renders a GW x GH map as shots of W x H from one orthographic camera (colour + height).
// usage: node scripts/render_area.mjs outdir lat lon az el mpp GW GH W H [CX CY]
// CX, CY: where lat/lon sits in the global image (default: the centre).
import { createHash } from 'node:crypto';
import { chromium } from 'playwright';
import { createServer } from 'node:http';
import { readFile, writeFile, mkdir, rename, readdir } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', 'render');
// The key comes from the environment (the tool reads it from the work folder's .env); it never touches the repo.
const key = process.env.GOOGLE_MAPS_API_KEY;
if (!key) throw new Error('GOOGLE_MAPS_API_KEY is not set');
const [outdir, lat, lon, az, el, mpp, GW, GH, W, H, CX = String(GW / 2), CY = String(GH / 2)] = process.argv.slice(2);
await mkdir(join(outdir, 'shots'), { recursive: true });

const sha = data => createHash('sha256').update(data).digest('hex');
const cfgBytes = await readFile(join(outdir,'config.json'));
const frame = JSON.parse(cfgBytes);
const version = frame.height_format;
if (version !== 2) throw new Error('Only height format 2 is supported');
const bytes = await readFile(join(outdir,'capture_binding.json'));
const binding = sha(bytes);
const source = JSON.parse(bytes);
if (process.env.CAPTURE_BINDING_SHA256 !== binding || source.config_sha256 !== sha(cfgBytes))
  throw new Error('Missing or conflicting capture source binding');
if (!Number.isFinite(frame.height_code_bias_m) || !Number.isFinite(frame.height_code_span_m) || frame.height_code_span_m <= 0 ||
    source.encoding.height_format !== 2 || source.encoding.height_code_bias_m !== frame.height_code_bias_m ||
    source.encoding.height_code_span_m !== frame.height_code_span_m) throw new Error('Missing or conflicting capture binding');
for (const name of ['scripts/render_area.mjs','render/index.html','render/bundle.js'])
  if (source.renderer[name] !== sha(await readFile(join(root,'..',name)))) throw new Error('Renderer binding differs: '+name);
if ([lat,lon,az,el,mpp,GW,GH,CX,CY].map(Number).some((x,i)=>x!==[frame.lat,frame.lon,frame.az??0,frame.el??30,frame.mpp,...frame.size,frame.cx,frame.cy][i]) ||
    +W !== 2048 || +H !== 1536 ||
    ['back','far','minframes','stable'].some(k=>Number(process.env[k.toUpperCase()])!==frame[k])) throw new Error('Camera differs from bound source');

const shots = [];
for (let sy = 0; sy < +GH; sy += +H) for (let sx = 0; sx < +GW; sx += +W) shots.push([sx, sy]);
// SHOTS="3072_0 3072_1536": render just these positions (may be off the grid, e.g. to patch
// holes); SHOTDIR: write them somewhere other than outdir/shots.
if (process.env.SHOTS) shots.splice(0, shots.length, ...process.env.SHOTS.split(' ').map(s => s.split('_').map(Number)));
const shotdir = process.env.SHOTDIR || join(outdir, 'shots');
await mkdir(shotdir, { recursive: true });
// An interrupted complete or partial pair must be authenticated by the worker before reuse.
const present = new Set(await readdir(shotdir));
for (const [x,y] of shots) {
  if (!Number.isSafeInteger(x) || !Number.isSafeInteger(y)) throw new Error('Invalid shot coordinate');
  for (const suffix of ['.png','_height.png','.pair.json','.png.partial','_height.png.partial','.pair.json.partial'])
    if (present.has(x+'_'+y+suffix)) throw new Error('Existing local pair requires verified resume');
}

const server = createServer(async (req, res) => {
  try {
    const p = new URL(req.url, 'http://x').pathname;
    const body = await readFile(join(root, p === '/' ? 'index.html' : p));
    res.writeHead(200, { 'content-type': p.endsWith('.js') ? 'text/javascript' : 'text/html' });
    res.end(body);
  } catch { res.writeHead(404); res.end(); }
}).listen(0);

// ISOWORLD_SWIFTSHADER=1: opt in to software WebGL on headless Linux NVIDIA setups where Vulkan renders black shots.
const glArgs = /^(1|true|yes)$/i.test((process.env.ISOWORLD_SWIFTSHADER || '').trim())
  ? ['--use-angle=swiftshader', '--enable-unsafe-swiftshader']
  : [process.platform === 'darwin' ? '--use-angle=metal' : '--use-angle=vulkan', '--enable-gpu'];
const browser = await chromium.launch({ args: [...glArgs, '--ignore-gpu-blocklist'] });
const page = await browser.newPage({ viewport: { width: +W, height: +H } });
page.on('pageerror', e => console.error('pageerror', e.message));
// HTTP status of every Google tile request, reported per shot: failures are otherwise silent.
let statuses = {};
page.on('response', r => { if (r.url().includes('tile.googleapis.com')) statuses[r.status()] = (statuses[r.status()] || 0) + 1; });
page.on('requestfailed', r => { if (r.url().includes('tile.googleapis.com')) statuses['net:' + (r.failure()?.errorText || '?')] = (statuses['net:' + (r.failure()?.errorText || '?')] || 0) + 1; });
const q = new URLSearchParams({ key, lat, lon, az, el, mpp, w: W, hgt: H, gw: GW, gh: GH, sx: 0, sy: 0, cx: CX, cy: CY });
// MINFRAMES, STABLE: how long a shot waits once its tiles have settled (renderer defaults 300, 90).
if (process.env.MINFRAMES) q.set('minframes', process.env.MINFRAMES);
if (process.env.STABLE) q.set('stable', process.env.STABLE);
// BACK, FAR: camera distance and far plane in metres (renderer defaults 5000, 20000; see render/main.js)
for (const k of ['height_format','height_code_bias_m','height_code_span_m']) q.set(k, String(frame[k]));
if (process.env.BACK) q.set('back', process.env.BACK);
if (process.env.FAR) q.set('far', process.env.FAR);
await page.goto(`http://localhost:${server.address().port}/?${q}`);

for (const [i, [sx, sy]] of shots.entries()) {
  const t0 = Date.now();
  let s;
  for (let attempt = 0; ; attempt++) {
    if (i > 0 || attempt > 0 || sx !== 0 || sy !== 0) await page.evaluate(([x, y]) => window.__setShot(x, y), [sx, sy]);
    const ta = Date.now();
    while (true) {
      s = await page.evaluate(() => window.__state);
      if (s?.done) break;
      if (!s && Date.now() - ta > 20000) throw new Error('renderer never started');
      if (Date.now() - ta > 240000) { console.error('timeout', JSON.stringify(s)); break; }
      await page.waitForTimeout(500);
    }
    if (s?.done && s.failed === 0) break;
    // still holes after the in-page retries: render the shot again, then give up loudly
    if (attempt >= 2) throw new Error(`shot ${sx},${sy}: ${s?.failed} tiles failed after 3 attempts; http ${JSON.stringify(statuses)}`);
    console.error(`shot ${sx},${sy}: ${s?.failed} failed tiles, rendering it again; http ${JSON.stringify(statuses)}`);
  }
  const [color,height,proof] = await page.evaluate(() => {
    window.__paused = true;
    return [window.__capture(),window.__captureHeight(),window.__heightProof];
  });
  const stem = `${sx}_${sy}`;
  const files = {};
  for (const [suffix,data] of [['.png',color],['_height.png',height]]) {
    const name=stem+suffix, bytes=Buffer.from(data.split(',')[1],'base64');
    await writeFile(join(shotdir,name+'.partial'),bytes);
    await rename(join(shotdir,name+'.partial'),join(shotdir,name));
    files[name]=sha(bytes);
  }
  if (binding) {
    const receipt=join(shotdir,stem+'.pair.json');
    await writeFile(receipt+'.partial',JSON.stringify({binding,folder:shotdir.split('/').pop(),stem,files}));
    await rename(receipt+'.partial',receipt);
  }
  if (proof) await writeFile(join(shotdir,stem+'.edge.json'),JSON.stringify(proof));
  console.log(`shot ${i + 1}/${shots.length} at ${sx},${sy}: ${((Date.now() - t0) / 1000).toFixed(1)}s, ${JSON.stringify(s)} http ${JSON.stringify(statuses)}`);
  statuses = {};
}
await browser.close();
server.close();
process.exit(0);   // every shot is written by now; don't wait on idle sockets (a fast run once hung here)
