import { test, expect } from '@playwright/test'

test('胸部报告中的气管与支气管不计作甲状腺相关报告', async ({ page }) => {
  await page.goto('/')
  const result = await page.evaluate(async () => {
    const { reportMatchesOrgan } = await import('/src/HandDrawnBodyMap.tsx')
    const report = {
      title: '合成演示：胸部CT',
      source_text: '右肺斜裂见实性结节。双侧主支气管及支气管通畅，未见明显狭窄或扩张。',
      findings: [{ organ: 'lung', finding_type: '实性结节' }],
    }
    return { lung: reportMatchesOrgan(report, 'lung'), thyroid: reportMatchesOrgan(report, 'thyroid') }
  })
  expect(result).toEqual({ lung: true, thyroid: false })
})

test('正常器官检查和分级关键词不单独增加病灶报告计数', async ({ page }) => {
  await page.goto('/')
  const result = await page.evaluate(async () => {
    const { reportMatchesOrgan } = await import('/src/HandDrawnBodyMap.tsx')
    return ['甲状腺未见结节', 'C-TIRADS 1类', 'TI-RADS 1类'].map(source_text =>
      reportMatchesOrgan({ title: '合成超声报告', source_text, findings: [] }, 'thyroid'))
  })
  expect(result).toEqual([false, false, false])
})

test('已提取的甲状腺记录仍能匹配，不依赖报告标题', async ({ page }) => {
  await page.goto('/')
  const matched = await page.evaluate(async () => {
    const { reportMatchesOrgan } = await import('/src/HandDrawnBodyMap.tsx')
    return reportMatchesOrgan({ title: '合成综合报告', source_text: '', findings: [{ organ: 'thyroid', finding_type: '结节' }] }, 'thyroid')
  })
  expect(matched).toBe(true)
})

test('只计入五类目标病灶，不计入结石、脂肪肝或其他器官异常', async ({ page }) => {
  await page.goto('/')
  const result = await page.evaluate(async () => {
    const { isTargetFinding } = await import('/src/followupScope.ts')
    return [
      ['lung','实性结节'],['thyroid','囊性结节'],['breast','低回声结节'],['liver','囊肿'],['kidney','肾囊肿'],
      ['lung','纤维条索'],['liver','肝结节'],['liver','脂肪肝'],['kidney','结石'],['kidney','囊肿/结石'],['gallbladder','囊肿'],['heart','结节'],
    ].map(([organ,finding_type])=>isTargetFinding({organ,finding_type}))
  })
  expect(result).toEqual([true,true,true,true,true,false,false,false,false,false,false,false])
})

test('人体图保留全部器官入口，未覆盖部位显示未检测且不产生病灶计数或分级', async ({ page }) => {
  await page.goto('/')
  await page.evaluate(async () => {
    const { default: React } = await import('/node_modules/.vite/deps/react.js')
    const { default: ReactDOM } = await import('/node_modules/.vite/deps/react-dom_client.js')
    const { HandDrawnBodyMap } = await import('/src/HandDrawnBodyMap.tsx')
    const host = document.createElement('div');host.id='scope-body-test';document.body.append(host)
    const reports=[{title:'合成综合体检报告',source_text:'甲状腺正常，心影正常，肝脏形态正常，胃正常，胆囊结石20mm。肺结节5mm。肾囊肿8mm。',findings:[{organ:'lung',finding_type:'实性结节'},{organ:'kidney',finding_type:'囊肿'}]}]
    function Harness(){const [selectedOrgan,onSelectOrgan]=React.useState('all');return React.createElement(HandDrawnBodyMap,{reports,selectedOrgan,onSelectOrgan,organStatuses:{heart:{color_level:'red'}},showInlineCard:true})}
    ReactDOM.createRoot(host).render(React.createElement(Harness))
  })
  const pills=page.locator('#scope-body-test .bodymap-organ-pills button')
  await expect(pills).toHaveCount(10)
  await expect(page.locator('#scope-body-test .bodymap-hotspot')).toHaveCount(10)
  await expect(page.locator('#scope-body-test .bodymap-organ-img')).toHaveCount(9)
  await expect(pills.filter({hasText:'肺部'})).toHaveText('肺部1')
  await expect(pills.filter({hasText:'肾脏'})).toHaveText('肾脏1')
  await expect(pills.filter({hasText:'甲状腺'})).toHaveText('甲状腺0')
  await expect(pills.filter({hasText:'肝脏'})).toHaveText('肝脏0')
  await expect(pills.filter({hasText:'乳腺'})).toHaveText('乳腺0')
  for(const name of ['心脏','胃','大肠','小肠','膀胱']){
    const pill=pills.filter({hasText:name})
    await expect(pill).toHaveText(`${name}0`)
    await expect(pill.locator('i')).toHaveCount(0)
    await pill.click()
    const detail=page.locator('#scope-body-test .bodymap-inline-card')
    await expect(detail.locator('.bodymap-inline-title')).toHaveText(name)
    await expect(detail).toContainText('本次未检测／未提供相关记录')
    await expect(detail).toContainText('不代表该部位正常')
    await expect(detail).toHaveClass(/level-none/)
  }
  await page.locator('#scope-body-test').screenshot({path:'../outputs/restored-all-organs.png'})
  await page.setViewportSize({width:390,height:844})
  await expect(pills).toHaveCount(10)
  expect(await page.locator('#scope-body-test').evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBeTruthy()
})
