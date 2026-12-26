// Deterministic, in-memory HTTP fixtures. The read-only branches also inspect a temporary local daemon.
import assert from 'node:assert/strict'

const mark={at:1719000007,seq:72,title:'修改南区配额',step_id:'2',completed:1,total:3,steps:4,files:1}
const paused={...mark,run_id:'pausedrun',session:'paused-example',state:'paused',reason:'第一阶段已通过，等待继续',action:'resume'}
const interrupted={...mark,run_id:'unknownrun',session:'verify-example',state:'unknown',seq:84,title:'校验折扣规则',
  reason:'检测到本机测试回执，等待核验',action:'restore'}
const row={id:'pausedrun',session:paused.session,text:'更新区域配额',mode:'isolated',state:'paused',updated_at:mark.at,plan:[
  {id:'1',state:'completed',title:'修改北区配额'},{id:'2',state:'active',title:mark.title},{id:'review',state:'pending',title:'复核'}
]}
const branch=(id,text,depends_on=[])=>({id,text,depends_on,session:id,state:'completed',run_id:'run'+id,verdict:'pass',files:[id+'.py']})
const original={...branch('regions','更新两个区域的配额',['seed']),can_retry:true,can_decompose:true,
  verdict:'changes_requested',analysis:{kind:'test',summary:'完整测试失败。两个区域的预期值不同。',targets:['test_regions.py']}}
const group={id:'splitgrp',title:'更新区域配额与合计',state:'blocked',revision:0,retries_left:1,concurrency:2,
  test_profile:'python_unittest',tasks:[branch('seed','读取输入'),original,
    {...branch('total','合计',['regions']),state:'blocked',files:[],run_id:null,verdict:null}]}
const proposed={decomposition_id:'split-id',revision:0,task:'regions',run_id:'runregions',planner_model:'reader',max_tasks:4,
  downstream:['total'],previous_edits:[{path:'north.py',line:1,baseline:'QUOTA = 0',failed:'QUOTA = 9'}],reason:'分别修改两个文件，避免在同一轮混淆预期值。',analysis:original.analysis,
  tasks:[{id:'north',text:'修改 north.py',depends_on:[]},{id:'south',text:'修改 south.py',depends_on:[]}]}

export function continuityAPI(path,body){
  const [kind,id,action]=path.split('?')[0].split('/')
  if(kind==='checkpoints')return {items:[paused,interrupted]}
  if(kind==='runs'){
    const point=id===paused.run_id?paused:interrupted
    if(action==='checkpoints'){
      return {current:point,history:['paused','milestone','test','edit','plan'].map((kind,i)=>({...mark,seq:point.seq-i,
        at:point.at-i*60,kind,title:i?'修改北区配额':point.title}))}
    }
    if(action==='resume'){
      assert.deepEqual(body,{checkpoint_seq:point.seq,...(id==='unknownrun'?{verify_receipt:true}:{})})
      if(id==='unknownrun'&&point.seq===84){
        point.seq++
        return {fixtureConflict:'active run or stale checkpoint'}
      }
      row.state='waiting'
      return row
    }
    if(action==='pause'){
      assert.deepEqual(body,{after_step:!row.pause_after_step})
      row.pause_after_step=body.after_step
      return row
    }
    if(id==='pausedrun')return action==='events'?[]:row
  }
  if(kind==='parallel'){
    if(!id)return [group]
    if(action==='decompose'){
      assert.equal(body.task,'regions')
      assert.equal(body.model,'reader')
      assert.equal(body.run_id,original.run_id)
      assert.ok(body.message_id)
      group.decomposition_previews=[proposed]
      return proposed
    }
    if(action==='retry'){
      assert.deepEqual(body,{task:'regions',run_id:original.run_id,decomposition_id:'split-id',
        tasks:[{id:'north',text:'修改 north.py，保留注释',depends_on:[],model:'qwen4'},proposed.tasks[1]]})
      const leaves=['north','south']
      group.decompositions=[{...proposed,tasks:body.tasks,leaves,original,revision:1,at:mark.at}]
      group.tasks=[group.tasks[0],...body.tasks.map(t=>({...branch(t.id,t.text,['seed']),decomposed_from:'regions'})),
        branch('total','合计',leaves)]
      group.revision=1
      group.retries_left=0
      group.state='ready_to_merge'
    }
    if(action==='diff')return {files:[],conflicts:[]}
    return group
  }
}

