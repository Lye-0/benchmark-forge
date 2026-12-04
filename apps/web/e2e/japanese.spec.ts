import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { waitForCompletedRuns } from './run-progress';

test.setTimeout(60000);

for (const schemaMode of ['legacy', 'v2', 'v3']) {
test(`private synthetic corpus to frozen inference and independent human scoring (${schemaMode})`, async ({ page, request }) => {
  const v2 = schemaMode !== 'legacy';
  const v3 = schemaMode === 'v3';
  const corpusKey = v3 ? 'artificial@v3' : v2 ? 'artificial@v2' : 'artificial@test';
  const directory = `e2e-fixture-${schemaMode}`;
  const inbox = await (await request.get('/api/japanese/inbox')).json();
  const helper = join(process.cwd(), '..', '..', 'tests', v3 ? 'test_japanese_v3.py' : v2 ? 'test_japanese_v2.py' : 'test_japanese.py');
  execFileSync('uv', ['run', '--no-sync', '--project', '../..', 'python', '-c', 'import runpy,sys; from pathlib import Path; sys.path.insert(0,str(Path(sys.argv[1]).parent)); runpy.run_path(sys.argv[1])[sys.argv[3]](Path(sys.argv[2]))', helper, join(inbox.location, directory), v3 ? 'corpus_v3' : v2 ? 'corpus_v2' : 'write_corpus'], { env: { ...process.env, UV_CACHE_DIR: process.env.UV_CACHE_DIR || join(tmpdir(), 'forge-e2e-uv') } });
  const imported = await request.post('/api/japanese/import', { data: { directory } });
  expect(imported.ok()).toBeTruthy();
  const fixed = await request.post('/api/japanese/sets', { data: { corpus_key: corpusKey, count: 4, allow_unreviewed: true } });
  expect(fixed.ok()).toBeTruthy();
  const frozen = await fixed.json();
  const started = await request.post('/api/runs', { data: { set_id: frozen.set_id, model_ids: ['mock-reference'] } });
  const { run_ids: runIds } = await started.json();
  await waitForCompletedRuns(request, runIds);
  const runId = runIds[0];
  await page.goto('/#run/' + runId);
  await expect(page.getByText(/推論 5 \/ 5回/)).toBeVisible();
  const summary = await (await request.get(`/api/japanese/runs/${runId}`)).json();
  expect(summary.scoring_states.pending).toBe(2);
  expect(summary.by_type.single_turn.score).toBeNull();
  const log = await (await request.get(`/api/runs/${runId}/results`)).json();
  const single = log.results.find((r: { problem: { grading_type: string } }) => r.problem.grading_type === 'japanese.single_turn');
  await page.getByText(v2 ? '人手採点（0〜4、全選定軸が必須）' : '人手採点（0〜4、非該当はnull）', { exact: true }).click();
  await page.getByLabel('新規または継続する採点版ID').fill('ui-human-v1');
  await page.getByLabel('ケース番号', { exact: true }).fill(String(single.index));
  await page.getByLabel('評価者・適用軸・理由のJSON').fill(JSON.stringify({ evaluator: 'E2E synthetic reviewer', judgment: { axis_scores: v3 ? { naturalness: 4, grammar: 4, intent: 4, relevance: 4 } : { naturalness: 4, intent: 4 }, correct: null, reason: 'Artificial UI verification only', flags: [] } }));
  await page.getByRole('button', { name: '人手採点を記録' }).click();
  await expect(page.getByLabel('採点結果の版')).toHaveValue('ui-human-v1');
  await expect(page.getByRole('row').filter({ hasText: '単発会話 ST' })).toContainText('100.0%');
  if (v3) {
    await page.getByLabel('新規または継続する採点版ID').fill('ui-human-v2');
    await page.getByRole('button', { name: '人手採点を記録' }).click();
    await expect(page.getByLabel('採点結果の版')).toHaveValue('ui-human-v2');
    await page.getByRole('combobox', { name: '比較先の採点版', exact: true }).selectOption('ui-human-v1');
    await page.getByRole('button', { name: '一致度を比較' }).click();
    await expect(page.getByRole('heading', { name: '同じ回答の採点者比較' }).locator('..')).toContainText('"exact_agreement": 1');
    await page.getByText('軸・カテゴリ・難易度・知識依存度・履歴長', { exact: true }).click();
    await expect(page.getByText('"language_only"', { exact: false }).first()).toBeVisible();
  }
  const exported = await request.get(`/api/runs/${runId}/archive`);
  expect(await exported.text()).toContain('japanese_judgment');
  expect(await exported.text()).toContain('Artificial UI verification only');
});

}

