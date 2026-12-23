import { test, expect } from '@playwright/test';
import { readFileSync, writeFileSync } from 'node:fs';
import { once } from 'node:events';
import { spawn, spawnSync } from 'node:child_process';
import { runtime } from './support/server.js';

const env = { ...process.env, DJANGO_SETTINGS_MODULE: 'backstory.settings', BACKSTORY_WIKI_ROOT: `${runtime}/wiki`, BACKSTORY_DATA_DIR: `${runtime}/data`, BACKSTORY_IDENTITY_PATH: '.backstory-marker', BACKSTORY_COOKIE_MODE: 'localhost', BACKSTORY_ALLOWED_HOSTS: 'localhost,127.0.0.1' };
async function login(page, tools = false) {
  if (tools) await page.addInitScript(() => {
    window.registeredWikiTools = {};
    Object.defineProperty(document, 'modelContext', { value: { registerTool(tool) { window.registeredWikiTools[tool.name] = tool; } } });
  });
  await page.goto('/accounts/login/');
  await page.getByLabel('Username', { exact: true }).fill('slice');
  await page.getByLabel('Password', { exact: true }).fill('synthetic-slice-browser-only');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
}
async function indexFixture() {
  const indexed = spawnSync('.venv/bin/python', ['-c', "import django; django.setup(); from indexing.queue import request_scan; from indexing.worker import run_batch; request_scan('verify')\nfor n in range(2000):\n r=run_batch(now=10000000000+n)\n if not r.pending: break\nelse: raise SystemExit(9)"], { env, encoding: 'utf8' });
  expect(indexed.status, indexed.stderr).toBe(0);
}
// Sample the composited screenshot, including labels and overlays. Projected
// coordinates locate each node even when the simulation is still settling.
async function rendered(map, info, name) {
  const points = await map.evaluate(el => ['Other.md', 'Slice.md'].map(path => el.graphView.projected.get(path)));
  const png = await map.screenshot({ path: info.outputPath(name + '.png') });
  return map.evaluate(async (_, { points, image }) => {
    const bitmap = await createImageBitmap(new Blob([Uint8Array.fromBase64(image)], { type: 'image/png' }));
    const ctx = new OffscreenCanvas(64, 64).getContext('2d');
    return points.map(({ x, y }) => {
      ctx.drawImage(bitmap, Math.round(x) - 32, Math.round(y) - 32, 64, 64, 0, 0, 64, 64);
      const pixels = ctx.getImageData(0, 0, 64, 64).data;
      let bright = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        if (pixels[i] + pixels[i + 1] + pixels[i + 2] > 450) bright++;
      }
      return bright;
    });
  }, { points, image: png.toString('base64') });
}
function expectGlow(before, during) {
  expect(during[0] - before[0]).toBeGreaterThan(80);
  expect(Math.abs(during[1] - before[1])).toBeLessThan(40);
}
test('real note page read and confirmed save pulse only the matching node in the already-open graph', async ({ page, context }, info) => {
  test.setTimeout(60000);
  await indexFixture(); await login(page); await page.goto('/notes/Slice.md');
  await expect(page.locator('[data-editor-readiness]')).toContainText('Ready');
  await page.evaluate(() => document.dispatchEvent(new Event('backstory:open-graph')));
  const panel = page.locator('[data-graph-dialog]'), map = panel.locator('[data-graph-map]');
  await expect(panel.locator('[data-graph-summary]')).toContainText('2 notes');
  const paths = await map.evaluate(el => el.graphView.data.nodes.map(node => node.path));
  expect(paths).toContain('Other.md');
  const beforeMetadataRefresh = await map.evaluate(el => [...el.graphView.activityTimes]);
  await panel.locator('[data-graph-toggle="controls"]').click();
  await panel.locator('[data-graph-refresh]').click();
  await expect(panel.locator('[data-graph-summary]')).toContainText('Complete');
  expect(await map.evaluate(el => [...el.graphView.activityTimes])).toEqual(beforeMetadataRefresh);
  await panel.locator('[data-graph-overlay="controls"] [data-graph-dismiss]').click();
  const baseline = await rendered(map, info, 'idle');
  const reader = await context.newPage(); await login(reader, true); await reader.goto('/notes/Other.md');
  await expect(reader.locator('[data-editor-readiness]')).toContainText('Ready');
  await expect.poll(() => map.evaluate(el => [...el.graphView.activityTimes.keys()])).toEqual(['Other.md']);
  expectGlow(baseline, await rendered(map, info, 'read'));
  await page.waitForTimeout(1900);
  await expect.poll(() => map.evaluate(el => el.graphView.activityTimes.has('Other.md')), { timeout: 2000 }).toBe(false);
  expect((await rendered(map, info, 'decayed'))[0]).toBeLessThan(baseline[0] + 40);

  const webmcpRead = await reader.evaluate(async () => JSON.parse(await window.registeredWikiTools.read_note.execute({ path: 'Other.md' })));
  expect(webmcpRead.state).toBe('ok');
  await expect.poll(() => map.evaluate(el => el.graphView.activityTimes.has('Other.md'))).toBe(true);
  expectGlow(baseline, await rendered(map, info, 'webmcp'));
  const firstWebmcpTime = await map.evaluate(el => el.graphView.activityTimes.get('Other.md'));
  const repeatedRead = await reader.evaluate(async () => JSON.parse(await window.registeredWikiTools.read_note.execute({ path: 'Other.md' })));
  expect(repeatedRead.state).toBe('ok');
  expect(await map.evaluate(el => el.graphView.activityTimes.size)).toBe(1);
  expect(await map.evaluate(el => el.graphView.activityTimes.get('Other.md'))).toBeGreaterThanOrEqual(firstWebmcpTime);
  await page.waitForTimeout(1900);
  await expect.poll(() => map.evaluate(el => el.graphView.activityTimes.has('Other.md')), { timeout: 2000 }).toBe(false);

  const cursor = (await (await page.request.get('/tools/graph/activity/')).json()).cursor;
  await reader.locator('[data-markdown-editor]').evaluate(el => el.markdownEditor.setSource('# Other updated\n\n[[Slice]]\n'));
  await reader.locator('[data-save]').click();
  await expect(reader.locator('[data-editor-status]')).toContainText('Saved.');
  await expect.poll(() => {
    const node = map.evaluate(el => el.graphView.activityTimes.get('Other.md'));
    return node;
  }).toBeTruthy();
  expectGlow(baseline, await rendered(map, info, 'save'));
  expect(await map.evaluate(el => [...el.graphView.activityTimes.keys()])).toEqual(['Other.md']);
  await indexFixture();
  const feed = await page.request.get('/tools/graph/activity/', { params: { after: cursor } });
  expect((await feed.json()).paths).toEqual([]);
  await expect.poll(() => map.evaluate(el => el.graphView.activityTimes.size)).toBe(0);
  const failedRead = await reader.evaluate(async () => JSON.parse(await window.registeredWikiTools.read_note.execute({ path: 'Missing activity.md' })));
  expect(failedRead.reason_code).toBe('not_found');
  expect(await map.evaluate(el => el.graphView.activityTimes.size)).toBe(0);

  await page.emulateMedia({ reducedMotion: 'reduce' }); await page.keyboard.press('Escape');
  await page.evaluate(() => document.dispatchEvent(new Event('backstory:open-graph')));
  await expect(panel.locator('[data-graph-summary]')).toContainText('Complete');
  expect(await map.evaluate(el => el.graphView.activityTimes.size)).toBe(0);
  const noteRead = reader.waitForResponse(response => response.url().includes('/notes/Other.md') && response.status() === 200);
  await reader.reload(); await expect(reader.locator('[data-editor-readiness]')).toContainText('Ready');
  expect((await noteRead).status()).toBe(200);
  await page.waitForTimeout(100);
  expect(await map.evaluate(el => el.graphView.activityTimes.size)).toBe(0);
  await reader.close();
});

