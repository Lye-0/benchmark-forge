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
  await page.goto('/#japanese');
  await expect(page.getByRole('heading', { name: '日本語会話能力' })).toBeVisible();
  await page.getByText('追加のローカルコーパス（任意）', { exact: true }).click();
  await page.getByLabel('取り込むローカルフォルダー').selectOption(directory);
  await page.getByRole('button', { name: '検証して取り込む' }).click();
  await expect(page.getByLabel('コーパス版').getByRole('option', { name: corpusKey })).toBeAttached();
  await page.getByLabel('コーパス版').selectOption(corpusKey);
  await page.getByLabel('抽出件数', { exact: true }).fill('4');
  await page.getByLabel('人手未確認の試作を含める', { exact: false }).check();
  await page.getByRole('button', { name: '抽出・固定する' }).click();
  await expect(page.getByRole('status')).toContainText('4件 · 5回の推論');
  await page.getByLabel('Mock / 参照ソルバー', { exact: true }).check();
  const started = page.waitForResponse(r => r.url().endsWith('/api/runs') && r.request().method() === 'POST');
  await page.getByRole('button', { name: '評価を開始', exact: true }).click();
  const startedResponse = await started;
  expect(startedResponse.ok()).toBeTruthy();
  const { run_ids: runIds } = await startedResponse.json();
  await waitForCompletedRuns(request, runIds);
  await expect(page.getByText(/推論 5 \/ 5回/)).toBeVisible();
  const runId = page.url().split('#run/')[1].split('?')[0];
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

test('cloned repository immediately offers the full corpus without import', async ({ page, request }) => {
  const response = await request.get('/api/japanese/repository');
  expect(response.ok()).toBeTruthy();
  expect((await response.json()).map((r: { count: number }) => r.count)).toEqual([100, 100, 1000]);
  await page.goto('/#japanese');
  await expect(page.getByRole('button', { name: '同梱データセットを取り込む' })).toHaveCount(0);
  await expect(page.getByLabel('コーパス版')).toHaveValue('ja-expanded@0.1.0');
  await expect(page.getByLabel('抽出件数', { exact: true })).toHaveValue('1000');
  await page.getByLabel('人手未確認の試作を含める', { exact: false }).check();
  // Persisting 1,150 cases is backend work, separate from UI rendering time.
  // Exercise that distinction on fast local PCs too.
  await page.route('**/api/japanese/sets', async route => {
    await new Promise(resolve => setTimeout(resolve, 6000));
    await route.continue();
  });
  const frozenReady = page.waitForResponse(
    r => r.url().endsWith('/api/japanese/sets') && r.request().method() === 'POST',
    { timeout: 30000 },
  );
  await page.getByRole('button', { name: '抽出・固定する' }).click();
  const frozenResponse = await frozenReady;
  expect(frozenResponse.ok()).toBeTruthy();
  expect(await frozenResponse.json()).toMatchObject({ logical_count: 1000, inference_count: 1150 });
  await expect(page.getByRole('status')).toContainText('1000件 · 1150回の推論');
});
