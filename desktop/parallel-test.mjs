// A deterministic daemon fixture for creation, dependency scheduling and whole-file conflict decisions.
import assert from 'node:assert/strict'
const sample=['north.py','south.py','total.py']
const metrics={runs:3,finished:3,edited:3,first_passed:2,first_pass_rate:2/3,reviewed:3,review_passed:3,review_pass_rate:1,
  reworked:1,rework_passed:1,rework_success_rate:1,tested:3,test_coverage:1,full_passed:3,full_pass_rate:1,
  elapsed_s:21,total_tokens:10950,cost_micros:360000,token_coverage:1,cost_coverage:.8}
const profiles={test_profile:'python_unittest',concurrency:2,max_reworks:1}
const task=(id,text,i)=>({id,text,state:'completed',verdict:'pass',run_id:'branch'+id,session:'run'+id,
  depends_on:i===2?['A1','A2']:[],files:[sample[i]]})
const first={id:'parallelone',title:'区域配额与合计',...profiles,state:'reviewed',quality:metrics,
  tasks:['更新北区配额','更新南区配额','读取两个区域的配额并更新合计'].map((t,i)=>task('A'+(i+1),t,i)),
  integration:{run_id:'parallelone',session:'mergeone',state:'completed',verdict:'pass',published:false}}
const groups=[first]
let planningId
const versions={A1:'RATE = 3',A2:'RATE = 5'}
const patch=(path,line)=>'--- a/'+path+'\n+++ b/'+path+'\n@@ -1 +1 @@\n-'+line.split(' =')[0]+' = 0\n+'+line
const conflict={path:'rate.py',agents:['A1','A2'],variants:Object.entries(versions).map(([agent,line])=>({
  agent,diff:patch('rate.py',line)})),conflict:true,diff:''}
const manual={path:'tax.py',agents:['A1','A2'],conflict:true,diff:'',base_text:'TAX = 0\r\n',base_sha256:'before',
  blocks:[{conflict:false,merged:'TAX = '},{conflict:true,base:'0',variants:{A1:'1',A2:'2'}},{conflict:false,merged:'\r\n'}],
  variants:['A1','A2'].map((agent,i)=>({agent,text:'TAX = '+(i+1)+'\r\n',sha256:'draft'+i,diff:patch('tax.py','TAX = '+(i+1))}))}
const expectedText='TAX = 3  # 合并\r\n'
const stamps={base_sha256:'before',variants_sha256:{A1:'draft0',A2:'draft1'}}
const approval={state:'waiting',id:'op',fingerprint:'fingerprint',expires:Math.floor(Date.now()/1000)+300,body:{
  name:'edit_files',arguments:{edits:[{path:'rate.py',old:'RATE = 0',new:'RATE = 5',expected_sha256:'original'}]}}}

