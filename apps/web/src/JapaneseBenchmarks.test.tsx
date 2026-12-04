import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { JapaneseBenchmarks, JapaneseRun } from './JapaneseBenchmarks';
import { api } from './api';
import type { Model, Run } from './types';
vi.mock('./api', async () => ({ ...await vi.importActual('./api'), api: vi.fn() }));
const mocked = vi.mocked(api);
afterEach(() => cleanup());
const model = { model_id: 'mock-reference', name: 'Mock diagnostic', backend: 'mock', capabilities: { available: true } } as Model;
beforeEach(() => { mocked.mockReset(); mocked.mockImplementation(async path => {
  if (path === '/japanese/repository') return [] as never;
  if (path === '/japanese/inbox') return { directories: ['pilot'], location: '/private/inbox' } as never;
  if (path === '/japanese/corpora') return [{ key: 'pilot@v1', report: { count: 100, human_reviewed: 0, types: { single_turn: 25 }, categories: { daily_conversation: 25 }, near_duplicate_candidates: 0 } }] as never;
  return {} as never;
}); });
it('freezes evaluation-only unreviewed preview explicitly, then starts the frozen set', async () => {
  const created = vi.fn();
  render(<JapaneseBenchmarks models={[model]} onCreated={created} onError={vi.fn()}/>);
  await screen.findByRole('option', { name: 'pilot@v1' });
  fireEvent.change(screen.getByLabelText('コーパス版'), { target: { value: 'pilot@v1' } });
  expect(screen.getByText(/人手確認の記録 0件/)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText(/人手未確認の試作を含める/));
  mocked.mockImplementation(async (path, body) => {
    if (path === '/japanese/sets') {
      expect(body).toMatchObject({ corpus_key: 'pilot@v1', count: 100, seed: 42, allow_unreviewed: true });
      return { set_id: 'set-fixed', set_hash: 'abc', logical_count: 100, inference_count: 125, sample: [{ prompt: 'public' }], warnings: [] } as never;
    }
    if (path === '/runs') { expect(body).toEqual({ set_id: 'set-fixed', model_ids: ['mock-reference'] }); return { run_ids: ['run-test'] } as never; }
    return {} as never;
  });
  fireEvent.click(screen.getByRole('button', { name: '抽出・固定する' }));
  await screen.findByText('100件 · 125回の推論');
  fireEvent.click(screen.getByLabelText('Mock diagnostic'));
  fireEvent.click(screen.getByRole('button', { name: '評価を開始' }));
  await waitFor(() => expect(created).toHaveBeenCalledWith(['run-test']));
});
it('displays import errors without offering a frozen evaluation', async () => {
  const error = vi.fn();
  render(<JapaneseBenchmarks models={[]} onCreated={vi.fn()} onError={error}/>);
  await screen.findByRole('option', { name: 'pilot' });
  fireEvent.change(screen.getByLabelText('取り込むローカルフォルダー'), { target: { value: 'pilot' } });
  mocked.mockRejectedValueOnce(new Error('検証失敗（内容は非表示）'));
  fireEvent.click(screen.getByRole('button', { name: '検証して取り込む' }));
  await waitFor(() => expect(error).toHaveBeenCalledWith('検証失敗（内容は非表示）'));
  expect(screen.queryByRole('button', { name: '評価を開始' })).not.toBeInTheDocument();
});
it('keeps pending quality separate from strict accuracy and warns before export', async () => {
  mocked.mockImplementation(async path => {
    if (path === '/japanese/repository') return [] as never;
    if (path.startsWith('/japanese/runs/')) return { edition: 'rule', editions: ['rule'], logical_count: 2, inference_count: 2, scoring_coverage: .5, scoring_states: { pending: 1, scored: 1 }, by_type: { single_turn: { assigned: 1, scored: 0, coverage: 0, observed_quality: null, strict_accuracy: null, partial_score: null } }, by_category: {}, by_band: {}, axes: {}, warning: 'Preview・未校正' } as never;
    if (path.includes('/results')) return { results: [] } as never;
    if (path === '/models') return [] as never;
    return {} as never;
  });
  render(<JapaneseRun run={{ id: 'run-test', revision: 0, completed: 2, total: 2, status: 'completed', model, test_only: true } as Run} refresh={vi.fn()} onError={vi.fn()}/>);
  await screen.findByText('Preview・未校正');
  expect(screen.getByText(/採点率 50.0%/)).toBeInTheDocument();
  expect(screen.getByRole('columnheader', { name: '品質平均（採点済み）' })).toBeInTheDocument();
  expect(screen.getByRole('columnheader', { name: '厳格正答率（全割当）' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'jsonl' })).toHaveAttribute('href', '/api/runs/run-test/export/jsonl');
  expect(screen.getByText(/公開しないでください/)).toBeInTheDocument();
});

