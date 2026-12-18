import assert from 'node:assert/strict'
import { test } from 'node:test'
import { alignPage } from '../src/lib/pdfAlignment.ts'
import { containsFraction, localFraction, positionAt } from '../src/lib/reading.ts'

const line = (str, x, y, width = 190) => ({ str, width, height: 10, transform: [10, 0, 0, 10, x, y] })
const block = (id, text) => ({ id, kind: 'paragraph', text, bbox: [10, 60, 550, 740] })

test('shared chunk boxes cannot stretch across columns, include stamps or duplicate overlap', () => {
  const overlap = 'This contextual overlap is repeated for search.'
  const stamp = 'arXiv:1234.56789v1 [cs.LG] 14 Jul 2021'
  const blocks = [
    block('a', 'The abstract\nLeft footnote'),
    block('b', 'Introduction text\n' + overlap),
    block('c', overlap + '\nRight continuation\nFinal paragraph\n' + stamp),
  ]
  const entries = [
    line('The abstract', 60, 500), line('Left footnote', 60, 110),
    line('Introduction text', 310, 500), line(overlap, 310, 488),
    line('Right continuation', 310, 476), line('Final paragraph', 310, 456),
    { ...line(stamp, 12, 208), transform: [0, 20, -20, 0, 12, 208] },
  ]
  const layout = alignPage(blocks, entries)
  assert.deepEqual(layout.get('a').map(s => s.text), ['The abstract', 'Left footnote'])
  assert.equal(layout.get('b').length, 1)
  const tail = layout.get('c')
  assert.deepEqual(tail.map(s => s.text), ['Right continuation', 'Final paragraph'])
  assert(tail.every(p => p.bbox[0] === 310 && p.bbox[2] === 500))
  assert.equal(tail[0].to, tail[1].from)
  assert.equal(tail[1].to, 1)
})

test('an engine-specific reference marker or hyphen does not lose a unique passage', () => {
  const source = 'Independent anchors distinguish this paragraph about a scientific model from other paragraphs in the same article. The measurement uses a separate test set.'
  const layout = alignPage([block('a', '[11] ' + source.replace('scientific','scienti\ufffefic'))],
    [line(source.replace('scientific','scienti-ﬁc'), 301, 128)])
  assert.equal(layout.get('a')[0].bbox[0], 301)
  assert(layout.get('a')[0].text.startsWith('[11]'))
})

test('repeated text, OCR without a text layer and missing text do not invent a match', () => {
  const blocks = [block('a', 'Repeated header')]
  assert.equal(alignPage(blocks, []).size, 0)
  assert.equal(alignPage(blocks, [line('Other text', 5, 60)]).size, 0)
  assert.equal(alignPage(blocks, [line('Repeated header', 5, 60), line('Repeated header', 300, 60)]).size, 0)
})

test('equal-height columns honor pointer X and clicks outside the text do nothing', () => {
  const row = {page: 1, top: 250, height: 70, width: 200}
  const spans = [{...row, id: 'left', left: 55}, {...row, id: 'right', left: 310}]
  assert.equal(positionAt(spans, 275, 'pdf', 130).id, 'left')
  assert.equal(positionAt(spans, 275, 'pdf', 385).id, 'right')
  assert.equal(positionAt(spans, 275, 'pdf', 280, true), undefined)
  assert.equal(positionAt(spans, 60, 'pdf', 80, true), undefined)
})

test('unequal paragraphs map both directions and never select two parts at a boundary', () => {
  const row = {page: 1, id: 'block', top: 10, height: 120, from: 0, to: 0.8}
  const end = {...row, top: 155, height: 30, from: 0.8, to: 1}
  for (const [y, active] of [[10,row],[75,row],[130,row],[155,end],[170,end],[185,end]]) {
    const pos = positionAt([row, end], y, 'pdf')
    assert.deepEqual([row,end].filter(s => containsFraction(s,pos.fraction)),[active])
    assert(Math.abs(active.top + active.height * localFraction(active, pos.fraction) - y) < 1e-6)
  }
})