export function parallelAPI(path,data){
  const [kind,id,action]=path.split('?')[0].split('/')
  if(kind==='models')return {qwen4:{tools:true,max_inflight:2,inflight:0},critic:{tools:false,max_inflight:1,inflight:0}}
  if(kind==='project'&&id==='tree')return {files:[...sample,'test_limits.py','src/order.py'].map(path=>({path,lines:3,language:'python'})),truncated:false}
  if(kind==='project'&&id==='file'){
    const params=new URLSearchParams(path.split('?')[1])
    assert.equal(params.get('run_id'),'parallelone')
    assert.equal(params.get('path'),'test_limits.py')
    return {path:'test_limits.py',language:'python',start_line:1,lines:['import unittest','class Limits(unittest.TestCase):','    def test_snapshot(self):'],total_lines:3}
  }
  if(kind==='quality'&&id==='history')return {truncated:false,runs:Array.from({length:19},(_,i)=>({
    run_id:'sample'+i,at:1719000000+i*7200,state:'completed',models:['qwen4','critic'],test_profile:i%3===0?'pytest':'go',edited:true,tested:true,
    full_passed:i%4!==0,first_passed:i%3!==0,review_passed:i%5===0?null:i%4!==0,reworked:i%3===0,
    total_tokens:2600+i*175,elapsed_s:8+i*11%26,cost_micros:i%4===2?null:2600+i*200}))}
  if(kind==='quality')return {...metrics,runs:4,finished:4,reviewed:4,review_passed:4}
  if(kind==='parallel'){
    if(id==='plan'){
      assert.equal(data.model,'critic')
      assert.equal(data.review_model,'critic')
      assert.equal(data.audit_model,'qwen4')
      assert.ok(!data.tasks)
      assert.equal(data.auto_retry,true)
      planningId=data.message_id
      return {...data,model:'critic',tasks:[{id:'A1',text:'标准价格',depends_on:[]},{id:'A2',text:'促销定价',depends_on:[]}],
        evidence:[{path:'rate.py',name:'rate',line:1,snippet:'RATE = 0'}]}
    }
    if(!id){
      if(!data)return groups
      assert.deepEqual(data.tasks.map(t=>t.depends_on),[[],[],['A1','A2']])
      assert.equal(data.test_profile,'pytest')
      assert.equal(data.concurrency,3)
      assert.equal(data.max_reworks,2)
      assert.equal(data.message_id,planningId)
      assert.equal(data.review_model,'critic')
      assert.equal(data.audit_model,'qwen4')
      assert.ok(!data.model)
      assert.equal(data.tasks[0].model,'qwen4')
      assert.equal(data.tasks[1].text,'调整促销价格')
      assert.equal(data.max_retries,3)
      assert.equal(data.auto_retry,false)
      const group={...data,id:'parallelnew',state:'waiting',quality:metrics,
        tasks:data.tasks.map((t,i)=>({...t,state:i===0?'waiting':i===1?'completed':'queued',
          session:'task'+i,run_id:i<2?'sub'+i:null,files:['rate.py'],pending:i===0?'edit_files':null}))}
      group.state='blocked'
      group.revision=0
      group.can_revise=true
      group.tasks[2].can_rewire=true
      group.retries_left=3
      Object.assign(group.tasks[0],{state:'blocked',pending:null,attempt:1,run_id:'failedrun',can_retry:true,
        analysis:{kind:'test',summary:'定向检查未通过',targets:['test_limits.py']}})
      groups.unshift(group)
      return group
    }
    const group=groups.find(g=>g.id===id)
    if(action==='revise'){
      assert.equal(data.revision,0)
      assert.ok(data.message_id)
      assert.deepEqual(data.add,[{id:'A4',text:'检查边界情况',depends_on:[],model:'qwen4'}])
      assert.deepEqual(data.dependencies,{A3:['A1','A2','A4']})
      group.revision=1
      group.amendments=[{...data,revision:1}]
      group.tasks[2].depends_on=data.dependencies.A3
      group.tasks.push({...data.add[0],state:'queued',run_id:null,files:[]})
    }
    if(action==='repair'){
      assert.equal(data.model,'critic')
      assert.equal(data.task,'A1')
      assert.equal(data.run_id,'failedrun')
      assert.ok(data.message_id)
      group.repairs=[{...data,revision:1,planner_model:'critic',repair_id:'proposal1',
        reason:'测试需要整数价格。',text:'改为整数',depends_on:[]}]
      return group.repairs[0]
    }
    if(action==='retry'){
      group.revision=2
      assert.deepEqual(data,{repair_id:'proposal1',task:'A1',run_id:'failedrun',text:'使用整型标准定价',model:'',depends_on:[]})
      group.retries_left=2
      group.state='waiting'
      Object.assign(group.tasks[0],{state:'waiting',pending:'edit_files',attempt:2,can_retry:false,model:'',
        history:[{run_id:'failedrun',state:'blocked'}],text:data.text,run_id:'sub0'})
    }
    if(action==='diff'){
      if(group===first)return {files:sample.map((path,i)=>({path,agents:['A'+(i+1)],conflict:false,variants:[],
        diff:patch(path,path.split('.')[0].toUpperCase()+' = '+[120,547,667][i])})),conflicts:[]}
      return {files:[conflict,manual],conflicts:['rate.py','tax.py']}
    }
    if(action==='integrate'){
      assert.deepEqual(data,{resolutions:{'rate.py':'A2','tax.py':{text:expectedText,...stamps}}})
      manual.resolution=data.resolutions['tax.py']
      manual.diff=patch('tax.py',expectedText)
      conflict.diff=conflict.variants[1].diff
      group.state='integrating'
      group.integration={run_id:id,session:'mergenew',state:'waiting',pending:'edit_files',published:false}
    }
    if(action==='cancel')group.state='cancelled'
    if(action==='discard')group.state='discarded'
    return group
  }
  if(kind!=='runs')return
  for(const group of groups){
    const member=group.tasks.find(t=>t.run_id===id)
    const item=member||group.integration
    if(item?.run_id!==id)continue
    if(action==='events'&&id==='sub0'&&path.endsWith('after=0'))return [{seq:9,at:1719000001,kind:'parallel_context',
      body:{previous_attempt:{analysis:{summary:'定向检查未通过'},note:'审批不会继承',run_id:'failedrun'}}}]
    if(action==='events')return member?.id==='A3'&&path.endsWith('after=0')?[{seq:1,at:1719000000,kind:'parallel_context',
      body:{files:sample.slice(0,2),tasks:group.tasks.slice(0,2).map(t=>({id:t.id,summary:'已复核'}))}}]:[]
    const files=member?.files||(group===first?sample:['rate.py'])
    const isolation={id,source:'D:/Studio',workspace:'D:/Studio/worktrees/'+id,head:'9982aa41',file_count:4}
    if(action==='isolation')return {...isolation,files:files.map(path=>({path,eligible:true,status:'modified'})),
      diff:'-old\n+new',truncated:false,skipped:[],published:false}
    if(action==='approvals'){
      assert.deepEqual(data,{allow:true,fingerprint:approval.fingerprint})
      group.state='ready_to_merge'
      group.tasks.forEach((t,i)=>Object.assign(t,{state:'completed',run_id:'sub'+i,verdict:'pass',pending:null}))
    }
    const pending=item.state==='waiting'?(member?approval:{...approval,body:{...approval.body,
      arguments:{edits:[...approval.body.arguments.edits,{path:'tax.py',old:manual.base_text,new:expectedText,expected_sha256:manual.base_sha256}]},
      binding:{parallel_group:id,resolutions:{'rate.py':'A2','tax.py':{...stamps,merged_sha256:'combined12345'}}}}}):null
    return {id,text:member?.text||'整合 '+group.title,session:item.session,state:item.state,mode:'isolated',isolation,
      test_profile:group.test_profile,parallel:{id:group.id,task:member?.id||null},selector:'role:code',pending,
      review:item.verdict?{verdict:'pass',summary:'完整回归测试通过。'}:null}
  }
}

