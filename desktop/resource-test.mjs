import assert from 'node:assert/strict'

export async function checkResources({page,btn,screenshot,native,picker}){
  await btn('更多工具').click()
  await btn('能力管理').click()
  const panel=page.getByRole('dialog',{name:'工作台'})
  const tab=name=>panel.getByRole('button',{name,exact:true})
  const toggle=panel.getByRole('switch',{name:'允许自动发现 来源核对'})
  assert.equal(await toggle.getAttribute('aria-checked'),'false')
  await toggle.click()
  await panel.locator('[role=switch][aria-checked=true]').waitFor()
  if(process.platform==='win32'){
    await panel.getByLabel('固定服务地址').fill('https://example.invalid/search?q=unsafe')
    assert.equal(await tab('保存绑定').isDisabled(),true)
    await panel.getByLabel('固定服务地址').fill('https://example.invalid/search')
    await tab('保存绑定').click()
    await tab('解除绑定 LAB_API_KEY').waitFor()
  }
  await screenshot('capabilities')
  if(process.platform==='win32'){
    await tab('解除绑定 LAB_API_KEY').click()
    await tab('确认解绑').click()
    await tab('解除绑定 LAB_API_KEY').waitFor({state:'hidden'})
  }
  await tab('媒体工作台').click()
  if(picker){
    await tab('导入媒体').click()
    await panel.locator('audio').waitFor({timeout:18000})
  }
  await panel.getByLabel('生成方式').selectOption('pattern.v1')
  await panel.getByLabel('随机种子').fill('31')
  await tab('开始生成').click()
  const picture=panel.locator('.media-view img')
  await picture.waitFor({timeout:30000})
  await picture.evaluate(img=>img.decode())
  assert.equal(await picture.evaluate(img=>img.naturalWidth),800)
  await panel.getByText('已完成',{exact:true}).waitFor()
  await screenshot('media')
  await panel.getByLabel('生成方式').selectOption('qwen-art.v1')
  await panel.getByLabel('画面描述').waitFor()
  assert.equal(await tab('开始生成').isDisabled(),true)
  await tab('会话知识库').click()
  if(picker){
    await tab('导入').click()
    await panel.getByText(/已导入 2 条/).waitFor({timeout:18000})
  }
  const search=panel.getByLabel('检索历史会话')
  await search.fill('盐雾')
  await tab('搜索知识库').click()
  await panel.getByText('1 条会话').waitFor()
  await panel.getByText('大风过后应加查固定支架',{exact:false}).last().waitFor()
  const quote=panel.getByLabel('引用片段 2')
  await quote.check()
  await search.fill('')
  await tab('搜索知识库').click()
  await panel.getByText('2 条会话').waitFor()
  await panel.getByRole('button',{name:/传感器校准流程/}).first().click()
  await panel.locator('.res-excerpt').filter({hasText:'每月'}).waitFor()
  await quote.check()
  await panel.getByLabel('引用问题',{exact:true}).fill('综合两个会话，列出需要补充的巡检项目。')
  await tab('发送引用问题').click()
  await panel.locator('.res-turns').getByText(/大风后清理盐雾/).waitFor()
  await screenshot('library')
  if(!native){
    await page.setViewportSize({width:680,height:600})
    for(const name of ['会话知识库','媒体工作台','能力管理']){
      await tab(name).click()
      assert.ok(await panel.evaluate(p=>p.scrollWidth<=p.clientWidth+1))
    }
    await page.setViewportSize({width:1290,height:850})
  }
  await tab('关闭工作台').click()
  await panel.waitFor({state:'hidden'})
}
