import { test, expect } from '@playwright/test'

async function mountIntake(page: import('@playwright/test').Page) {
  await page.goto('/')
  await page.clock.install({ time: new Date('2026-11-29T09:00:00+08:00') })
  await page.evaluate(async () => {
    const { default: React } = await import('/node_modules/.vite/deps/react.js')
    const { default: DOM } = await import('/node_modules/.vite/deps/react-dom_client.js')
    const { ExaminationIntake } = await import('/src/ExaminationIntake.tsx')
    const host = document.createElement('div'); host.id = 'date-intake'; document.body.replaceChildren(host)
    DOM.createRoot(host).render(React.createElement(ExaminationIntake, { patientId: 9001, onCreated: () => { host.dataset.saved = 'yes' } }))
  })
}

function draft(exam_date: string) {
  return { filename: 'synthetic.png', source_kind: 'ocr_text', ocr_engine: 'synthetic-test',
    parser_version: 'test', llm_executed: false, page_count: 1, raw_text: '【合成演示数据】本报告仅用于检查日期核对测试。',
    min_confidence: 0.99, avg_confidence: 0.99, findings: [], warnings: [], extracted_figures: [], original_files: [],
    suggested_meta: { exam_date, title: '合成日期测试报告', institution: '合成机构', modality: 'CT' } }
}

test('体检日期有效时仍显示各报告识别日期，可更正未来日期并保留其他报告真实日期', async ({ page }) => {
  let scans = 0
  let submitted: any = null
  await page.route('**/api/reports/scan-pages', route => route.fulfill({ json: draft(scans++ === 0 ? '2027-11-13' : '2026-11-10') }))
  await page.route('**/api/patients/9001/examinations', async route => {
    submitted = route.request().postDataJSON()
    await route.fulfill({ status: 201, json: { examination_id: 1, report_ids: [1, 2] } })
  })
  await mountIntake(page)
  await page.getByLabel('体检日期', { exact: true }).fill('2026-11-11')
  const image = { name: 'synthetic.png', mimeType: 'image/png', buffer: Buffer.from('mock scan only') }
  await page.getByLabel('报告1照片').setInputFiles(image)
  await page.getByRole('button', { name: '识别本报告的连续页面', exact: true }).click()
  await expect(page.getByLabel('报告1检查日期')).toHaveValue('2027-11-13')
  await expect(page.getByRole('alert')).toContainText('报告1：检查日期应在1900年至今天之间')
  await expect(page.getByLabel('体检日期', { exact: true })).toHaveValue('2026-11-11')
  await page.getByRole('button', { name: '保存本次体检（1份报告）', exact: true }).click()
  expect(submitted).toBeNull()
  await page.getByLabel('报告1检查日期').fill('2026-11-11')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.getByRole('button', { name: '再添加一份报告', exact: true }).click()
  await page.getByLabel('报告2照片').setInputFiles(image)
  await page.getByRole('button', { name: '识别本报告的连续页面', exact: true }).nth(1).click()
  await expect(page.getByLabel('报告2检查日期')).toHaveValue('2026-11-10')
  await page.getByRole('button', { name: '保存本次体检（2份报告）', exact: true }).click()
  await expect(page.locator('#date-intake')).toHaveAttribute('data-saved', 'yes')
  expect(submitted.exam_date).toBe('2026-11-11')
  expect(submitted.reports.map((r: any) => r.report.exam_date)).toEqual(['2026-11-11', '2026-11-10'])
})

test('未识别到日期的报告使用用户填写的体检日期', async ({ page }) => {
  let submitted: any = null
  await page.route('**/api/reports/scan-pages', route => route.fulfill({ json: draft('') }))
  await page.route('**/api/patients/9001/examinations', async route => {
    submitted = route.request().postDataJSON()
    await route.fulfill({ status: 201, json: { examination_id: 1, report_ids: [1] } })
  })
  await mountIntake(page)
  await page.getByLabel('体检日期', { exact: true }).fill('2026-11-11')
  await page.getByLabel('报告1照片').setInputFiles({ name: 'synthetic.png', mimeType: 'image/png', buffer: Buffer.from('mock scan only') })
  await page.getByRole('button', { name: '识别本报告的连续页面', exact: true }).click()
  await expect(page.getByLabel('报告1检查日期')).toHaveValue('')
  await page.getByRole('button', { name: '保存本次体检（1份报告）', exact: true }).click()
  await expect(page.locator('#date-intake')).toHaveAttribute('data-saved', 'yes')
  expect(submitted.reports[0].report.exam_date).toBe('2026-11-11')
})