export async function checkSplit({page,screenshot,fixture,requests,id}){
  const btn=name=>page.getByRole('button',{name,exact:true})
  await btn('并行编码').click()
  await page.locator('.parallel-panel .spec code').filter({hasText:id.slice(0,8)}).waitFor()
  if(fixture){
    await page.locator('.revision summary').click()
    await page.getByLabel('修复建议模型').selectOption('reader')
    await btn('预览拆解').click()
    await page.getByRole('group',{name:'子任务依赖图'}).waitFor()
    assert.ok(!requests.includes('parallel/splitgrp/retry'))
    await page.locator('.split-edit .split-proof summary').click()
    await page.locator('.split-edit pre').filter({hasText:'QUOTA = 9'}).waitFor()
    await page.locator('.split-edit .split-proof summary').click()
    const models=page.getByLabel('子任务模型')
    assert.equal(await models.locator('option[value="reader"]').count(),0)
    await models.selectOption('qwen4')
    await page.getByLabel('子任务目标').fill('修改 north.py，保留注释')
    await btn('north 等待 south').click()
    await btn('south').click()
    await btn('south 等待 north').click()
    assert.equal(await btn('确认拆解并启动').isDisabled(),true)
    await btn('south 等待 north').click()
    await btn('north').click()
    await btn('north 等待 south').click()
    await btn('增加子任务').click()
    await btn('移除子任务 S1').click()
    await page.locator('.split-edit').scrollIntoViewIfNeeded()
    await screenshot('decompose-preview')
    await btn('确认拆解并启动').click()
  }
  await page.locator('.split-log > summary').filter({hasText:'已确认 1'}).waitFor()
  await page.locator('.parallel-panel .heading .badge').filter({hasText:'待整合'}).waitFor()
  assert.equal(await page.locator('.member').filter({hasText:'拆自 regions'}).count(),2)
  await screenshot('decompose-board')
  await page.locator('.split-log > summary').click()
  const panel=page.locator('.split-log')
  for(const text of ['regions · 已拆解','north.py','south.py','total'])await panel.filter({hasText:text}).waitFor()
  await panel.scrollIntoViewIfNeeded()
  await screenshot('decompose-log')
}

export async function checkCheckpoint({page,screenshot,fixture,requests,id}){
  const btn=name=>page.getByRole('button',{name,exact:true})
  const dialog=page.getByRole('dialog',{name:'任务断点'})
  const open=async run=>{
    await btn('更多工具').click()
  await btn('任务断点').click()
    await dialog.getByLabel('查找断点').fill(run.slice(0,8))
    await dialog.locator('.snapshot').filter({hasText:run.slice(0,8)}).click()
  }
  await open(id)
  await dialog.getByRole('button',{name:'继续任务',exact:true}).waitFor()
  await dialog.locator('.checkpoint-log').filter({hasText:'阶段完成'}).waitFor()
  await dialog.locator('.progress-strip').filter({hasText:'1 /'}).waitFor()
  await screenshot('checkpoints-paused')
  if(!fixture)return
  await dialog.getByRole('button',{name:'继续任务',exact:true}).click()
  const option=page.getByLabel('本阶段通过后暂停')
  await option.click()
  await page.waitForFunction(()=>document.querySelector('.stage-controls input')?.checked)
  await option.click()
  await page.waitForFunction(()=>!document.querySelector('.stage-controls input')?.checked)
  await open('unknownrun')
  await btn('核验并恢复').click()
  await btn('确认核验并恢复').waitFor()
  assert.ok(!requests.includes('runs/unknownrun/resume?async=1'))
  await screenshot('checkpoints-verify')
  await btn('返回').click()
  await btn('核验并恢复').click()
  await btn('确认核验并恢复').click()
  await dialog.getByRole('alert').filter({hasText:'断点已变化'}).waitFor()
  await dialog.getByText(/断点 #85/).waitFor()
  assert.equal(requests.filter(p=>p==='runs/unknownrun/resume?async=1').length,1)
  assert.equal(await btn('确认核验并恢复').count(),0)
  await btn('核验并恢复').click()
  await btn('确认核验并恢复').click()
  await dialog.waitFor({state:'hidden'})
  assert.equal(requests.filter(p=>p==='runs/unknownrun/resume?async=1').length,2)
  assert.equal(requests.filter(p=>p==='runs/pausedrun/pause').length,2)
}
