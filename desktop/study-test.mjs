import assert from 'node:assert/strict'

function delivery(attempt){
  const state=attempt===4?'failed':attempt===5?'running':'merged'
  const merged=state==='merged'
  const tasks=[
    {id:'source_lines',path:'source_lines.py',status:'passed',model:'qwen4',depends_on:[],attempts:1,checks:20,diagnostic:'',sha256:'a'.repeat(64)},
    {id:'source_parser',path:'source_parser.py',status:merged?'passed':'failed',model:'qwen4',depends_on:['source_lines'],
      attempts:merged?3:2,checks:8,sha256:merged?'b'.repeat(64):'',diagnostic:'<em>UTF-8 偏移</em>\n期望 8，得到 6'},
    {id:'source_ast',path:'source_ast.py',status:merged?'passed':'pending',model:'qwen4',depends_on:['source_parser'],
      attempts:merged?1:0,checks:merged?6:0,diagnostic:'',sha256:merged?'c'.repeat(64):''}
  ]
  return {state,history:[],revision:attempt,total:3,passed:merged?3:1,attempts:merged?5:3,repairs:merged?2:1,
    checks:merged?34:28,differences:merged?0:1,target:'python-parser',tasks,commit:merged?'c72aa75dd9f1b8fa15ac180f001fc50db4b78ab2':''}
}

export function studyAPI(attempt){
  if(attempt===2)return {fixtureConflict:'快照暂不可用'}
  return {
    snapshot:attempt===1?'a94c164f13572142':'027deda518fac209',
    summary:{files:54,lines:13608,tasks:4,leaves:32,ready:1,completed:1,failed:1,cycles:0,depth:4},
    tasks:[
      {id:'M001',path:'src/buffer.c',lines:920,leaves:3,depends_on:[],status:'completed',model:'qwen4',reason:'短文件，局部转换'},
      {id:'M002',path:'src/parser/inlines.c',lines:3456,leaves:8,depends_on:['M001'],status:'failed',model:'worker-b',reason:'跨模块依赖，需联查词法和解析逻辑'},
      {id:'M003',path:'extensions/table.c',lines:1224,leaves:4,depends_on:['M001'],status:'ready',model:'qwen4',reason:'依赖已满足'},
      {id:'M004',path:'src/中文/render/<tag>.c',lines:8008,leaves:17,depends_on:['M002','M003'],status:'blocked',model:'worker-b',reason:'等待解析器和表格扩展'}
    ],
    memory:{project:1,module:4,file:54,decision:3},
    delivery:attempt===3?null:attempt>=4&&attempt<=6?delivery(attempt):undefined,
    semantic:attempt===1?{suite:'markdown',total:92,passed:91,failed:1,properties:12,smallest:'<em>中文</em>\n'}:null
  }
}

