import assert from 'node:assert/strict'
import { test } from 'node:test'
import { matchesPaper, resolveScope } from '../src/lib/scope.ts'

const a = {id:'v1', title:'Attention Is All You Need', filename:'1706.03762v1.pdf', parse_engine:'native'}
const b = {...a, id:'v7', filename:'1706.03762v7.pdf'}
test('search disambiguates same-title versions by file, words and engine', () => {
  assert.deepEqual([a,b].filter(p => matchesPaper(p,'  Attention   V7 native ')), [b])
  assert(matchesPaper({...a,title:null}, '1706'))
  assert(matchesPaper(a,'  '))
})
test('only the default scope includes everything, stale IDs never widen a query', () => {
  assert.deepEqual(resolveScope([a,b],null),['v1','v7'])
  assert.deepEqual(resolveScope([a,b],[]),[])
  assert.deepEqual(resolveScope([a],['v7']),[])
  assert.deepEqual(resolveScope([a,b],['v7','v7','missing']),['v7'])
})
