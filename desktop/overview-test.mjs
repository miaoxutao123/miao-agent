import assert from 'node:assert/strict'
import {parallelAPI} from './parallel-test.mjs'

const start=1789000000
const autonomy={planner:'qwen4',decompose:true,rewire:true,takeover:'worker-b'}
const action={task:'regions',kind:'decompose',from_model:'qwen4',model:'worker-b',revision:3,before:[],depends_on:['seed'],
  planner:'qwen4',at:start+200,reason:'根据定向测试发现缺少前置数据。将区域任务拆开，先读取共享配置。',job_id:'job202613',run_id:'regions',children:['north','south']}
const group={id:'overview',title:'分区域调整库存配额与合计',state:'ready_to_merge',revision:3,test_profile:'python_unittest',
  concurrency:2,retries_left:1,max_retries:4,auto_retry:true,quality:parallelAPI('quality'),
  tasks:['seed','north','south','total'].map((id,i)=>({id,run_id:id,session:id,state:'completed',verdict:'pass',
    files:[id+'.py'],text:['准备共享配置','更新北区配额','调整南区库存','汇总两个区域的库存'][i],model:i===1||i===2?'worker-b':'qwen4',
    depends_on:i===3?action.children:i?['seed']:[],decomposed_from:i===1||i===2?'regions':undefined})),
  verifications:[{revision:3,task:'regions',status:'verified',test:'test_limits.Limits.test_snapshot',
    inputs:[{task:'seed',path:'seed.py',symbol:'EPOCH'}],checked:['north','south'],expected:['north','south'],
    reason:'已通过的 seed 提供 seed.py 的 EPOCH，原任务未继承。接手成员全量测试与复核通过。'}],
  automations:[action],decompositions:[{decomposition_id:'tracked',revision:3,leaves:action.children,downstream:['total'],planner_model:'qwen4',
    tasks:action.children.map(id=>({id,depends_on:[],text:'编辑 '+id+'.py'})),reason:action.reason,original:{id:'regions',strategy:{label:'停止自动重试'},
    history:[{strategy:{label:'回执纠偏'}},{strategy:{label:'追踪调用链'}}]}}],
  watch:{state:'finished',id:'watch014',started_at:start,expires_at:start+3600,idle_minutes:15,last_progress_at:start+395,
    elapsed_seconds:395,idle_seconds:0,receipts:[
      {seq:14,at:start+395,task:'total',run_id:'total',kind:'review',result:'pass'},
      {seq:13,at:start+388,task:'total',run_id:'total',kind:'test_result',result:0},
      {seq:8,at:start+200,task:'regions',run_id:'regions',kind:'autonomy'}],
    used:14,max_approvals:16,paths:['seed.py','north.py','south.py','total.py'],autonomy,history:[],reason:'成员已完成，等待人工整合'}}
