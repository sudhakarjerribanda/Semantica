// Visible walkthrough of the Healthcare Claims Processing Ontology in the Semantica Explorer:
// import the published ontology by URL, look at it, load sample claims, then query them.
// Usage: node healthcare-claims-walkthrough.mjs [explorer-url]   (default http://localhost:5173)
// With CI=true it runs headless and exits; otherwise it opens Chrome and stays open.
import { readFileSync, readdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.dirname(fileURLToPath(import.meta.url));
const { chromium } = createRequire(path.join(root, 'semantica/explorer/package.json'))('playwright');

const url = process.argv[2] ?? 'http://localhost:5173';
const ONTOLOGY_URL =
  'https://raw.githubusercontent.com/sudhakarjerribanda/Semantica/healthcare-claims-ontology-v1.0.0/ontology/healthcare-claims.ttl';
const SAMPLE = path.join(root, 'ontology', 'samples', 'healthcare-claims-sample.json');
const QUERIES = path.join(root, 'ontology', 'queries');
const ci = Boolean(process.env.CI);
const pause = (ms) => (ci ? Promise.resolve() : new Promise((r) => setTimeout(r, ms)));

const browser = await chromium.launch(ci ? {} : { channel: 'chrome', headless: false, slowMo: 250 });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

// On-screen caption so you can follow each step in the browser window.
async function caption(text) {
  console.log(`- ${text}`);
  await page.evaluate((t) => {
    let el = document.getElementById('walkthrough-caption');
    if (!el) {
      el = document.createElement('div');
      el.id = 'walkthrough-caption';
      el.style.cssText = 'position:fixed;left:50%;bottom:20px;transform:translateX(-50%);z-index:99999;' +
        'max-width:80vw;padding:10px 18px;border-radius:10px;background:#111827ee;color:#fff;' +
        'font:600 15px system-ui,sans-serif;box-shadow:0 6px 24px #0008;pointer-events:none';
      document.body.appendChild(el);
    }
    el.textContent = t;
  }, text);
}
const api = (part, method = 'POST') => (r) => r.url().includes(part) && r.request().method() === method;
const nav = (label) => page.locator('.nav-button', { hasText: label }).click();

try {
  // 1. Import the published ontology by URL
  await page.goto(`${url}/?ontologyTab=registry`);
  await caption('Step 1/4 · Import the published ontology from GitHub into the Ontology Hub');
  await pause(2000);
  await page.getByRole('button', { name: 'Load Ontology' }).first().click();
  await page.getByRole('button', { name: 'URL Import' }).click();
  await page.getByPlaceholder('https://schema.org/version/latest/schema.ttl').fill(ONTOLOGY_URL);
  await caption('Step 1/4 · Preview: the Explorer fetches the ontology from its published URL');
  await Promise.all([page.waitForResponse(api('/api/ontology/preview'), { timeout: 60_000 }),
    page.getByRole('button', { name: 'Fetch Preview' }).click()]);
  await pause(3000);
  // The empty registry has its own "Load Ontology" button under the modal, so click the one in the URL panel.
  const urlPanel = page.locator('div')
    .filter({ has: page.getByRole('button', { name: 'Advanced options' }) })
    .filter({ has: page.getByRole('button', { name: 'Load Ontology' }) }).last();
  const [loaded] = await Promise.all([page.waitForResponse(api('/api/ontology/load'), { timeout: 60_000 }),
    urlPanel.getByRole('button', { name: 'Load Ontology' }).click()]);
  const onto = await loaded.json();
  if (!loaded.ok()) throw new Error(`ontology load failed: HTTP ${loaded.status()} ${JSON.stringify(onto)}`);
  await page.getByText('Healthcare Claims Processing Ontology').first().waitFor({ timeout: 15_000 });
  await caption(`Step 1/4 · Loaded "${onto.name}": ${onto.nodes_added} schema nodes, ${onto.edges_added} links`);
  await pause(3000);

  // 2. Look at the schema
  await page.getByPlaceholder(/Search ontologies/).fill('Healthcare');
  await pause(1500);
  await page.getByRole('button', { name: 'Editor', exact: true }).click();
  await caption('Step 2/4 · The ontology in the editor: Claim, ClaimLine, Coverage, Payer, codes and their links');
  await pause(5000);

  // 3. Load sample claims typed with the ontology
  await nav('Enrich');
  await caption('Step 3/4 · Upload sample claims (HL7 FHIR examples + synthetic claims with real ICD-10/HCPCS codes)');
  await page.locator('input[type=file]').first().setInputFiles(SAMPLE);
  await pause(1500);
  const [imported] = await Promise.all([page.waitForResponse(api('/api/import'), { timeout: 60_000 }),
    page.getByRole('button', { name: 'Upload to Graph' }).click()]);
  const imp = await imported.json();
  if (!imported.ok()) throw new Error(`import failed: HTTP ${imported.status()} ${JSON.stringify(imp)}`);
  await caption(`Step 3/4 · Imported ${imp.nodes_added} claim-data nodes and ${imp.edges_added} relationships`);
  await pause(3000);
  await nav('Knowledge Explorer');
  await caption('Step 3/4 · The claims now sit in the knowledge graph next to the ontology');
  await pause(5000);

  // 4. Use the ontology: SPARQL over data + class hierarchy
  await nav('Analyze');
  await page.getByRole('button', { name: 'SPARQL Querying' }).click();
  const files = readdirSync(QUERIES).filter((f) => f.endsWith('.rq')).sort();
  for (const [i, file] of files.entries()) {
    const query = readFileSync(path.join(QUERIES, file), 'utf8');
    const question = query.split('\n').filter((l) => l.startsWith('#')).map((l) => l.slice(1).trim()).join(' ');
    await caption(`Step 4/4 · Query ${i + 1}/${files.length}: ${question}`);
    await page.locator('.monaco-editor').first().click();
    await page.keyboard.press('Control+A');
    await page.keyboard.insertText(query);
    const [res] = await Promise.all([page.waitForResponse(api('/api/sparql'), { timeout: 60_000 }),
      page.getByRole('button', { name: 'Run Query' }).click()]);
    const body = await res.json();
    if (!res.ok() || body.error) throw new Error(`${file}: ${body.error ?? res.status()}`);
    if (body.total === 0) throw new Error(`${file}: returned no rows`);
    console.log(`  ${file}: ${body.total} rows`);
    await caption(`Step 4/4 · Query ${i + 1}/${files.length} → ${body.total} rows · ${question}`);
    await pause(6000);
  }
  await caption('Done · Ontology published, imported, populated with claims and queried');
} catch (err) {
  console.error(`step failed: ${err.message.split('\n')[0]}`);
  await caption(`Stopped: ${err.message.split('\n')[0]}`).catch(() => {});
  process.exitCode = 1;
}

if (!ci) {
  console.log('\nThe browser stays open so you can explore. Close it to end the script.');
  await page.waitForEvent('close', { timeout: 0 }).catch(() => {});
}
await browser.close().catch(() => {});
