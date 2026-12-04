// Can the capture browser start here, and what draws its WebGL? Prints one JSON line. No network, no Google request.
// The launch arguments are the ones render_area.mjs uses.
import { chromium } from 'playwright';

let browser;
try {
  const glArgs = /^(1|true|yes)$/i.test((process.env.ISOWORLD_SWIFTSHADER || '').trim())
    ? ['--use-angle=swiftshader', '--enable-unsafe-swiftshader']
    : [process.platform === 'darwin' ? '--use-angle=metal' : '--use-angle=vulkan', '--enable-gpu'];
  browser = await chromium.launch({ args: [...glArgs, '--ignore-gpu-blocklist'] });
  const page = await browser.newPage();
  const out = await page.evaluate(() => {
    const gl = document.createElement('canvas').getContext('webgl2');
    if (!gl) return { webgl2: false };
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    return { webgl2: true, renderer: ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER), max_texture: gl.getParameter(gl.MAX_TEXTURE_SIZE) };
  });
  out.software = /swiftshader|llvmpipe|software/i.test(out.renderer || '');
  console.log(JSON.stringify(out));
} catch (e) {
  console.log(JSON.stringify({ webgl2: false, error: String(e.message || e).split('\n')[0].slice(0, 300) }));
} finally {
  if (browser) await browser.close();
}