it('explains the version 1.1 requirement to score every selected axis', async () => {
  mocked.mockImplementation(async path => {
    if (path === '/japanese/repository') return [] as never;
    if (path.startsWith('/japanese/runs/')) return { rubric_version: '1.1.0', edition: 'rule', editions: ['rule'], logical_count: 1, inference_count: 1, scoring_coverage: 0, scoring_states: { pending: 1 }, by_type: {}, by_category: {}, by_band: {}, axes: {}, warning: 'Preview' } as never;
    if (path.includes('/results')) return { results: [] } as never;
    if (path === '/models') return [] as never;
    return {} as never;
  });
  render(<JapaneseRun run={{ id: 'run-v2', revision: 0, completed: 1, total: 1, status: 'completed', model, test_only: true } as Run} refresh={vi.fn()} onError={vi.fn()}/>);
  await screen.findByText('人手採点（0〜4、全選定軸が必須）');
  expect(screen.getByText(/N\/Aやnullで低い点の軸を除外できません/)).toBeInTheDocument();
});

it('discards stale comparisons after selection changes and scoring mutations', async () => {
  let resolveComparison: (value: unknown) => void = () => {};
  let pending = true;
  mocked.mockImplementation(async path => {
    if (path.includes('/judge-comparison')) {
      if (pending) return new Promise(resolve => { resolveComparison = resolve; }) as never;
      return { marker: 'CURRENT_COMPARISON' } as never;
    }
    if (path.includes('/scores/')) return {} as never;
    if (path === '/japanese/repository') return [] as never;
    if (path.startsWith('/japanese/runs/')) return { rubric_version: '1.2.0', edition: 'rule', editions: ['rule','a','b','c'], logical_count: 1, inference_count: 1, scoring_coverage: 1, scoring_states: { scored: 1 }, by_type: {}, by_category: {}, by_band: {}, axes: {}, warning: 'Preview' } as never;
    if (path.includes('/results')) return { results: [] } as never;
    if (path === '/models') return [] as never;
    return {} as never;
  });
  render(<JapaneseRun run={{ id: 'run-v3', revision: 0, completed: 1, total: 1, status: 'completed', model, test_only: true } as Run} refresh={vi.fn()} onError={vi.fn()}/>);
  await screen.findAllByRole('option', { name: 'a' });
  fireEvent.change(screen.getByLabelText('採点結果の版'), { target: { value: 'a' } });
  fireEvent.change(screen.getByRole('combobox', { name: '比較先の採点版' }), { target: { value: 'b' } });
  fireEvent.click(screen.getByRole('button', { name: '一致度を比較' }));
  await waitFor(() => expect(mocked).toHaveBeenCalledWith(expect.stringContaining('left=a&right=b')));
  fireEvent.change(screen.getByRole('combobox', { name: '比較先の採点版' }), { target: { value: 'c' } });
  await act(async () => { pending = false; resolveComparison({ marker: 'STALE_COMPARISON' }); });
  expect(screen.queryByText(/STALE_COMPARISON/)).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole('button', { name: '一致度を比較' })).not.toBeDisabled());
  fireEvent.click(screen.getByRole('button', { name: '一致度を比較' }));
  await screen.findByText(/CURRENT_COMPARISON/);
  fireEvent.click(screen.getByText('人手採点（0〜4、全選定軸が必須）'));
  fireEvent.change(screen.getByLabelText('新規または継続する採点版ID'), { target: { value: 'new-edition' } });
  fireEvent.click(screen.getByRole('button', { name: '人手採点を記録' }));
  await waitFor(() => expect(screen.queryByText(/CURRENT_COMPARISON/)).not.toBeInTheDocument());
});

it('imports the bundled version without an inbox copy and selects its count', async () => {
  let imported = false;
  mocked.mockImplementation(async (path, body) => {
    if (path === '/japanese/repository') return [{ key: 'ja-expanded@0.1.0', count: 1000, schema_version: '1.2.0', default: true }] as never;
    if (path === '/japanese/inbox') return { directories: [], location: '/local/inbox' } as never;
    if (path === '/japanese/repository/import') {
      expect(body).toEqual({ corpus_key: 'ja-expanded@0.1.0' });
      imported = true;
      return {} as never;
    }
    if (path === '/japanese/corpora') return imported ? [{ key: 'ja-expanded@0.1.0', report: { count: 1000, human_reviewed: 0, types: {}, categories: {}, near_duplicate_candidates: 0 } }] as never : [] as never;
    return {} as never;
  });
  render(<JapaneseBenchmarks models={[]} onCreated={vi.fn()} onError={vi.fn()}/>);
  await screen.findByRole('option', { name: 'ja-expanded@0.1.0 · 1000件' });
  fireEvent.click(screen.getByRole('button', { name: '同梱データセットを取り込む' }));
  await waitFor(() => expect(screen.getByLabelText('コーパス版')).toHaveValue('ja-expanded@0.1.0'));
  expect(screen.getByLabelText('抽出件数', { exact: true })).toHaveValue(1000);
  expect(screen.getByLabelText(/人手未確認の試作を含める/)).not.toBeChecked();
});
