export interface CsvTable {
  columns: string[]
  rows: string[][]
  numeric: number[]
  error: string
}

export function validNumber(value: string): boolean {
  if (!/^[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3})?$/.test(value)) return false
  const v = Number(value.replaceAll(',', ''))
  return Number.isFinite(v) && Math.abs(v) <= 1e100 &&
    (v !== 0 || !/[1-9]/.test(value.toLowerCase().split('e')[0]))
}

// Parse locally so excluded columns and unsubmitted files never leave the browser.
export function readCsv(raw: string): CsvTable {
  const fail = (error: string) => ({ columns: [], rows: [], numeric: [], error })
  if (raw.length > 200000) return fail('CSV 超过 20 万字符，请先筛选数据。')
  const text = raw.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n')
  const records: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false
  let closed = false
  for (let i = 0; i <= text.length; i++) {
    const c = text[i] ?? '\n'
    if (quoted) {
      if (c !== '"') cell += c
      else if (text[i + 1] === '"') { cell += '"'; i++ }
      else { quoted = false; closed = true }
    } else if (c === ',' || c === '\n') {
      if (row.length || cell.trim() || c === ',' || closed) row.push(cell.trim())
      if (row.length > 100) return fail('每行最多支持 100 列。')
      if (c === '\n' && row.length) {
        records.push(row)
        if (records.length > 201) return fail('超过 200 行，请先筛选数据。')
        row = []
      }
      cell = ''
      closed = false
    } else if (c === '"' && !cell && !closed) quoted = true
    else if (closed || c === '"') return fail('第 ' + (records.length + 1) + ' 行引号位置不正确。')
    else cell += c
  }
  if (quoted) return fail('CSV 中的双引号未闭合。')
  const columns = records.shift() ?? []
  if (columns.length < 2 || !records.length) return fail('需要逗号分隔的表头、类别列和至少一行指标。')
  if (columns.some(c => !c || c.length > 80) || new Set(columns).size !== columns.length)
    return fail('列名不能为空、重复或超过 80 个字符。')
  const ragged = records.findIndex(r => r.length !== columns.length)
  if (ragged !== -1) return fail('第 ' + (ragged + 2) + ' 行与表头列数不一致。')
  const numeric = columns.map((_, i) => i).filter(i => records.every(r => validNumber(r[i])))
  return { columns, rows: records, numeric, error: '' }
}

export function selectColumns(table: CsvTable, indices: number[]): string {
  const quote = (s: string) => /[",\n]/.test(s) ? '"' + s.replaceAll('"', '""') + '"' : s
  return [table.columns, ...table.rows].map(row => indices.map(i => quote(row[i])).join(',')).join('\n')
}
