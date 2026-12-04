import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { JapaneseRun } from './JapaneseResults';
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

