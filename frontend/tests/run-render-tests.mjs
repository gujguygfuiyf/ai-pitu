// Runs tests/render.ts in headless Chrome (WebGL through SwiftShader) and
// writes before/after images to tests/output/ for a visual check.
//   npm run test:render           (set CHROME_PATH if Chrome is not found)
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';
import { createServer } from 'vite';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const outDir = join(root, 'tests', 'output');

const candidates = [
  process.env.CHROME_PATH,
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/chromium',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
].filter(Boolean);
const executablePath = candidates.find((p) => existsSync(p));
if (!executablePath) {
  console.error('Chrome not found. Set CHROME_PATH to your Chrome executable.');
  process.exit(2);
}

const server = await createServer({ root, logLevel: 'error', server: { port: 5199, strictPort: false } });
await server.listen();
const url = server.resolvedUrls.local[0];

const browser = await chromium.launch({
  executablePath,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
});
let failed = false;
try {
  const page = await browser.newPage();
  page.on('pageerror', (e) => console.error('[page error]', e.message));
  await page.goto(`${url}tests/render.html`);
  await page.waitForFunction(() => window.__renderResults, null, { timeout: 120_000 });
  const results = await page.evaluate(() => window.__renderResults);
  for (const c of results.checks) console.log(`${c.pass ? '✓' : '✗'} ${c.name}  (${c.detail})`);
  mkdirSync(outDir, { recursive: true });
  for (const [name, dataUrl] of Object.entries(results.images)) {
    writeFileSync(join(outDir, `${name}.png`), Buffer.from(dataUrl.split(',')[1], 'base64'));
  }
  console.log(`\nimages written to ${outDir}`);
  failed = !results.ok;
} finally {
  await browser.close();
  await server.close();
}
process.exit(failed ? 1 : 0);