export async function checkParallel({page,id,screenshot,fixture,requests}){
  const btn=name=>page.getByRole('button',{name,exact:true})
  const text=value=>page.getByText(value,{exact:true}).first()
  const poll=async title=>page.locator('.parallel-panel .heading .badge').filter({hasText:title}).waitFor()
  await btn('并行编码').click()
  await page.locator('.parallel-panel .spec code').filter({hasText:id.slice(0,8)}).waitFor()
  await poll('已复核')
  await page.getByRole('group',{name:'任务依赖图'}).waitFor()
  assert.equal(await page.locator('.member.completed').count(),3)
  await text('依赖 A1 + A2').waitFor()
  await page.locator('.group-quality .totals').filter({hasText:'3 / 3'}).waitFor()
  await screenshot('parallel-overview')
  await btn('任务时间线').click()
  await page.locator('.activity-log button').first().waitFor()
  await screenshot('parallel-activity')
  await btn('任务时间线').click()
  await btn('查看任务 A3').click()
  await btn('返回并行任务组').waitFor()
  await page.locator('.trace summary').filter({hasText:'已继承前置任务'}).click()
  await page.locator('.trace pre').filter({hasText:'north.py'}).first().waitFor()
  await btn('审查隔离改动').click()
  await page.locator('.tree-review .notice').filter({hasText:'由并行任务组管理'}).waitFor()
  assert.equal(await btn('申请回写').count(),0)
  assert.equal(await btn('清理隔离工作树').count(),0)
  await screenshot('parallel-member')
  await btn('返回并行任务组').click()
  for(const path of sample){
    const candidate=page.locator('details.candidate').filter({has:page.locator('summary').filter({hasText:path})})
    await candidate.waitFor()
    if(!await candidate.evaluate(el=>el.open))await candidate.locator('summary').click()
    await candidate.locator('.patch .plus').filter({hasText:path.split('.')[0].toUpperCase()+' ='}).first().waitFor()
  }
  await page.locator('.candidate').last().scrollIntoViewIfNeeded()
  await screenshot('parallel-files')
  await btn('查看整合运行').click()
  await btn('审查隔离改动').click()
  await text('3 / 3 可回写').waitFor()
  assert.equal(await btn('申请回写').isEnabled(),true)
  await screenshot('parallel-integration')
  await btn('质量看板').click()
  await page.locator('.code-desk .quality .totals').filter({hasText:'4 / 4'}).waitFor()
  await screenshot('parallel-quality')
  await page.locator('.trend-bars button').first().waitFor()
  await page.getByLabel('趋势指标').selectOption('2')
  await page.getByLabel('趋势模型').selectOption(fixture?'critic':'qwen4')
  await page.getByLabel('趋势结果').selectOption(fixture?'未通过':'通过')
  assert.equal(await page.locator('.trend-bars button').count(),4)
  await page.getByLabel('趋势预设').selectOption(fixture?'pytest':'python_unittest')
  assert.equal(await page.locator('.trend-bars button').count(),fixture?1:4)
  await page.locator('.trend-subset').filter({hasText:fixture?'0 / 1':'4 / 4'}).waitFor()
  await page.getByLabel('趋势预设').selectOption('')
  await page.getByLabel('趋势结果').selectOption('')
  await page.locator('.trend-bars button').first().click()
  await page.locator('.trend').scrollIntoViewIfNeeded()
  await screenshot('parallel-history')
  await btn('项目文件').click()
  await page.getByLabel('筛选文件').fill('test_limits')
  await btn('test_limits.py').click()
  await page.locator('.source-lines').filter({hasText:'class Limits'}).waitFor()
  await page.getByLabel('跳至行列').fill('2:7')
  await btn('跳转').click()
  await btn('语义定位 2:7').waitFor()
  await screenshot('parallel-source')
  if(!fixture)return
  await btn('返回并行任务组').click()
  await btn('新建任务组').click()
  await page.getByLabel('任务组名称').fill('对照价格方案')
  await page.getByLabel('规划模型').selectOption('critic')
  const audit=page.getByLabel('交叉复核模型',{exact:true})
  const primary=page.getByLabel('复核模型',{exact:true})
  assert.equal(await audit.isDisabled(),true)
  await primary.selectOption('critic')
  await audit.selectOption('qwen4')
  await primary.selectOption('')
  assert.equal(await audit.isDisabled(),true)
  assert.equal(await audit.inputValue(),'')
  await primary.selectOption('critic')
  assert.equal(await audit.locator('option[value="critic"]').count(),0)
  await audit.selectOption('qwen4')
  const auto=page.getByLabel('测试失败自动重试')
  assert.equal(await auto.isChecked(),false)
  await auto.check()
  await btn('自动拆解').click()
  await page.locator('.plan-evidence summary').click()
  await page.locator('.plan-evidence').filter({hasText:'rate.py'}).waitFor()
  assert.equal(await page.getByLabel('A1 任务').inputValue(),'标准价格')
  assert.equal(await page.getByLabel('A1 模型').locator('option[value="critic"]').count(),0)
  await page.getByLabel('A1 模型').selectOption('qwen4')
  await page.getByLabel('组重试上限').selectOption('3')
  assert.equal(await btn('任务时间线').count(),0)
  await screenshot('parallel-planning')
  await page.getByLabel('A1 任务').fill('调整标准定价')
  await page.getByLabel('A2 任务').fill('调整促销价格')
  await btn('添加任务').click()
  await page.getByLabel('A3 任务').fill('复查两套方案')
  await btn('A3 依赖 A1').click()
  await btn('A3 依赖 A2').click()
  await page.getByLabel('并发上限').selectOption('3')
  await page.getByLabel('测试预设',{exact:true}).selectOption('pytest')
  await page.getByLabel('并行返工上限').selectOption('2')
  await screenshot('parallel-create')
  await auto.uncheck()
  await btn('启动任务组').click()
  await poll('已停止')
  await text('自动重试关 · 剩余 3 次').waitFor()
  await btn('调整编排').click()
  await btn('追加任务').click()
  await page.getByLabel('追加任务模型').selectOption('qwen4')
  await page.getByLabel('追加任务内容').fill('检查边界情况')
  const graph=page.getByRole('group',{name:'编排预览'})
  await graph.getByRole('button').filter({hasText:'A3'}).dragTo(graph.getByRole('button').filter({hasText:'A4'}))
  assert.equal(await btn('A4 前置 A3').getAttribute('aria-pressed'),'true')
  await page.locator('.switch-tasks').getByText('A3').click()
  await graph.getByRole('button').filter({hasText:'A4'}).click()
  await text('存在循环依赖，请修改前置关系。').waitFor()
  assert.equal(await btn('确认调整').isEnabled(),false)
  await page.locator('.switch-tasks').getByText('A4').click()
  await btn('A4 前置 A3').click()
  await page.getByRole('group',{name:'编排预览'}).scrollIntoViewIfNeeded()
  await screenshot('parallel-revise')
  await btn('确认调整').click()
  await text('版本 1').waitFor()
  await text('依赖 A1 + A2 + A4').waitFor()
  await page.locator('.revision summary').click()
  await text('定向检查未通过').waitFor()
  await page.getByLabel('修复建议模型').selectOption('critic')
  await btn('预览修复').click()
  await text('测试需要整数价格。').waitFor()
  assert.ok(!requests.includes('parallel/parallelnew/retry'))
  await btn('采用建议并编辑').click()
  assert.equal(await page.getByLabel('修订任务').inputValue(),'改为整数')
  await page.getByLabel('修订任务').fill('使用整型标准定价')
  await page.getByLabel('重试模型').selectOption('')
  await screenshot('parallel-retry')
  await btn('仅重试 A1').click()
  await poll('等待审批')
  await text('过往尝试').waitFor()
  assert.equal(await btn('查看任务 A3').isDisabled(),true)
  await btn('查看任务 A1').click()
  await page.locator('.trace summary').filter({hasText:'前次失败依据'}).waitFor()
  await btn('允许一次').click()
  await page.locator('header .completed').waitFor()
  await btn('返回并行任务组').click()
  await poll('待整合')
  await text('冲突').waitFor()
  assert.equal(await btn('任务时间线').count(),1)
  assert.equal(await btn('创建整合运行').isDisabled(),true)
  await page.getByLabel('采用 A2 的完整文件').first().check()
  await page.locator('.compare .base').filter({hasText:'RATE = 0'}).waitFor()
  await screenshot('parallel-conflict')
  assert.equal(await btn('创建整合运行').isDisabled(),true)
  const editor=btn('手动合并 · 查看完整版本')
  await editor.click()
  assert.deepEqual(await page.locator('.merge-sources pre').allTextContents(),['TAX = 0\r\n','TAX = 1\r\n','TAX = 2\r\n'])
  await btn('从A2起草').click()
  const field=page.getByLabel('合并结果',{exact:true})
  assert.equal(await field.inputValue(),'TAX = 2\n')
  await btn('按块选用').click()
  assert.equal(await btn('生成合并草稿').isEnabled(),false)
  await page.keyboard.press('1')
  assert.equal(await btn('选用A1').getAttribute('aria-pressed'),'true')
  await screenshot('parallel-block')
  await btn('生成合并草稿').click()
  assert.equal(await field.inputValue(),'TAX = 1\n')
  await field.fill('TAX = 3  # 合并\n')
  await screenshot('parallel-manual')
  await btn('采用手动结果').click()
  await page.locator('.merged-text').filter({hasText:'TAX = 3'}).waitFor()
  await btn('修改手动结果 · 查看完整版本').click()
  await field.fill('THIS MUST NOT BE SUBMITTED')
  await btn('取消编辑').click()
  assert.ok(!requests.includes('parallel/parallelnew/integrate'))
  await btn('创建整合运行').click()
  await btn('查看整合运行').click()
  await text('允许写入整合工作树？').waitFor()
  await page.locator('.review .diff .plus').filter({hasText:versions.A2}).waitFor()
  await page.locator('.review .diff .plus').filter({hasText:'TAX = 3'}).waitFor()
  await page.locator('.review').filter({hasText:'手动合并'}).waitFor()
  assert.ok(!requests.includes('runs/parallelnew/approvals/op?async=1'))
  await screenshot('parallel-approval')
  await btn('返回并行任务组').click()
  await page.locator('.merged-text').filter({hasText:'TAX = 3'}).waitFor()
  assert.equal(await editor.count(),0)
  await btn('取消任务组').click()
  await btn('确认取消任务组').click()
  await poll('已取消')
  await btn('清理任务组').click()
  await btn('确认清理任务组').click()
  await poll('已清理')
}