for (const transport of ['native MCP stdio', 'native watcher']) {
  test(transport + ' lights the matching node in a live graph', async ({ page }, info) => {
    const stdio = transport === 'native MCP stdio';
    if (stdio) {
      const sdk = spawnSync('.venv/bin/python', ['-c', "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('mcp') else 42)"]);
      test.skip(sdk.status === 42, 'Requires the optional native-mcp SDK');
      expect(sdk.status).toBe(0);
    } else test.skip(process.platform !== 'linux', 'Requires Linux inotify');
    test.setTimeout(60000);
    await indexFixture(); await login(page); await page.goto('/notes/Slice.md');
    await expect(page.locator('[data-editor-readiness]')).toContainText('Ready');
    const ready = page.waitForResponse(response => response.url().includes('/tools/graph/activity/?after=') && response.ok());
    await page.evaluate(() => document.dispatchEvent(new Event('backstory:open-graph')));
    await ready;
    const dismiss = page.locator('[data-graph-dialog] [data-graph-overlay]:visible [data-graph-dismiss]').first();
    if (await dismiss.isVisible()) await dismiss.click();
    const map = page.locator('[data-graph-dialog] [data-graph-map]');
    const target = env.BACKSTORY_WIKI_ROOT + '/Other.md', original = readFileSync(target);
    const active = () => map.evaluate(el => [...el.graphView.activityTimes.keys()]);
    const baseline = await rendered(map, info, 'idle');
    let worker, nativeExit;
    try {
      if (stdio) {
        const native = spawn('.venv/bin/python', ['-c', `
import asyncio, json, os
from tests.native.test_stdio import parameters, stdio_client, ClientSession
async def save():
    server = parameters(os.environ['BACKSTORY_WIKI_ROOT'], os.environ['BACKSTORY_DATA_DIR'], dict(os.environ))
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        args = {'path': 'Other.md'}
        note = await client.call_tool('read_note', args)
        args.update(source='# Pepper\\n\\n[[Slice]]\\n', revision=json.loads(note.content[0].text)['revision'])
        result = await client.call_tool('save_note', args)
        assert json.loads(result.content[0].text)['state'] == 'saved'
asyncio.run(save())`], { env, stdio: 'inherit' });
        nativeExit = once(native, 'exit');
      } else {
        worker = spawn('.venv/bin/python', ['manage.py', 'run_indexer'], { env, stdio: 'inherit' });
        await expect.poll(async () => {
          const status = await (await page.request.get('/index/status/')).json();
          return [status.watcher_mode, status.watcher_health, status.state];
        }, { timeout: 10000 }).toEqual(['native', 'healthy', 'ready']);
        writeFileSync(target, '# External edit\n\n[[Slice]]\n');
      }
      await expect.poll(active, { intervals: [100], timeout: 15000 }).toEqual(['Other.md']);
      expectGlow(baseline, await rendered(map, info, 'pulse'));
      if (nativeExit) expect((await nativeExit)[0]).toBe(0);
      await expect.poll(active).toEqual([]);
      expect((await rendered(map, info, 'decayed'))[0]).toBeLessThan(baseline[0] + 40);
    } finally {
      if (worker && worker.exitCode === null && worker.signalCode === null) {
        const stopped = once(worker, 'exit');
        worker.kill();
        await stopped;
      }
      writeFileSync(target, original);
      await indexFixture();
    }
  });
}

