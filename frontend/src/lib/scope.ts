import type { PaperSummary } from '@/types'

export function matchesPaper(paper: PaperSummary, query: string): boolean {
  const text = [paper.title, paper.filename, paper.parse_engine].join(' ').toLowerCase()
  return query.trim().toLowerCase().split(/\s+/).every(term => text.includes(term))
}

// Only null means "all". An explicitly empty or stale selection must never broaden a search.
export function resolveScope(ready: PaperSummary[], scope: string[] | null): string[] {
  const selected = scope && new Set(scope)
  return ready.filter(p => !selected || selected.has(p.id)).map(p => p.id)
}
