import { test, expect } from '@playwright/test'
import { resolve } from 'node:path'

test('完整病灶核对表支持逐字段修改、新增、移除及手机布局',async({page})=>{
 await page.goto('/')
 await page.evaluate(async()=>{
  const {default:React}=await import('/node_modules/.vite/deps/react.js')
  const {default:DOM}=await import('/node_modules/.vite/deps/react-dom_client.js')
  const {ExtractedFindingEditor}=await import('/src/ExtractedFindingEditor.tsx')
  const host=document.createElement('div');host.id='recovered-editor';host.className='examination-intake';host.style.cssText='max-width:1000px;margin:20px auto;padding:20px';document.body.append(host)
  const quote='甲状腺右叶结节6mm'
  const first={organ:'thyroid',location:'甲状腺右叶',finding_type:'结节',size_mm:6,source_text:quote,evidence_locator:'第1页',measurement_kind:'unspecified',source_unit:'mm'}
  function Harness(){const [findings,setFindings]=React.useState([first]);return React.createElement(ExtractedFindingEditor,{findings,hints:[{...first,ocr_confidence:0.99,warnings:[],needs_nurse_confirmation:false}],source:'【合成演示数据】甲状腺右叶结节6mm；甲状腺左叶囊性结节7mm；左侧乳腺结节8mm。',disabled:false,onChange:setFindings})}
  DOM.createRoot(host).render(React.createElement(Harness))
 })
 const editor=page.locator('#recovered-editor')
 await expect(editor.getByText('OCR 99%',{exact:true})).toBeVisible()
 await editor.getByLabel('病灶1类型',{exact:true}).fill('囊性结节');await editor.getByLabel('病灶1位置',{exact:true}).fill('甲状腺左叶');await editor.getByLabel('病灶1尺寸',{exact:true}).fill('7');await editor.getByLabel('病灶1原文',{exact:true}).fill('甲状腺左叶囊性结节7mm');await editor.getByLabel('病灶1原文位置',{exact:true}).fill('第2页')
 await editor.getByRole('button',{name:'增加一条病灶记录',exact:true}).click();await expect(editor.locator('.extracted-finding-card')).toHaveCount(2)
 await editor.getByLabel('病灶2部位',{exact:true}).selectOption('breast');await editor.getByLabel('病灶2位置',{exact:true}).fill('左侧乳腺');await editor.getByLabel('病灶2尺寸',{exact:true}).fill('8');await editor.getByLabel('病灶2原文',{exact:true}).fill('左侧乳腺结节8mm')
 await expect(editor.getByLabel('病灶1类型',{exact:true})).toHaveValue('囊性结节');await expect(editor.getByLabel('病灶1原文位置',{exact:true})).toHaveValue('第2页');await expect(editor.locator('.form-error')).toHaveCount(0)
 await editor.screenshot({path:resolve('../outputs/recovered-finding-editor.png')})
 await page.setViewportSize({width:390,height:844});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy()
 await editor.locator('.extracted-finding-card').nth(1).getByRole('button',{name:'移除此条',exact:true}).click();await expect(editor.locator('.extracted-finding-card')).toHaveCount(1);await editor.getByRole('button',{name:'移除此条',exact:true}).click();await expect(editor.locator('.extracted-finding-card')).toHaveCount(0)
})

test('逐病灶解读对旧缓存漏项保留独立卡片和原文对照',async({page})=>{
 let called=false
 await page.route('**/api/reports/9001/patient-explanation',async route=>{called=true;await route.fulfill({json:{id:1,report_id:9001,patient_id:1,plain_summary:'合成测试：本报告记录两处目标病灶。',side_by_side_items:[{finding_id:901,organ:'lung',organ_cn:'肺部',location:'右肺上叶尖段',finding_type:'结节',size_mm:6,size_note:'6 mm',original_excerpt:'右肺上叶尖段结节6mm',plain_explanation:'• 这是什么：合成肺部结节记录。\n• 常见意义：仅用于界面测试的科普说明。',cited_knowledge_titles:[],needs_nurse_confirm:false}],knowledge_citations:[],memory_citations:[],uncertain_terms:[],ticket_ids:[],llm_executed:false,created_at:'2026-01-01',updated_at:'2026-01-01'}})})
 await page.goto('/')
 await page.evaluate(async()=>{
  const {default:React}=await import('/node_modules/.vite/deps/react.js');const {default:DOM}=await import('/node_modules/.vite/deps/react-dom_client.js');const {PatientReportReader}=await import('/src/PatientReportReader.tsx')
  const host=document.createElement('div');host.id='recovered-reader';host.style.cssText='max-width:850px;margin:20px auto;padding:20px';document.body.append(host)
  const report={id:9001,title:'合成演示报告',exam_date:'2026-01-01',institution:'合成机构',modality:'US',report_code:'SYN-READER',review_status:'pending',findings:[{id:901,organ:'lung',location:'右肺上叶尖段',finding_type:'结节',size_mm:6,source_text:'右肺上叶尖段结节6mm'},{id:902,organ:'thyroid',location:'甲状腺右叶',finding_type:'结节',size_mm:8,source_text:'甲状腺右叶结节8mm'}]}
  DOM.createRoot(host).render(React.createElement(PatientReportReader,{report}))
 })
 const reader=page.locator('#recovered-reader');await expect(reader.getByText('合成测试：本报告记录两处目标病灶。',{exact:true})).toBeVisible();expect(called).toBeTruthy()
 await expect(reader.locator('.simple-report-card')).toHaveCount(2);await expect(reader.locator('[data-finding-id="901"]')).toContainText('常见意义');await expect(reader.locator('[data-finding-id="902"]')).toContainText('8 mm');await expect(reader.locator('[data-finding-id="902"]')).toContainText('正在整理')
 await reader.locator('[data-finding-id="902"] summary').click();await expect(reader.locator('[data-finding-id="902"] blockquote')).toHaveText('甲状腺右叶结节8mm');await reader.screenshot({path:resolve('../outputs/recovered-lesion-explanations.png')})
})