const groups=[group]
const runs=['isolate-01','isolate-02']
export function overviewAPI(path,data){
  if(path==='activity')return {runs:[],local_jobs:[],watches:[]}
  if(path==='models')return {qwen4:{tools:true,reliability:{completed:8,failed:1,unknown:0},inflight:1,max_inflight:2,queued:0},'worker-b':{tools:true,inflight:2,max_inflight:2,via_proxy:true,queued:1}}
  if(path==='quality')return group.quality
  if(path==='quality/history')return {runs:runs.map((run_id,i)=>({...parallelAPI(path).runs[1],run_id,comparable:true,models:[i?'worker-b':'qwen4']})),truncated:false}
  if(path.endsWith('/isolation'))return {files:[{eligible:true}],published:false,truncated:false,
    diff:'--- a/pages.py\n+++ b/pages.py\n@@ -1,2 +1,2 @@\n def pages(n, size):\n-    return n // size\n+    return (n + size - 1) // size\n'}
  if(path==='quality/contest'){
    assert.deepEqual(data.runs,runs)
    assert.deepEqual(data.budget,{limit:3,max_calls:14,max_tokens:11400})
    return {selected:runs[0],decision:{action:'stop',reason:'verified',remaining_tokens:3000,remaining_calls:5},
      totals:{calls:9,tokens:8400},distinct:1,duplicates:1,ranked:runs.map((id,i)=>({id,rank:i+1,reason:i?'duplicate':'verified',
      usage:{model_calls:i?5:4,metered_calls:i?5:4,total_tokens:i?4800:3600,priced_calls:i?5:0,cost_micros:i?14200:null},
        model:i?'worker-b':'qwen4',patch_sha256:'unique',duplicate_of:i?runs[0]:null,test:'pass',review:'pass',changed_lines:3}))}
  }
  if(path==='parallel'){
    if(!data)return groups
    assert.ok(data.deferred&&data.auto_retry&&data.max_retries===3&&data.tasks.every(t=>t.model==='qwen4'))
    groups.unshift({...data,id:'waiting',state:'paused',revision:0,retries_left:3,watch:{state:'off'},quality:group.quality,
      tasks:data.tasks.map(t=>({...t,files:[],state:'queued'}))})
    return groups[0]
  }
  if(path==='parallel/waiting/watch'){
    assert.equal(data.action,'start')
    assert.deepEqual(data.autonomy,autonomy)
    assert.deepEqual(data.paths,['north.py','south.py'])
    assert.ok(data.start_at>Date.now()/1000&&data.idle_minutes===20)
    return groups[0].watch={...data,id:'next-run',state:'active',used:0,history:[],started_at:data.start_at,
      next_start_at:data.start_at,expires_at:data.start_at+3600}
  }
  if(path.endsWith('/diff'))return {files:[],conflicts:[]}
  if(path.startsWith('parallel/'))return groups.find(g=>path==='parallel/'+g.id)
  if(path.endsWith('/events?after=0'))return []
}

export async function checkContest({page,screenshot,ids=runs,selected=runs[0]}){
  const btn=name=>page.getByRole('button',{name,exact:true})
  await btn('代码工作台').click()
  await btn('质量看板').click()
  const panel=page.locator('.compare-runs')
  await panel.locator('summary').click()
  for(const id of ids)await panel.locator('label[title="'+id+'"] input').check()
  if(ids===runs){
    await panel.getByLabel('候选上限').fill('3')
    await panel.getByLabel('调用上限').fill('14')
    await panel.getByLabel('Token 上限').fill('11400')
  }
  await btn('比较候选').click()
  const result=panel.locator('section')
  await result.filter({hasText:selected?'建议查看 '+selected.slice(0,10):'没有符合条件的方案'}).waitFor()
  assert.equal(await result.getByRole('button').count(),ids.length)
  await result.scrollIntoViewIfNeeded()
  await screenshot('competition-ranked')
  await btn('并排审查').click()
  const pair=page.getByRole('dialog',{name:'并排审查补丁'})
  await pair.locator('.patch').nth(1).waitFor()
  if(ids.length>2){
    const left=await pair.getByLabel('左侧候选').inputValue()
    await pair.getByLabel('右侧候选').selectOption(ids.findLast(id=>id!==left))
    await pair.locator('.patch').nth(1).waitFor()
  }
  if(ids===runs)await pair.filter({hasText:'建议停止'}).waitFor()
  assert.equal(await pair.locator('.patch .plus').count()>=2,true)
  if(ids===runs){
    await pair.getByText(/费用 0.0142/).waitFor()
    await pair.getByText(/3,600 Token.*未计价/).waitFor()
  }
  await screenshot('competition-pair')
  await btn('关闭并排审查').click()
}

