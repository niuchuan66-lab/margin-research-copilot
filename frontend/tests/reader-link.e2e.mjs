// After npm run build, install playwright-core with --no-save and run
// node tests/reader-link.e2e.mjs. Set BROWSER_CHANNEL for a local Chrome/Edge.
import assert from 'node:assert/strict'
import { preview } from 'vite'
import { chromium } from 'playwright-core'

// Generate a one-page fixture. The stored boxes deliberately span both columns.
function pdf() {
  const content = [
    'BT /F1 12 Tf 60 450 Td (Left column text) Tj ET',
    'BT /F1 12 Tf 310 450 Td (Right column text) Tj ET',
    'BT /F1 12 Tf 310 410 Td (Second paragraph) Tj ET',
  ].join('\n')
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Length ' + content.length + ' >>\nstream\n' + content + '\nendstream',
  ]
  let body = '%PDF-1.4\n'
  let xref = 'xref\n0 6\n0000000000 65535 f \n'
  for (const [i, obj] of objects.entries()) {
    xref += String(body.length).padStart(10, '0') + ' 00000 n \n'
    body += (i + 1) + ' 0 obj\n' + obj + '\nendobj\n'
  }
  return Buffer.from(body + xref + 'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + body.length + '\n%%EOF\n')
}

const server = await preview({ preview: { host: '127.0.0.1', port: 0 } })
let browser
try {
  const channel = process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : 'chrome')
  browser = await chromium.launch({ channel, headless: true })
  const page = await browser.newPage({ viewport: { width: 1800, height: 900 } })
  page.setDefaultTimeout(8000)
  const blocks = ['Left column text', 'Right column text\nSecond paragraph'].map((text, index) => ({
    text, id: 'b' + index, page: 1, kind: 'paragraph', bbox: [10, 280, 540, 550], bbox_space: 'bottom-left',
  }))
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/file')) return route.fulfill({body: pdf(), contentType: 'application/pdf'})
    const json = path.endsWith('/blocks') ? blocks : path.endsWith('/sample')
      ? {id:'sample',title:'Two columns',filename:'test.pdf',status:'ready',pages:1,metadata:{}}
      : path.endsWith('/health') ? {version:'test'} : []
    await route.fulfill({json})
  })
  await page.goto(server.resolvedUrls.local[0] + '#/reader/sample')
  await page.getByText('Second paragraph', { exact: true }).waitFor()
  await page.locator('.pdf-status').waitFor({state:'detached'})
  const canvas = page.locator('.pdf-canvas')
  const bounds = await canvas.boundingBox()
  const scale = bounds.width / 612
  for (const [x, text] of [[78,'Left column text'], [326,'Right column text']]) {
    await canvas.click({ position: { x: x * scale, y: 338 * scale } })
    assert.equal(await page.locator('[data-active]').innerText(), text)
  }
  await page.getByText('Second paragraph', { exact: true }).click()
  const box = await page.locator('.pdf-highlight').boundingBox()
  assert(box.x > bounds.x + 300 * scale && box.width < 200 * scale)
  await page.getByText('段落联动已开').click()
  const marks = page.locator('.pdf-highlight, [data-active]')
  assert.equal(await marks.count(), 0)
  await page.locator('.pdf-shell').evaluate(el => { el.scrollTop = el.scrollHeight })
  await page.getByLabel('放大', { exact: true }).click()
  await page.waitForFunction(w => document.querySelector('.pdf-canvas').clientWidth > w + 1, bounds.width)
  assert.equal(await marks.count(), 0)
  await page.getByText('段落联动已关').click()
  assert.equal(await marks.count(), 0)
  console.log('PASS two-column selection, reverse link, disable, zoom and re-enable')
} finally {
  await browser?.close()
  await server.close()
}
