import assert from 'node:assert/strict'
import { test } from 'node:test'
import { neighborhood, ringPositions } from '../src/lib/graph.ts'

test('incoming, outgoing and isolated nodes keep their direction', () => {
  const nodes = ['a','b','c','d'].map(id => ({id}))
  const edges = [{source:'a',target:'b'},{source:'b',target:'c'},{source:'c',target:'a'}]
  const view = neighborhood(nodes, edges, 'b')
  assert.deepEqual(view.citing,[nodes[0]])
  assert.deepEqual(view.cited,[nodes[2]])
  assert.deepEqual(view.edges,edges.slice(0,2))
  assert.deepEqual(neighborhood(nodes,edges,'d').nodes,[nodes[3]])
  assert.equal(neighborhood(nodes,edges,'').nodes,nodes)
})
test('large layouts have stable unique positions and a centered focus', () => {
  const nodes = Array.from({length:800},(_,i)=>({id:String(i),centrality:i/800}))
  const points = ringPositions(nodes,'50')
  assert.equal(new Set([...points.values()].map(p=>JSON.stringify(p))).size,800)
  assert.deepEqual(points.get('50'),{x:0,y:0})
  assert.deepEqual(ringPositions(nodes.reverse(),'50'),points)
})
