import type { GraphNode, GraphEdge } from '@/types'

export function neighborhood(nodes: GraphNode[], edges: GraphEdge[], id: string) {
  const incoming = new Set<string>()
  const outgoing = new Set<string>()
  for (const e of edges) {
    if (e.target === id) incoming.add(e.source)
    if (e.source === id) outgoing.add(e.target)
  }
  return {
    citing: nodes.filter(n => incoming.has(n.id)),
    cited: nodes.filter(n => outgoing.has(n.id)),
    nodes: id ? nodes.filter(n => n.id === id || incoming.has(n.id) || outgoing.has(n.id)) : nodes,
    edges: id ? edges.filter(e => e.target === id || e.source === id) : edges,
  }
}

// Increase ring capacity with circumference, avoiding continuous force simulation.
export function ringPositions(nodes: GraphNode[], focus: string) {
  const order = nodes.slice().sort((a, b) =>
    Number(b.id === focus) - Number(a.id === focus) ||
    Number(a.id.startsWith('ref:')) - Number(b.id.startsWith('ref:')) ||
    b.centrality - a.centrality || a.id.localeCompare(b.id))
  const positions = new Map<string, {x: number; y: number}>()
  let index = 0
  for (let ring = 0; index < order.length; ring++) {
    const count = Math.min(order.length - index, ring ? 7 * ring : 1)
    for (let i = 0; i < count; i++) {
      const angle = (i + 0.33 * ring) * 2 * Math.PI / count
      positions.set(order[index++].id, { x: ring * Math.cos(angle), y: ring * Math.sin(angle) })
    }
  }
  return positions
}