test('first activity poll retries a transient failure from the snapshot cursor', async ({ page }) => {
  await indexFixture(); await login(page); await page.goto('/notes/Slice.md');
  await expect(page.locator('[data-editor-readiness]')).toContainText('Ready');
  const attempts = [];
  await page.route('**/tools/graph/activity/**', route => {
    attempts.push(new URL(route.request().url()).searchParams.get('after'));
    return attempts.length === 1 ? route.abort() : route.continue();
  });
  const snapshot = page.waitForResponse(response => response.url().includes('/tools/graph/snapshot/'));
  await page.evaluate(() => document.dispatchEvent(new Event('backstory:open-graph')));
  const { activity_cursor } = await (await snapshot).json();
  await expect.poll(() => attempts.length).toBeGreaterThanOrEqual(2);
  expect(activity_cursor).toBeTruthy();
  expect(attempts.slice(0, 2)).toEqual([activity_cursor, activity_cursor]);
});

test('graphics retry starts activity polling from the loaded snapshot', async ({ page }) => {
  await indexFixture(); await login(page); await page.goto('/notes/Slice.md');
  await expect(page.locator('[data-editor-readiness]')).toContainText('Ready');
  const polls = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname === '/tools/graph/activity/') polls.push(url.searchParams.get('after'));
  });
  const snapshot = page.waitForResponse(response => response.url().includes('/tools/graph/snapshot/'));
  await page.evaluate(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (type, ...args) {
      if (type === '2d') {
        HTMLCanvasElement.prototype.getContext = original;
        throw new Error('Temporary canvas failure');
      }
      return original.call(this, type, ...args);
    };
    document.dispatchEvent(new Event('backstory:open-graph'));
  });
  const { activity_cursor } = await (await snapshot).json();
  const panel = page.locator('[data-graph-dialog]');
  await expect(panel.locator('[data-graph-summary]')).toContainText('Complete');
  expect(polls).toEqual([]);
  await panel.locator('[data-graph-toggle="controls"]').click();
  await panel.locator('[data-graph-graphics-retry]').click();
  await expect(panel.locator('[data-graph-map]')).toBeVisible();
  await expect.poll(() => polls[0]).toBe(activity_cursor);
});
