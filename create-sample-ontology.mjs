// Uploads ontology/software-ecosystem.ttl into the running Semantica Explorer
// through its UI, in a visible (headed) Playwright browser you can watch.
// Usage: node create-sample-ontology.mjs [explorer-url]   (default http://localhost:5174)
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.dirname(fileURLToPath(import.meta.url));
// Reuse the Playwright that the Explorer frontend already depends on.
const { chromium } = createRequire(path.join(root, 'semantica/explorer/package.json'))('playwright');

const url = process.argv[2] ?? 'http://localhost:5174';
const ttl = path.join(root, 'ontology', 'software-ecosystem.ttl');
const step = (msg) => console.log(`- ${msg}`);

// CI (GitHub Actions sets CI=true): headless bundled Chromium, exit when done.
// Locally: visible window in the installed Google Chrome, so no browser download is needed.
const ci = Boolean(process.env.CI);
const browser = await chromium.launch(ci ? {} : { channel: 'chrome', headless: false, slowMo: 600 });
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });

try {
step(`open the Ontology Hub at ${url}`);
await page.goto(`${url}/?ontologyTab=registry`);

step('open Load Ontology > File Upload');
await page.getByRole('button', { name: 'Load Ontology' }).first().click();
await page.getByRole('button', { name: 'File Upload' }).click();
await page.locator('input[type=file]').setInputFiles(ttl);

step('submit the file and wait for the API');
const [res] = await Promise.all([
  page.waitForResponse((r) => r.url().includes('/api/ontology/') && r.request().method() === 'POST', { timeout: 60_000 }),
  page.getByRole('button', { name: 'Load File' }).click(),
]);
const body = await res.json().catch(() => ({}));
if (!res.ok()) {
  console.error(`load failed: HTTP ${res.status()} ${res.url()}`, body);
  process.exitCode = 1;
} else {
  step(`loaded via ${new URL(res.url()).pathname}: ${JSON.stringify(body).slice(0, 300)}`);
  await page.getByText('Software Ecosystem Ontology').first().waitFor({ timeout: 15_000 });
  step('ontology is listed in the registry; opening the Editor tab');
  await page.getByRole('button', { name: 'Editor', exact: true }).click();
}
} catch (err) {
  // Keep the window open on failure so the stuck step stays visible.
  console.error(`step failed: ${err.message.split('\n')[0]}`);
  process.exitCode = 1;
}

if (!ci) {
  console.log('\nThe browser stays open so you can explore. Close it to end the script.');
  await page.waitForEvent('close', { timeout: 0 }).catch(() => {});
}
await browser.close().catch(() => {});
