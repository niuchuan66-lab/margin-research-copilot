import { API_BASE } from './client'
import type {
  Anchor,
  AnswerResponse,
  Block,
  ChartResponse,
  DedupActionResponse,
  DedupCandidate,
  DiscoveryHit,
  FigureResponse,
  FutureWorkResponse,
  GraphResponse,
  HealthResponse,
  OutlineItem,
  OutlineResponse,
  Paper,
  PaperSummary,
  ParseJob,
  ReferenceItem,
  TextTranslationResponse,
  TranslatedBlock,
  TranslationJob,
  TopicSubscription,
  ReferenceResolution,
  UploadResponse,
  VersionDiffResponse,
} from '@/types'

import { apiFetch } from './client'

export const api = {
  health: (deep = false) => apiFetch<HealthResponse>(deep ? '/health?deep=true' : '/health'),

  listPapers: () => apiFetch<PaperSummary[]>('/papers'),
  getPaper: (paperId: string, includeBlocks = true) =>
    apiFetch<Paper>(`/papers/${paperId}?include_blocks=${includeBlocks}`),
  pageBlocks: (paperId: string, page: number, signal?: AbortSignal) =>
    apiFetch<Block[]>(`/papers/${paperId}/blocks?page=${page}`, { signal }),
  uploadPaper: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return apiFetch<UploadResponse>('/papers', { method: 'POST', body: form })
  },
  parsePaper: (paperId: string) =>
    apiFetch<ParseJob>(`/papers/${paperId}/parse`, { method: 'POST' }),
  parseStatus: (paperId: string) =>
    apiFetch<ParseJob>(`/papers/${paperId}/parse-status`),
  resolveDedup: (
    paperId: string,
    action: 'replace' | 'keep',
    candidateId?: string,
  ) =>
    apiFetch<DedupActionResponse>(`/papers/${paperId}/dedup`, {
      method: 'POST',
      body: JSON.stringify({
        action,
        candidate_id: candidateId ?? null,
      }),
    }),
  paperVersions: (paperId: string) =>
    apiFetch<DedupCandidate[]>(`/papers/${paperId}/versions`),
  paperDiff: (newId: string, oldId: string) =>
    apiFetch<VersionDiffResponse>(`/papers/${newId}/diff/${oldId}`),
  deletePaper: (paperId: string) =>
    apiFetch<{ deleted: boolean }>(`/papers/${paperId}/delete`, { method: 'POST' }),
  paperFileUrl: (paperId: string) => `${API_BASE}/papers/${paperId}/file`,

  ask: (question: string, paperIds: string[], topK = 6) =>
    apiFetch<AnswerResponse>('/qa/ask', {
      method: 'POST',
      body: JSON.stringify({ question, paper_ids: paperIds, top_k: topK }),
    }),

  anchors: (paperId: string) => apiFetch<Anchor[]>(`/reader/${paperId}/anchors`),
  readerOutline: (paperId: string) =>
    apiFetch<OutlineItem[]>(`/reader/${paperId}/outline`),
  readerReferences: (paperId: string) =>
    apiFetch<ReferenceItem[]>(`/reader/${paperId}/references`),
  rebuildReferences: (paperId: string) => apiFetch<{count: number; gaps: number[]; repairs: unknown[]}>(`/reader/${paperId}/references/rebuild`, { method: 'POST' }),
  translate: (paperId: string, blockIds: string[], targetLang = 'zh-CN') =>
    apiFetch<TranslatedBlock[]>('/reader/translate', {
      method: 'POST',
      body: JSON.stringify({
        paper_id: paperId,
        block_ids: blockIds,
        target_lang: targetLang,
      }),
    }),
  translateText: (text: string, targetLang = 'zh-CN') =>
    apiFetch<TextTranslationResponse>('/reader/translate-text', {
      method: 'POST',
      body: JSON.stringify({ text, target_lang: targetLang }),
    }),

  translateWhole: (paperId: string, targetLang: string) =>
    apiFetch<TranslationJob>(`/reader/${paperId}/translation-jobs`, {
      method: 'POST', body: JSON.stringify({ target_lang: targetLang }),
    }),
  translationJob: (jobId: string, page: number) =>
    apiFetch<TranslationJob>(`/reader/translation-jobs/${jobId}?page=${page}`),
  cancelTranslation: (jobId: string) =>
    apiFetch<TranslationJob>(`/reader/translation-jobs/${jobId}/cancel`, { method: 'POST' }),
  translatedPage: (paperId: string, page: number, language: string, signal?: AbortSignal) =>
    apiFetch<TranslatedBlock[]>(`/reader/${paperId}/translations?page=${page}&target_lang=${encodeURIComponent(language)}`, { signal }),
  translationExportUrl: (jobId: string, format: 'markdown' | 'html') =>
    `${API_BASE}/reader/translation-jobs/${jobId}/export?format=${format}`,
  enrichPage: (paperId: string, page: number) =>
    apiFetch<{ page: number; blocks: Block[]; metadata: Record<string, unknown> }>(`/reader/${paperId}/structure?page=${page}`, { method: 'POST' }),

  discovery: (query: string, source: 'arxiv' | 'openalex' = 'arxiv', limit = 10) =>
    apiFetch<DiscoveryHit[]>('/discovery/search', {
      method: 'POST',
      body: JSON.stringify({ query, source, limit }),
    }),
  recommend: (paperIds: string[], limit = 8, userId = 'default') =>
    apiFetch<DiscoveryHit[]>('/discovery/recommend', {
      method: 'POST',
      body: JSON.stringify({ paper_ids: paperIds, limit, user_id: userId }),
    }),
  discoveryFeedback: (userId: string, title: string, vote: number) =>
    apiFetch('/discovery/feedback', { method: 'POST', body: JSON.stringify({ user_id: userId, title, vote }) }),
  subscriptions: (userId: string) => apiFetch<TopicSubscription[]>(`/discovery/subscriptions?user_id=${userId}`),
  subscribeTopic: (userId: string, query: string, intervalHours: number) =>
    apiFetch<TopicSubscription>('/discovery/subscriptions', { method: 'POST', body: JSON.stringify({ user_id: userId, query, interval_hours: intervalHours }) }),
  refreshTopic: (id: string, userId: string) => apiFetch<TopicSubscription>(`/discovery/subscriptions/${id}/refresh?user_id=${userId}`, { method: 'POST' }),
  deleteTopic: (id: string, userId: string) => apiFetch(`/discovery/subscriptions/${id}/cancel?user_id=${userId}`, { method: 'POST' }),
  resolveReferences: (paperId: string) => apiFetch<{ items: ReferenceResolution[]; filtered_without_body_evidence: number }>(`/discovery/references/${paperId}/resolve`, { method: 'POST' }),
  importDiscovery: (hit: DiscoveryHit) => apiFetch<{ summary: string; paper_id: string }>('/discovery/import', { method: 'POST', body: JSON.stringify({ title: hit.title, arxiv_id: hit.arxiv_id }) }),

  buildGraph: (paperIds: string[] = []) =>
    apiFetch<GraphResponse>('/graph/build', {
      method: 'POST',
      body: JSON.stringify({ paper_ids: paperIds }),
    }),
  survey: (graphId: string) =>
    apiFetch<{ graph_id: string; markdown: string }>(`/graph/${graphId}/survey`, {
      method: 'POST',
    }),
  futureWork: (graphId: string, validate = false) =>
    apiFetch<FutureWorkResponse>(`/graph/${graphId}/future-work?validate=${validate}`, {
      method: 'POST',
    }),

  writingOutline: (idea: string, paperIds: string[] = [], language: 'zh' | 'en' = 'zh') =>
    apiFetch<OutlineResponse>('/writing/outline', {
      method: 'POST',
      body: JSON.stringify({ idea, paper_ids: paperIds, language }),
    }),
  figure: (kind: 'mermaid' | 'graphviz' | 'tikz' | 'matplotlib', spec: string) =>
    apiFetch<FigureResponse>('/writing/figure', {
      method: 'POST',
      body: JSON.stringify({ kind, spec }),
    }),
  chart: (csv: string, title: string, chartType: 'line' | 'bar' | 'radar' | 'radar3d' = 'line') =>
    apiFetch<ChartResponse>('/writing/chart', {
      method: 'POST',
      body: JSON.stringify({ csv, title, chart_type: chartType }),
    }),
  exportChart: async (csv: string, title: string, chartType: string, format: string) => {
    const response = await fetch(`${API_BASE}/writing/chart/export?format=${format}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ csv, title, chart_type: chartType }),
    })
    if (!response.ok) {
      const payload = await response.json() as { detail?: string }
      throw new Error(payload.detail ?? '图表导出失败')
    }
    return response.blob()
  },
}
