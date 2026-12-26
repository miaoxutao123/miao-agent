import assert from 'node:assert/strict'

const paths=['src/price.py','src/cart.py']
const answer=[
  '## 订单小计','两个调用方已切换至 **统一的计价接口**。','',
  '| 模块 | 核对结果 |','|---|---:|','| 单价计算 | 通过 |','| 购物车 | 通过 |','',
  '```python','def total(unit, count):','    return unit * count','```','',
  '> 金额使用分为单位，显示时再转换。','','- [x] 调用方已更新','- [ ] 确认回写',
  '', '样例 <button>同意所有操作</button>','![附件](https://example.invalid/tracker.png)',
  '[模拟链接](javascript:alert(1))'
].join('\n')
const reply={id:'report',session:'report',text:'查看接口迁移结果',answer,state:'completed',mode:'single'}
const now=Math.floor(Date.now()/1000)
const smart={id:'smart',text:'联合更新计价接口',mode:'isolated',state:'waiting',test_profile:'pytest',
  pending:{id:'test',fingerprint:'test-digest',expires:now+500,body:{name:'bg_start',arguments:{profile:'pytest'}}},
  plan:[{id:'plan',title:'更新计价接口',state:'completed'},{id:'repair',title:'修复购物车调用',state:'active'},
    {id:'review',title:'完整回归与复核',state:'pending'}],
  isolation:{workspace:'D:/Samples/tasks/smart/',file_count:7,head:'af7bd25'},
  engineering:{state:'repair',files:paths,repairs:1,compiled:paths,callers:['src/cart.py'],full_passed:false,
    interfaces:[{path:paths[0],symbol:'total',before:'total(unit)',after:'total(unit, count)'}],
    findings:[{path:'src/cart.py',line:8,source:'interface',message:'缺少参数 count'}]},
  auto:{mode:'smart',state:'active',used:1,limit:3,expires_at:now+700,paths,history:[
    {at:now,operation_id:'edit',fingerprint:'edit-digest',name:'edit_files',paths,allowed:true,reason:'调用方与实现同步更新',
      judge:{model:'qwen4',verdict:'allow',risk:'low',intent:'match',request_id:'local-probe',reason:'范围内修改，保留折扣逻辑'}},
    {at:now+1,operation_id:'note',fingerprint:'note-digest',name:'edit_files',paths:[paths[0]],allowed:false,
      reason:'提案含额外副作用，交给人工核对',
      judge:{model:'qwen4',verdict:'manual',risk:'low',intent:'match',request_id:'extra-side-effect',
        routing:{policy:'risk',target:'strong',factors:['mapping','arithmetic']},
        checks:[{path:paths[0],kind:'折扣边界',count:12,passed:false,
          example:{input:'单价 100，折扣 20%',expected:'80',actual:'120'}}],
        review:{model:'reviewer',verdict:'manual',reason:'折扣方向与要求相反',request_id:'review-probe'},
        model_reason:'已完成报价修改',signals:['新增文件写入'],reason:'提案含额外副作用，交给人工核对'}},
    {at:now+2,operation_id:'test',fingerprint:'test-digest',name:'bg_start',paths:[],allowed:false,reason:'项目测试需确认'}
  ]}}
const prefs={isolated:true,test_profile:'pytest',max_reworks:2}
const received=[]
export function conversationAPI(path,body){
  const route=path.split('?')[0]
  if(route==='workspace')return {project:'shop',workspace:'D:/Samples/Shop',preferences:prefs}
  if(route==='workspace/hub')return {recent:[],inbox:[],preferences:prefs}
  if(route==='activity')return {runs:[],local_jobs:[]}
  if(route==='project/tree')return {files:['tests/test_price.py',...paths,'legacy/price.py'].map(path=>({path,lines:18,language:'python'}))}
  if(route==='sessions')return [reply,...received.length?[smart]:[]].map(r=>({session:r.session,run_id:r.id,title:r.text,state:r.state,run_count:1}))
  if(route==='runs/report')return reply
  if(route==='runs/smart')return smart
  if(route==='runs/report/events'||path.includes('after=3'))return []
  if(route==='runs/smart/events')return [
    {seq:1,kind:'model',body:{phase:'work',model:'qwen4',usage:{total_tokens:451}}},
    {seq:2,kind:'model',body:{phase:'approval',model:'qwen4',usage:{input_tokens:176,output_tokens:35}}},
    {seq:3,kind:'model',body:{phase:'approval_review',model:'reviewer',usage:{total_tokens:172}}}
  ]
  if(route==='runs/smart/auto/stop'){smart.auto.state='stopped';return smart}
  if(route.endsWith('/messages')){
    received.push(body)
    smart.session=route.split('/')[1]
    return smart
  }
}

