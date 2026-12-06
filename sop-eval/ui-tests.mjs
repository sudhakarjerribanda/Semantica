// Playwright functional test of the Semantica Explorer UI for the SOP → ontology → claim decision flow.
// Each step records pass/fail, duration, error and a screenshot into out/ui-results.json.
// Usage: node sop-eval/ui-tests.mjs [explorer-url]   (run pipeline.py first; CI=true for headless)
import { writeFileSync, mkdirSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const { chromium } = createRequire(path.join(here, '../semantica/explorer/package.json'))('playwright');
const url = process.argv[2] ?? 'http://localhost:5174';
const OUT = path.join(here, 'out');
const SHOTS = path.join(OUT, 'shots');
mkdirSync(SHOTS, { recursive: true });
const ci = Boolean(process.env.CI);

const browser = await chromium.launch(ci ? {} : { channel: 'chrome', headless: false, slowMo: 200 });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const results = [];
const api = (part, method = 'POST') => (r) => r.url().includes(part) && r.request().method() === method;
const nav = (label) => page.locator('.nav-button', { hasText: label }).click();

async function caption(text) {
  await page.evaluate((t) => {
    let el = document.getElementById('qa-caption');
    if (!el) {
      el = document.createElement('div');
      el.id = 'qa-caption';
      el.style.cssText = 'position:fixed;left:50%;bottom:20px;transform:translateX(-50%);z-index:99999;max-width:80vw;' +
        'padding:10px 18px;border-radius:10px;background:#111827ee;color:#fff;font:600 15px system-ui,sans-serif;pointer-events:none';
      document.body.appendChild(el);
    }
    el.textContent = t;
  }, text).catch(() => {});
}

// Runs one feature test; a failure is recorded and the run continues with the next feature.
async function step(id, feature, steps, fn) {
  const n = String(results.length + 1).padStart(2, '0');
  console.log(`- ${n} ${feature}`);
  await caption(`Test ${n} · ${feature}`);
  const t0 = performance.now();
  const rec = { id, feature, steps, status: 'pass', ms: 0, error: null, detail: null, screenshot: `shots/${n}-${id}.png` };
  try {
    rec.detail = (await fn()) ?? null;
  } catch (err) {
    rec.status = 'fail';
    rec.error = err.message.split('\n')[0];
    console.error(`  FAIL: ${rec.error}`);
  }
  rec.ms = Math.round(performance.now() - t0);
  await caption(`Test ${n} · ${feature} · ${rec.status.toUpperCase()} in ${(rec.ms / 1000).toFixed(1)} s`);
  await page.waitForTimeout(ci ? 0 : 1200);
  try {
    await page.screenshot({ path: path.join(OUT, rec.screenshot), animations: 'disabled', timeout: 90_000 });
  } catch (err) {
    rec.screenshot = null;
    rec.screenshot_error = err.message.split('\n')[0];
    console.error(`  screenshot skipped: ${rec.screenshot_error}`);
  }
  results.push(rec);
}

async function okJson(res) {
  const body = await res.json().catch(() => ({}));
  if (!res.ok()) throw new Error(`HTTP ${res.status()} ${JSON.stringify(body).slice(0, 200)}`);
  return body;
}

await step('open', 'Open application', ['Navigate to the Explorer', 'Wait for the Ontology Hub to render'], async () => {
  await page.goto(`${url}/?ontologyTab=registry`);
  await page.getByRole('button', { name: 'Load Ontology' }).first().waitFor({ timeout: 30_000 });
});

await step('upload', 'Upload generated ontology (file upload)', ['Load Ontology → File Upload', 'Choose merged-ontology.ttl', 'Load File', 'Wait for /api/ontology/load'], async () => {
  await page.getByRole('button', { name: 'Load Ontology' }).first().click();
  await page.getByRole('button', { name: 'File Upload' }).click();
  await page.locator('input[type=file]').setInputFiles(path.join(OUT, 'merged-ontology.ttl'));
  const [res] = await Promise.all([page.waitForResponse(api('/api/ontology/'), { timeout: 60_000 }),
    page.getByRole('button', { name: 'Load File' }).click()]);
  const body = await okJson(res);
  if (!(body.nodes_added > 0)) throw new Error(`no schema nodes added: ${JSON.stringify(body)}`);
  await page.getByText(/Claims SOP Ontology/).first().waitFor({ timeout: 15_000 });
  return { nodes_added: body.nodes_added, edges_added: body.edges_added, name: body.name };
});

await step('registry', 'Browse registry and search', ['Search "Claims"', 'Verify ontology card'], async () => {
  await page.getByPlaceholder(/Search ontologies/).fill('Claims');
  await page.getByText(/Claims SOP Ontology/).first().waitFor({ timeout: 10_000 });
});

await step('editor', 'Browse ontology in the editor', ['Open Editor tab', 'Select the ontology', 'Render class graph'], async () => {
  await page.getByRole('button', { name: 'Editor', exact: true }).click();
  const select = page.locator('select').first();
  const value = await select.locator('option', { hasText: /Claims SOP/ }).first().getAttribute('value');
  if (value) await select.selectOption(value);
  await page.locator('.react-flow__node').first().waitFor({ timeout: 20_000 });
  return { rendered_nodes: await page.locator('.react-flow__node').count() };
});

await step('edit', 'Edit ontology (add class, propose change)', ['Add Class', 'Propose (saves a draft)', 'Wait for PATCH /api/ontology/draft'], async () => {
  const before = await page.locator('.react-flow__node').count();
  await page.getByRole('button', { name: 'Add Class' }).click();
  const after = await page.locator('.react-flow__node').count();
  if (after !== before + 1) throw new Error(`node count ${before} → ${after}`);
  const [res] = await Promise.all([page.waitForResponse(api('/api/ontology/draft', 'PATCH'), { timeout: 30_000 }),
    page.getByRole('button', { name: 'Propose' }).click()]);
  const body = await okJson(res);
  return { nodes_before: before, nodes_after: after, draft_id: body.draft_id ?? null };
});

await step('shacl', 'Generate SHACL shapes from the ontology', ['Open SHACL tab', 'Generate strict', 'Wait for /api/ontology/shacl/generate'], async () => {
  await page.getByRole('button', { name: 'SHACL', exact: true }).click();
  const [res] = await Promise.all([page.waitForResponse(api('/shacl/generate'), { timeout: 60_000 }),
    page.getByRole('button', { name: 'Generate strict' }).click()]);
  const body = await okJson(res);
  return { shapes: body.shape_count ?? body.shapes?.length ?? null };
});

await step('import', 'Upload SOP paragraphs, rules, claims and decisions', ['Enrich → Import', 'Choose explorer-import.json', 'Upload to Graph', 'Wait for /api/import'], async () => {
  await nav('Enrich');
  await page.locator('input[type=file]').first().setInputFiles(path.join(OUT, 'explorer-import.json'));
  const [res] = await Promise.all([page.waitForResponse(api('/api/import'), { timeout: 60_000 }),
    page.getByRole('button', { name: 'Upload to Graph' }).click()]);
  const body = await okJson(res);
  const graph = JSON.parse(readFileSync(path.join(OUT, 'explorer-import.json'), 'utf8'));
  if (body.nodes_added !== graph.nodes.length) throw new Error(`nodes_added ${body.nodes_added} != ${graph.nodes.length} in file`);
  return { nodes_added: body.nodes_added, edges_added: body.edges_added, expected_nodes: graph.nodes.length };
});

await step('dedup', 'Entity resolution (duplicate scan)', ['Enrich → Entity Resolution', 'Run Dedup Scan', 'Wait for /api/enrich/dedup'], async () => {
  await page.getByRole('button', { name: 'Entity Resolution' }).click();
  const [res] = await Promise.all([page.waitForResponse(api('/api/enrich/dedup'), { timeout: 120_000 }),
    page.getByRole('button', { name: 'Run Dedup Scan' }).click()]);
  const body = await okJson(res);
  return { total_flagged: body.total_flagged };
});

await step('sparql', 'Trace decisions to SOP paragraphs and rules (SPARQL)', ['Analyze → SPARQL Querying', 'Enter traceability query', 'Run Query'], async () => {
  await nav('Analyze');
  await page.getByRole('button', { name: 'SPARQL Querying' }).click();
  const q = `PREFIX prop: <http://semantica.local/prop/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
# Decision -> cited SOP paragraph -> rules extracted from that paragraph
SELECT ?decision ?paragraph (COUNT(?rule) AS ?rules) WHERE {
  ?d prop:cites ?p . ?d rdfs:label ?decision . ?p rdfs:label ?paragraph .
  OPTIONAL { ?rule prop:derivedFrom ?p }
} GROUP BY ?decision ?paragraph ORDER BY ?decision`;
  await page.locator('.monaco-editor').first().click();
  await page.keyboard.press('Control+A');
  await page.keyboard.insertText(q);
  const [res] = await Promise.all([page.waitForResponse(api('/api/sparql'), { timeout: 60_000 }),
    page.getByRole('button', { name: 'Run Query' }).click()]);
  const body = await okJson(res);
  if (body.error) throw new Error(body.error);
  if (!body.total) throw new Error('no rows');
  return { rows: body.total };
});

await step('decisions', 'Review claim decisions', ['Open Decisions', 'Select first decision', 'Show reasoning and chain'], async () => {
  await nav('Decisions');
  const item = page.locator('.ws-list-item').first();
  await item.waitFor({ timeout: 20_000 });
  await page.getByPlaceholder(/Filter by ID/).fill('claim_adjudication');
  await page.waitForTimeout(800);
  const count = await page.locator('.ws-list-item').count();
  if (count < 3) throw new Error(`expected 3 claim decisions, found ${count}`);
  const outcomes = await page.locator('.ws-list-item').allInnerTexts();
  await item.click();
  await page.waitForTimeout(1500);
  return { decisions_listed: count, items: outcomes.map((t) => t.replace(/\s+/g, ' ').trim()) };
});

await step('graph', 'Explore the knowledge graph', ['Open Knowledge Explorer', 'Render canvas'], async () => {
  await nav('Knowledge Explorer');
  await page.locator('canvas').first().waitFor({ timeout: 20_000 });
  await page.waitForTimeout(3000);
});

const passed = results.filter((r) => r.status === 'pass').length;
writeFileSync(path.join(OUT, 'ui-results.json'), JSON.stringify({ url, run_at: new Date().toISOString(), results }, null, 2));
console.log(`\n${passed}/${results.length} UI tests passed`);
await caption(`Done · ${passed}/${results.length} UI tests passed`);
if (passed !== results.length) process.exitCode = 1;
if (!ci) {
  console.log('The browser stays open so you can explore. Close it to end the script.');
  await page.waitForEvent('close', { timeout: 0 }).catch(() => {});
}
await browser.close().catch(() => {});
