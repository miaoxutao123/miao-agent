import assert from 'node:assert/strict'

const fake='fixture-placeholder-0123456789'
const draft='请使用 AnySearch 查找公开文档。ANYSEARCH_API_KEY='+fake
const first={index:0,kind:'API Key',name:'ANYSEARCH_API_KEY',existing:[]}
const second={index:1,kind:'Token',name:'SERVICE_TOKEN',existing:['project']}
const ref='{{secret:project:SERVICE_TOKEN}}'
const record={name:'SERVICE_TOKEN',scope:'project',ref}
let items=[record],checks=0,posts=[],latest
export function variablesAPI(path,body){
  const route=path.split('?')[0]
  if(route==='variables/inspect'){
    checks++
    if(body.text==='检查失败')return {fixtureConflict:fake}
    if(body.text==='检查结果异常')return {}
    assert.ok(body.text.startsWith(draft))
    return {matches:body.text===draft?[first]:[first,second]}
  }
  if(route==='variables')return {items}
  if(route==='variables/forget'){
    assert.equal(body.scope,record.scope)
    assert.equal(body.name,record.name)
    assert.equal(body.session,latest.session)
    items=[]
    return {forgotten:true}
  }
  if(route.endsWith('/messages')){
    posts.push(body)
    latest={session:route.split('/')[1],id:'masked',mode:'single',state:'completed',text:'已处理敏感信息',answer:'本地测试已完成。'}
    return latest
  }
  if(route==='sessions')return latest?[{session:latest.session,run_id:latest.id,state:'completed',title:latest.text,run_count:1}]:[]
  if(route==='runs/masked')return latest
  if(route==='runs/masked/events')return []
}

export async function checkVariables({page,btn,screenshot,native}){
  const prompt=page.getByLabel('输入任务')
  const dialog=page.getByRole('dialog')
  const save=btn('保存并发送')
  async function privateUI(){
    assert.ok(!(await page.locator('body').innerText()).includes(fake))
    assert.ok(!(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).includes(fake))
  }
  for(const failed of ['检查失败','检查结果异常']){
    await prompt.fill(failed)
    await btn('发送').click()
    await page.getByText(/本机敏感信息检查失败/).first().waitFor()
    assert.equal(await prompt.inputValue(),failed)
    assert.equal(posts.length,0)
    await privateUI()
  }
  await prompt.fill(draft)
  await btn('发送').evaluate(b=>{b.click();b.click()})
  await dialog.waitFor()
  assert.equal(checks,3)
  assert.equal(await prompt.inputValue(),'')
  await privateUI()
  assert.equal(await btn('项目级').getAttribute('aria-pressed'),'true')
  await screenshot('variables-review')
  if(!native){
    await page.setViewportSize({width:395,height:720})
    assert(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth))
    await screenshot('variables-narrow')
    await page.setViewportSize({width:1290,height:850})
  }
  await btn('直接发送').click()
  await btn('继续确认').click()
  await btn('确认发送原文').waitFor()
  assert.equal(await btn('返回修改').evaluate(el=>document.activeElement===el),true)
  await screenshot('variables-direct-warning')
  await page.keyboard.press('Escape')
  await dialog.waitFor({state:'hidden'})
  assert.ok(await prompt.inputValue()===draft)
  assert.equal(posts.length,0)
  await prompt.fill(draft+'\nSERVICE_TOKEN=fixture-placeholder-abcdefghij')
  await btn('发送').click()
  const name=dialog.getByLabel('变量名 1')
  await name.fill('service_token')
  assert.equal(await name.inputValue(),'SERVICE_TOKEN')
  assert.equal(await save.isDisabled(),true)
  await name.fill('1INVAlID')
  assert.equal(await save.isDisabled(),true)
  await name.fill('new_api_key')
  await dialog.getByRole('button',{name:'Agent 级'}).first().click()
  assert.equal(await save.isDisabled(),true)
  await dialog.getByRole('checkbox').check()
  await save.click()
  await dialog.waitFor({state:'hidden'})
  await page.getByText('本地测试已完成。').first().waitFor()
  assert.equal(posts.length,1)
  assert.deepEqual(posts[0].secret_choices,[{index:0,name:'NEW_API_KEY',scope:'agent'},
    {index:1,name:second.name,scope:'project',replace:true}])
  assert(!posts[0].direct_confirmed)
  await privateUI()
  await btn('更多工具').click()
  await btn('变量管理').click()
  await dialog.getByText(ref,{exact:true}).waitFor()
  await screenshot('variables-manager')
  await btn('移除 SERVICE_TOKEN').click()
  await btn('确认移除').click()
  await dialog.getByText('暂无可用变量').waitFor()
  await btn('关闭').click()
  await btn('新会话').click()
  await prompt.fill(draft+'\nSERVICE_TOKEN=fixture-placeholder-abcdefghij')
  await btn('发送').click()
  await dialog.getByRole('button',{name:'临时'}).first().click()
  await dialog.getByRole('button',{name:'直接发送'}).last().click()
  await btn('继续确认').click()
  assert.equal(posts.length,1)
  await btn('确认发送原文').click()
  await dialog.waitFor({state:'hidden'})
  await page.getByText('本地测试已完成。').first().waitFor()
  assert.equal(posts.length,2)
  assert.equal(posts[1].direct_confirmed,true)
  assert.deepEqual(posts[1].secret_choices,[{index:0,name:first.name,scope:'temporary'},{index:1,scope:'direct'}])
}
