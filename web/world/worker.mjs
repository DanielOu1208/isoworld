import snapshot from "../../cities/index.json" with { type: "json" };
import { REGISTRY_URL } from "../contribute/config.js";
import { page } from "./directory.mjs";

// Preserve existing and future Vancouver viewer options. Campaign tags can open the atlas.
const campaignTag = key => key.startsWith("utm_") || ["ref", "gclid", "fbclid"].includes(key);

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!["GET", "HEAD"].includes(request.method)) return new Response(null, {status:405, headers:{Allow:"GET, HEAD"}});
    if (url.pathname.startsWith("/atlas/")) return env.ASSETS.fetch(request);
    if (url.pathname !== "/" || [...url.searchParams.keys()].some(k => !campaignTag(k))) {
      url.hostname = "vancouver.isoworld.xyz"; url.port = ""; url.protocol = "https:";
      return Response.redirect(url, 302);
    }
    let html;
    try {
      const response = await fetch(REGISTRY_URL, {cf:{cacheEverything:true, cacheTtl:180}, signal:AbortSignal.timeout(2500)});
      if (response.ok) html = page(await response.json());
    } catch { /* Serve the bundled registry during an upstream outage. */ }
    return new Response(request.method === "HEAD" ? null : html ?? page(snapshot), {
      headers:{"Content-Type":"text/html; charset=utf-8","Cache-Control":"public, max-age=60"}
    });
  }
};