export async function checkStudy({page,screenshot,requests,native,fixture,requireDelivery}){
  const button=name=>page.getByRole('button',{name,exact:true})
  const reads=()=>requests.filter(p=>p==='project/study').length
  await button('代码工作台').click()
  assert.equal(reads(),0)
  await button('项目分析').click()
  const panel=page.locator('.study')
  await panel.locator('.study-overview').waitFor({timeout:180000})
  const list=panel.locator('.study-tasks button'), detail=panel.locator('.study-detail')
  const coding=button('递归编码')
  const progress=panel.locator('.delivery')
  if(!fixture){
    if(await list.count())await list.last().click()
    await screenshot('study-live')
    if(requireDelivery)assert.equal(await coding.count(),1,'Study snapshot has no delivery')
    if(await coding.count()){
      await coding.click()
      await progress.waitFor()
      assert.match(await progress.innerText(),/通过 \d+\/\d+/)
      assert.match(await progress.innerText(),/行为差异 \d+ 项/)
      if(await list.count())assert.match(await detail.innerText(),/执行模型/)
      await screenshot('delivery-live')
    }
    return
  }
  assert.equal(await coding.count(),0)
  assert.equal(reads(),1)
  assert.equal(await list.count(),4)
  const records=panel.locator('.study-records')
  assert.match(await records.innerText(),/通过 91\/92/)
  assert.match(await records.innerText(),/项目 1 · 模块 4 · 文件 54 · 决策 3/)
  await records.locator('summary').click()
  assert.equal(await records.locator('pre').innerText(),'<em>中文</em>\n')
  assert.equal(await records.locator('em').count(),0)
  await records.locator('summary').click()
  const filter=page.getByLabel('筛选任务状态')
  await filter.selectOption('failed')
  assert.equal(await list.count(),1)
  assert.match(await detail.innerText(),/跨模块依赖/)
  await detail.getByRole('button',{name:'M004'}).click()
  assert.equal(await list.count(),4)
  assert.match(await detail.innerText(),/中文\/render\/<tag>/)
  await detail.getByRole('button',{name:'M002'}).click()
  assert.match(await detail.innerText(),/worker-b/)
  await screenshot('study')
  await filter.selectOption('ready')
  assert.match(await detail.innerText(),/M003/)
  await page.getByLabel('搜索分析任务').fill('not-a-task')
  await panel.getByText('没有匹配的任务。').waitFor()
  await page.getByLabel('搜索分析任务').fill('TABLE')
  assert.equal(await list.count(),1)
  assert.equal(reads(),1)
  await button('重新分析').click()
  await panel.getByRole('alert').waitFor()
  assert.match(await panel.getByRole('alert').innerText(),/快照暂不可用.*仍显示上次快照/)
  assert.match(await detail.innerText(),/M003/)
  await button('重新分析').click()
  await records.getByText(/暂无验证快照/).waitFor()
  assert.equal(reads(),3)
  assert.match(await detail.innerText(),/M003/)
  if(!native){
    await page.setViewportSize({width:660,height:720})
    await page.emulateMedia({colorScheme:'dark'})
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth))
    await screenshot('study-compact')
  }
  assert.equal(await coding.count(),0)
  await button('重新分析').click()
  await coding.click()
  await progress.waitFor()
  assert.match(await progress.innerText(),/失败 · 第 4 版/)
  assert.match(await progress.innerText(),/修复 1 次/)
  assert.match(await progress.innerText(),/行为差异 1 项/)
  assert.match(await progress.innerText(),/尚无提交/)
  assert.match(await detail.innerText(),/source_parser · 失败/)
  assert.match(await detail.innerText(),/尝试 2 次/)
  assert.equal(await detail.locator('pre').innerText(),'<em>UTF-8 偏移</em>\n期望 8，得到 6')
  assert.equal(await detail.locator('em').count(),0)
  await filter.selectOption('retry')
  assert.equal(await list.count(),1)
  await detail.getByRole('button',{name:'source_lines'}).click()
  assert.match(await detail.innerText(),/source_lines\.py/)
  assert.equal(await list.count(),3)
  await detail.getByRole('button',{name:'source_parser'}).click()
  await filter.selectOption('pending')
  assert.match(await detail.innerText(),/source_ast/)
  await filter.selectOption('failed')
  assert.match(await detail.innerText(),/source_parser/)
  assert.equal(reads(),4)
  if(!native){
    await page.setViewportSize({width:480,height:750})
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth))
  }
  await screenshot('delivery-failed')
  await filter.selectOption('')
  await button('重新分析').click()
  await progress.getByText(/进行中 · 第 5 版/).waitFor()
  await button('重新分析').click()
  await progress.getByText(/已合并 · 第 6 版/).waitFor()
  assert.match(await progress.innerText(),/通过 3\/3/)
  assert.match(await progress.innerText(),/行为差异 0 项/)
  assert.match(await progress.innerText(),/c72aa75dd9f1b8fa15ac180f001fc50db4b78ab2/)
  assert.match(await detail.innerText(),/重试后通过/)
  if(!native)await page.setViewportSize({width:1290,height:850})
  await screenshot('delivery-merged')
  await button('项目拆解').click()
  assert.equal(await list.count(),4)
  assert.equal(reads(),6)
  await coding.click()
  await button('重新分析').click()
  await coding.waitFor({state:'hidden'})
  assert.equal(await list.count(),4)
  assert.equal(reads(),7)
  await button('返回会话').click()
}
