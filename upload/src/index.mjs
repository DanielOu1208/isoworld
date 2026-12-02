// The upload door: finished areas come in here, into a private bucket. Nothing in that bucket is public; the
// maintainers check an area before any of it is shown (README.md).
//
// Who may upload is decided on GitHub, not here. The contributor comments `/upload <hash>` on their claim issue; a
// workflow checks that they own the claim and that the pilot is approved, and answers with a grant signed with
// UPLOAD_SECRET. The grant names the area and the hash of a secret only the contributor's computer knows. This Worker
// accepts a request when the grant's signature is right, it has not expired, and the secret matches the hash.

const TILE = /^tiles\/(-?\d{1,4})_(-?\d{1,4})\.webp$/;
const RECEIPT_MAX = 8 << 20;
const enc = new TextEncoder();

const json = (body, status = 200) => new Response(JSON.stringify(body) + "\n", { status, headers: { "content-type": "application/json", "cache-control": "no-store" } });
const refuse = (status, error) => json({ error }, status);
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");

function b64u(s) {
  const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

// The grant in `Authorization: Isoworld <payload>.<signature>.<secret>`, or a refusal.
async function grantOf(request, env) {
  const m = /^Isoworld ([A-Za-z0-9_-]{20,2000})\.([A-Za-z0-9_-]{43})\.([0-9a-f]{64})$/.exec(request.headers.get("authorization") || "");
  if (!m) return { error: "no upload grant: run `isoworld submit`" };
  const key = await crypto.subtle.importKey("raw", enc.encode(env.UPLOAD_SECRET), { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
  let ok = false, g = null;
  try {
    ok = await crypto.subtle.verify("HMAC", key, b64u(m[2]), enc.encode(m[1]));
    g = JSON.parse(new TextDecoder().decode(b64u(m[1])));
  } catch { ok = false; }
  if (!ok || !g || g.v !== 1) return { error: "the upload grant is not valid" };
  if (!(g.exp > Date.now() / 1000)) return { error: "the upload grant has expired: run `isoworld submit` again" };
  if (hex(await crypto.subtle.digest("SHA-256", enc.encode(m[3]))) !== g.h) return { error: "the upload grant belongs to another computer" };
  const r = g.rect;
  if (!/^[a-z0-9-]{1,40}$/.test(g.city) || !/^[a-z0-9-]{1,40}$/.test(g.area) || !Array.isArray(r) || r.length !== 4 || !r.every(Number.isInteger)) return { error: "the upload grant is not valid" };
  return { grant: g, prefix: `${g.city}/${g.area}/` };
}

function tileOf(path, [x0, y0, x1, y1]) {      // [x, y] when the path is one of this area's tiles
  const m = TILE.exec(path);
  if (!m) return null;
  const x = Number(m[1]), y = Number(m[2]);
  return `tiles/${x}_${y}.webp` === path && x >= x0 && x < x1 && y >= y0 && y < y1 ? [x, y] : null;
}

async function listAll(bucket, prefix) {
  const out = [];
  let cursor;
  do {
    const page = await bucket.list({ prefix, cursor, limit: 1000, include: ["customMetadata"] });
    for (const o of page.objects) out.push({ path: o.key.slice(prefix.length), size: o.size, sha256: o.customMetadata?.sha256 || null });
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor);
  return out;
}

async function put(request, env, g, prefix, path) {
  const max = Number(env.MAX_TILE_BYTES);
  const isReceipt = path === "run.json";
  if (!isReceipt && !tileOf(path, g.rect)) return refuse(400, "only run.json and this area's tiles/<x>_<y>.webp are accepted");
  const size = Number(request.headers.get("content-length"));
  if (!Number.isInteger(size) || size < 1) return refuse(411, "Content-Length is needed");
  if (size > (isReceipt ? RECEIPT_MAX : max)) return refuse(413, "the file is too large");
  const sha = request.headers.get("x-sha256") || "";
  if (!/^[0-9a-f]{64}$/.test(sha)) return refuse(400, "X-Sha256 is needed");
  try {
    await env.INCOMING.put(prefix + path, request.body, {
      sha256: sha,                                  // R2 refuses the object when the bytes do not match
      httpMetadata: { contentType: isReceipt ? "application/json" : "image/webp" },
      customMetadata: { sha256: sha, login: String(g.login), issue: String(g.issue) },
    });
  } catch (e) {
    return refuse(400, `the upload was refused: ${String(e.message || e).split("\n")[0].slice(0, 200)}`);
  }
  return json({ stored: path, size, sha256: sha });
}

// Every tile the receipt lists must be here with the hash the receipt gives, and the receipt must list the whole area.
async function finish(env, g, prefix) {
  const obj = await env.INCOMING.get(prefix + "run.json");
  if (!obj) return refuse(409, "run.json is not uploaded yet");
  let run;
  try { run = await obj.json(); } catch { return refuse(409, "run.json is not JSON"); }
  const [x0, y0, x1, y1] = g.rect, want = run.tile_sha256;
  if (!want || typeof want !== "object") return refuse(409, "run.json lists no tiles");
  const have = new Map((await listAll(env.INCOMING, prefix + "tiles/")).map((o) => [o.path, o.sha256]));
  const missing = [];
  for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
    const sha = want[`${x}_${y}`];
    if (!sha || have.get(`${x}_${y}.webp`) !== sha) missing.push(`${x}_${y}`);
  }
  if (missing.length) return json({ error: "tiles are missing or differ from run.json", missing: missing.slice(0, 50), missing_count: missing.length }, 409);
  const record = {
    city: g.city, area: g.area, issue: g.issue, login: g.login, tiles: (x1 - x0) * (y1 - y0), rect: g.rect,
    run_sha256: obj.customMetadata?.sha256 || null, passed: run.passed === true, finished: new Date().toISOString(),
  };
  await env.INCOMING.put(prefix + "upload.json", JSON.stringify(record, null, 1), { httpMetadata: { contentType: "application/json" } });
  return json({ complete: true, ...record });
}

// The maintainers read the bucket through here: `tools/intake.py` lists and downloads an uploaded area for checking.
async function admin(request, env, route) {
  const sha = async (v) => hex(await crypto.subtle.digest("SHA-256", enc.encode(v)));
  const got = /^Admin (.{20,200})$/.exec(request.headers.get("authorization") || "");
  if (!env.ADMIN_SECRET || !got || (await sha(got[1])) !== (await sha(env.ADMIN_SECRET))) return refuse(401, "not allowed");
  if (request.method !== "GET") return refuse(405, "read only");
  if (route === "files") return json({ files: await listAll(env.INCOMING, new URL(request.url).searchParams.get("prefix") || "") });
  if (route.startsWith("file/")) {
    const obj = await env.INCOMING.get(decodeURIComponent(route.slice(5)));
    if (!obj) return refuse(404, "not found");
    return new Response(obj.body, { headers: { "content-type": obj.httpMetadata?.contentType || "application/octet-stream", "x-sha256": obj.customMetadata?.sha256 || "", "cache-control": "no-store" } });
  }
  return refuse(404, "not found");
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/" && request.method === "GET")
      return new Response("Isoworld upload: finished areas are sent here by `isoworld submit`. See https://isoworld.xyz\n", { headers: { "content-type": "text/plain; charset=utf-8" } });
    if (!url.pathname.startsWith("/v1/")) return refuse(404, "not found");
    if (url.pathname.startsWith("/v1/admin/")) return admin(request, env, url.pathname.slice(10));
    if (env.UPLOADS_OFF === "1") return refuse(503, "uploads are switched off for now");
    if (!env.UPLOAD_SECRET) return refuse(503, "the upload service is not set up");
    const { grant: g, prefix, error } = await grantOf(request, env);
    if (error) return refuse(401, error);
    const route = url.pathname.slice(4);
    if (route === "files" && request.method === "GET") return json({ area: `${g.city}/${g.area}`, files: await listAll(env.INCOMING, prefix) });
    if (route.startsWith("files/") && request.method === "PUT") return put(request, env, g, prefix, decodeURIComponent(route.slice(6)));
    if (route === "finish" && request.method === "POST") return finish(env, g, prefix);
    return refuse(404, "not found");
  },
};