test('full Japanese corpus is selected in the ordinary category tree', async ({ page, request }) => {
  const releases = await (await request.get('/api/japanese/repository')).json();
  const current = releases.find((entry: { default: boolean }) => entry.default);
  expect(current).toBeTruthy();
  const corpora = await (await request.get('/api/japanese/corpora')).json();
  const imported = corpora.find((entry: { key: string }) => entry.key === current.key);
  const logicalCount = current.count;
  const inferenceCount = logicalCount + imported.report.types.minimal_pair;
  expect(logicalCount).toBeGreaterThan(0);
  await page.goto('/#new');
  await expect(page.getByRole('heading', { name: '新しいベンチマーク', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '日本語会話評価', exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: '選択をすべて解除', exact: true }).click();
  await page.getByRole('checkbox', { name: '日本語能力', exact: true }).check();
  await page.getByLabel('問題数', { exact: true }).fill(String(logicalCount));
  await page.route('**/api/sets', async route => { await new Promise(resolve => setTimeout(resolve, 6000)); await route.continue(); });
  const ready = page.waitForResponse(r => r.url().endsWith('/api/sets') && r.request().method() === 'POST', { timeout: 30000 });
  await page.getByRole('button', { name: '問題セットを確定する' }).click();
  const response = await ready;
  expect(response.ok()).toBeTruthy();
  expect(await response.json()).toMatchObject({ logical_count: logicalCount, count: inferenceCount, fixed_count: inferenceCount });
  await expect(page.getByText(new RegExp(`${logicalCount}問 · ${inferenceCount}回の推論`))).toBeVisible();
});

for (const width of [1440, 390]) {
  test(`Japanese and ordinary categories share one run at ${width}px`, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.goto('/#new');
    await page.getByRole('button', { name: '選択をすべて解除', exact: true }).click();
    await page.locator('label.generator').filter({ hasText: 'math.expression' }).getByRole('checkbox').check();
    await page.getByRole('checkbox', { name: '日本語能力', exact: true }).check();
    await page.getByLabel('問題数', { exact: true }).fill('10');
    await page.screenshot({ path: `/tmp/combined-selection-${width}.png`, fullPage: true });
    const ready = page.waitForResponse(r => r.url().endsWith('/api/sets') && r.request().method() === 'POST', { timeout: 30000 });
    await page.getByRole('button', { name: '問題セットを確定する' }).click();
    expect((await ready).ok()).toBeTruthy();
    await expect(page.getByRole('heading', { name: '確定した問題セット' })).toBeVisible();
    const started = page.waitForResponse(r => r.url().endsWith('/api/runs') && r.request().method() === 'POST');
    await page.getByRole('button', { name: '選択した1モデルの評価を開始' }).click();
    const { run_ids: ids } = await (await started).json();
    await waitForCompletedRuns(request, ids);
    const report = await (await request.get(`/api/runs/${ids[0]}`)).json();
    expect(report.by_category['01'].total).toBeGreaterThan(0);
    expect(report.japanese.inference_count).toBeGreaterThan(0);
    expect(report.accuracy).toBe(1);
    expect(report.japanese.scoring_states.pending).toBeGreaterThan(0);
    await expect(page.getByRole('heading', { name: '日本語能力：推論と採点の進捗' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)).toBe(false);
    await page.screenshot({ path: `/tmp/combined-japanese-${width}.png`, fullPage: true });
    await page.goto('/#japanese');
    await expect(page.getByRole('heading', { name: '新しいベンチマーク', exact: true })).toBeVisible();
  });
}
