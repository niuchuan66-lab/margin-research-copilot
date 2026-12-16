// Run with Node 22.6+ using node --experimental-strip-types --test tests/p0.test.mjs
import { strict as assert } from 'node:assert'
import { test } from 'node:test'
import { readCsv, selectColumns, validNumber } from '../src/lib/csv.ts'
import { positionAt, readingLine, targetScroll } from '../src/lib/reading.ts'

test('quoted labels, reordered columns and Unicode round trip', () => {
  const data = readCsv('\ufeff分数,模型,备注\r\n3.5,"A, ""B""","multi\nline"\r\n0,C,ok')
  assert.deepEqual(data.numeric, [0])
  assert.equal(data.rows[0][2], 'multi\nline')
  assert.deepEqual(readCsv(selectColumns(data, [1, 0])).rows, [['A, "B"', '3.5'], ['C', '0']])
})
test('missing cells and invalid units cannot become zeros', () => {
  for (const x of ['', 'NaN', 'Infinity', '8ms', '1,2', '1e999', '1e-999']) assert(!validNumber(x))
  for (const x of ['-3.2e-3', '1,234.50', '0', '.12']) assert(validNumber(x))
  assert.deepEqual(readCsv('x,y\nA,\nB,5').numeric, [])
  for (const raw of ['x,y\nA,3,1', 'x,x\nA,2', 'x,y\n"A,3', 'x,y\n'+'A,1\n'.repeat(201)]) {
    assert(readCsv(raw).error)
  }
})
test('different pane heights retain paragraph and fractional position', () => {
  const spans = [{page:15,id:'a',top:100,height:300}, {page:15,id:'b',top:500,height:300}]
  const pos = positionAt(spans, 650, 'pdf')
  assert.deepEqual(pos, {page:15,id:'b',fraction:0.5,source:'pdf'})
  const pane = { scrollHeight: 3000, clientHeight: 800 }
  const scrollTop = targetScroll(pane, 1600 + pos.fraction * 800, false)
  assert(Math.abs(readingLine({...pane, scrollTop}) - 2000) < 0.001)
  assert.equal(positionAt(spans,0,'pdf').fraction,0)
  assert.equal(positionAt(spans,900,'pdf').fraction,1)
  assert.equal(positionAt([],200,'pdf'),undefined)
})