export async function checkOverview({page,screenshot,id,fixture,takeover,watch}){
  const btn=name=>page.getByRole('button',{name,exact:true})
  await btn('更多工具').click()
  await btn('运行监控').click()
  await page.getByLabel('筛选监控').fill(id)
  await page.locator('.overview-groups button').click()
  const panel=page.locator('.overview-detail')
  await panel.filter({hasText:id.slice(0,8)}).waitFor()
  await page.getByRole('group',{name:'实时任务拓扑'}).waitFor()
  await screenshot(watch?'watch-overview':'overview-topology')
  const graph=page.getByRole('group',{name:'实时任务拓扑'})
  await graph.getByRole('button').first().click()
  await panel.locator('.node-info').filter({hasText:'影响下游'}).waitFor()
  if(fixture){
    await panel.locator('.node-info').filter({hasText:'影响下游　3'}).waitFor()
    await panel.locator('.node-info').getByRole('button',{name:'total',exact:true}).click()
    await panel.locator('.node-info').filter({hasText:'全部上游　3'}).waitFor()
  }
  await panel.locator('.node-info').scrollIntoViewIfNeeded()
  await screenshot(watch?'watch-trace':'overview-trace')
  await btn('退出追踪').click()
  const replay=panel.locator('.receipt-player')
  await replay.locator('summary').click()
  await btn('上一条回执').click()
  await replay.filter({hasText:'已固定'}).waitFor()
  if(fixture)await replay.filter({hasText:'退出码 0'}).waitFor()
  await screenshot(watch?'watch-replay':'overview-replay')
  await btn('跟随最新').click()
  await replay.locator('summary').click()
  if(fixture){
    const search=page.getByLabel('筛选监控')
    await search.fill('worker-b')
    await page.locator('.overview-groups button').filter({hasText:'库存'}).waitFor()
    await search.fill('no-such-worker')
    await page.locator('.overview-groups').filter({hasText:'没有匹配的任务组'}).waitFor()
    await search.fill('')
  }
  if(!watch){
    const log=panel.locator('.automation-log')
    for(const s of ['独立启动 → seed','回执纠偏 → 追踪调用链 → 停止自动重试','qwen4 → '+takeover])await log.filter({hasText:s}).waitFor()
    await log.locator('.cause-proof').waitFor()
    if(fixture)await log.filter({hasText:'根因已核验 2/2'}).waitFor()
    await log.scrollIntoViewIfNeeded()
    await screenshot('autonomy-handover')
  }else await panel.filter({hasText:'6 / 6'}).waitFor()
  if(fixture){
    await page.locator('.overview-tabs button').filter({hasText:'在途'}).click()
    await page.locator('.overview-runs button').first().waitFor()
  }
  await page.locator('.overview-tabs button').filter({hasText:'用量'}).click()
  await page.locator('.utilization').filter({hasText:'qwen4'}).waitFor()
  if(fixture){
    await page.locator('.utilization').filter({hasText:'经代理连接'}).waitFor()
    await page.locator('.utilization').filter({hasText:'完成 8'}).waitFor()
  }
  await screenshot('overview-usage')
  await btn('关闭运行监控').click()
  if(!fixture)return
  await checkContest({page,screenshot})
  await btn('并行编码').click()
  await btn('新建任务组').click()
  await page.getByLabel('任务组名称').fill('下个时段调整区域库存')
  for(const member of ['A1','A2']){
    await page.getByLabel(member+' 任务').fill('更新 '+member+' 的库存')
    await page.getByLabel(member+' 模型').selectOption('qwen4')
  }
  await page.getByLabel('组重试上限').selectOption('3')
  await page.getByLabel('测试失败自动重试').check()
  await page.getByLabel('延后启动').check()
  await btn('保存任务图').click()
  await btn('立即启动').waitFor()
  await btn('自动值守').click()
  const dialog=page.getByRole('dialog',{name:'自动值守'})
  await page.getByLabel('值守文件').fill('north.py\nsouth.py')
  await dialog.locator('.watch-options summary').click()
  const when=new Date(Date.now()+1800000)
  await dialog.locator('input[type=datetime-local]').fill(new Date(+when-when.getTimezoneOffset()*60000).toISOString().slice(0,16))
  await page.getByLabel('无进展转人工（分钟）').fill('20')
  await page.getByLabel('授权自主编排').check()
  await page.getByLabel('自主规划模型').selectOption('qwen4')
  await page.getByLabel('允许拆解失败成员').check()
  await page.getByLabel('允许调整前置').check()
  const consent=page.getByLabel(/我信任此项目/)
  await consent.check()
  await page.getByLabel('接管模型').selectOption('worker-b')
  assert.ok(!await consent.isChecked())
  await consent.check()
  await btn('确认开启值守').scrollIntoViewIfNeeded()
  await screenshot('autonomy-setup')
  await btn('确认开启值守').click()
  await dialog.filter({hasText:'已排期'}).waitFor()
  await dialog.filter({hasText:'20 分钟无进展转人工'}).waitFor()
  await screenshot('autonomy-scheduled')
}