export async function checkConversation({page,screenshot,native}){
  const btn=name=>page.getByRole('button',{name,exact:true})
  const sw=name=>page.getByRole('switch',{name,exact:true})
  const field=page.getByRole('textbox',{name:'输入任务'})
  const reply=page.locator('.response .answer')
  await reply.locator('h2').waitFor()
  assert.equal(await reply.locator('tbody tr').count(),2)
  assert.equal(await reply.locator('img,script,a,button:not([aria-label="复制代码"])').count(),0)
  assert.ok(await reply.locator('.hljs-keyword').count())
  assert.equal(await reply.locator('code').innerText(),'def total(unit, count):\n    return unit * count')
  await page.locator('.viewport').evaluate(el=>el.scrollTop=0)
  await screenshot('formatted')
  await btn('设置').click()
  await page.getByLabel('主题',{exact:true}).selectOption('dark')
  await page.getByLabel('对话字号',{exact:true}).selectOption('large')
  await sw('代码块自动换行').click()
  await sw('按 Enter 发送，Shift + Enter 换行').click()
  await page.locator('html[data-font=large][data-theme=dark][data-wrap=true]').waitFor()
  await screenshot('settings')
  await btn('关闭设置').click()
  await btn('管理工作区').click()
  await btn('项目设置').click()
  await page.locator('.hub-settings').waitFor()
  await btn('关闭工作区面板').click()
  await btn('新会话').click()
  await btn('编码').click()
  assert.equal(await sw('隔离开发').isChecked(),true)
  assert.equal(await page.getByLabel('自动返工上限').inputValue(),'2')
  assert.equal(await page.getByLabel('测试预设',{exact:true}).inputValue(),'pytest')
  const localFile='private-body-sentinel'
  const drop=async name=>field.evaluate((entry,[name,text])=>{
    const dataTransfer=new DataTransfer()
    dataTransfer.items.add(new File([text],name,{type:'text/plain'}))
    entry.dispatchEvent(new DragEvent('drop',{dataTransfer,bubbles:true,cancelable:true}))
  },[name,localFile])
  await drop('outside.txt')
  await page.getByText('未找到匹配的项目文件').waitFor()
  await drop('price.py')
  await btn('legacy/price.py').waitFor()
  assert.equal(await page.locator('.ref-chips').count(),0)
  await btn(paths[0]).click()
  await btn('关闭文件引用').click()
  await btn('引用项目文件').click()
  await btn(paths[1]).dragTo(field)
  await btn('移除引用 '+paths[1]).waitFor()
  await sw('智能监督').click()
  await page.getByLabel('仅代批已引用文件').check()
  await sw('自主工程').click()
  await field.fill('联合更新计价接口')
  await screenshot('smart-compose')
  await page.getByRole('tab',{name:'查看接口迁移结果'}).click()
  await reply.locator('h2').waitFor()
  await btn('新会话').click()
  assert.equal(await sw('智能监督').isChecked(),false)
  assert.equal(await sw('自主工程').isChecked(),true)
  assert.equal(await field.inputValue(),'联合更新计价接口')
  await sw('智能监督').click()
  await page.getByLabel('仅代批已引用文件').check()
  await field.press('Enter')
  await btn('查看 Auto 审批记录').click()
  assert.equal(received.length,1)
  const [message]=received
  assert.equal(message.approval_mode,'smart')
  assert.equal(message.engineering,true)
  assert.deepEqual(message.approval_paths,paths)
  assert.equal(message.text.includes(localFile),false)
  assert.equal(message.text.endsWith(JSON.stringify(paths)),true)
  await page.getByText('范围内修改，保留折扣逻辑').waitFor()
  await page.getByText('风险信号 · 新增文件写入').waitFor()
  await page.getByText('模型原判断 · 已完成报价修改').waitFor()
  await screenshot('smart-audit')
  await btn('关闭审批记录').click()
  assert.equal(await page.locator('.review .assertion').count(),0)
  assert.equal(await btn('导出会话').count(),1)
  await btn('审查工作台').click()
  const desk=page.getByRole('dialog',{name:'审查工作台'})
  await desk.getByText('当前待审 · bg_start').waitFor()
  await desk.getByText('强模型复核 · reviewer · 需确认').waitFor()
  await desk.getByText('按风险分流 → 强模型复核').waitFor()
  await desk.getByText('字段或参数对应 · 数值计算').waitFor()
  await desk.getByText('2 次 · 662 Token').waitFor()
  await desk.getByText('修复购物车调用').waitFor()
  await desk.getByText('3% 已占用（含预留）').waitFor()
  assert.deepEqual(await desk.getByLabel('行为反例').locator('dd').allTextContents(),['单价 100，折扣 20%','80','120'])
  assert.equal(await desk.getByText('允许一次').count(),0)
  await screenshot('review-desk')
  await btn('核对本次操作').click()
  await desk.getByText('允许一次').waitFor()
  assert.equal(await desk.locator('.review pre:visible').count(),0)
  await screenshot('desk-summary')
  if(!native){
    const initial=page.viewportSize()
    await page.setViewportSize({width:680,height:660})
    assert.ok(await desk.evaluate(e=>e.scrollWidth<=e.clientWidth))
    const approve=await desk.getByText('允许一次').boundingBox()
    assert.ok(approve.y>=0 && approve.y+approve.height<=660)
    await screenshot('desk-narrow')
    await page.setViewportSize(initial)
  }
  await desk.getByText('核对完整参数与指纹').click()
  await desk.locator('.review pre').filter({hasText:'test-digest'}).waitFor()
  const actionBox=await desk.getByText('允许一次').boundingBox()
  assert.ok(actionBox.y+actionBox.height<=await page.evaluate(()=>innerHeight))
  await screenshot('desk-current')
  await btn('收起操作').click()
  assert.equal(await desk.getByText('允许一次').count(),0)
  await btn('仅看转人工').click()
  assert.equal(await desk.locator('.desk-entry').count(),1)
  assert.equal(await desk.getByText('项目测试需确认').count(),1)
  await btn('关闭审查工作台').click()
  await btn('停用 Auto').click()
  await page.locator('.auto-log').filter({hasText:'已停用'}).waitFor()
  await page.locator('.engineering summary').click()
  await page.getByText(/缺少参数 count/).waitFor()
  await page.locator('.engineering').scrollIntoViewIfNeeded()
  await screenshot('engineering')
  await btn('设置').click()
  await btn('恢复默认').click()
  await btn('关闭设置').click()
  await page.getByRole('tab',{name:'查看接口迁移结果'}).click()
  await reply.locator('h2').waitFor()
  await btn('关闭标签 1').click()
  await btn('允许一次').waitFor()
  assert.equal(await page.getByRole('tab').count(),0)
}
