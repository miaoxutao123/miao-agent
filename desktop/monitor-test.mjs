import assert from 'node:assert/strict'

const start=1760100230
const cause={label:'断言失败',key:'synthetic',category:'assertion',evidence:'test_quota.Limits.test_south · 预期 15，得到 14'}
const history=['回执纠偏','追踪调用链','停止自动重试'].map((label,i)=>({
  run_id:'south'+i,state:'completed',verdict:'changes_requested',strategy:{mode:['correct','trace','stop'][i],
    label,cause,reason:['使用测试回执修正目标值。','核对 south 的调用方并重新回归。','同一根因连续 3 次，请先核实前置条件，再预览拆解。'][i],
    run_id:'south'+i,streak:i+1}}))
const sample={id:'monitor01',title:'更新区域配额与价格检查',state:'waiting',revision:2,concurrency:2,retries_left:2,
  test_profile:'python_unittest',watch:{state:'off'},auto_retry:true,tasks:[
    {id:'north',text:'调整北区配额，检查上限。',run_id:'north',state:'waiting',pending:'edit_files',files:[],depends_on:[]},
    {id:'south',text:'核对南区计算结果，补充边界测试。',...history[2],files:['south.py'],history:history.slice(0,2),
      depends_on:[],attempt:3,can_decompose:true,can_retry:true,analysis:{kind:'test',cause,summary:'回归未通过'}}]}
export function monitorAPI(path,data){
  // Same-title groups can finish in any order after a daemon restart.
  const peers=['monitor02','monitor03'].map(id=>({...sample,id}))
  if(path==='parallel')return [...peers,sample]
  if(path==='parallel/monitor01')return sample
  if(peers.some(g=>path==='parallel/'+g.id))return peers.find(g=>path==='parallel/'+g.id)
  if(path==='parallel/monitor01/watch'){
    if(data?.action==='start'){
      assert.deepEqual(data,{action:'start',revision:2,paths:['north.py','south.py'],minutes:45,max_approvals:6,test_profile:'python_unittest'})
      sample.watch={id:'watchone',state:'active',...data,started_at:start,expires_at:start+2700,used:1,
        history:[{task:'north',run_id:'north',operation_id:'testreceipt1',name:'edit_files',paths:['north.py'],at:start+1}]}
    }else if(data){
      assert.deepEqual(data,{action:'stop',id:'watchone'})
      sample.watch.state='stopped'
      sample.watch.reason='已停止代批，已派发的操作继续执行'
    }
    return sample.watch
  }
  if(/^runs\/(north|south[0-2])\/events/.test(path)){
    if(!path.endsWith('after=0'))return []
    return path.includes('north')?[{seq:77,at:start+20,kind:'approval',body:{allowed:true,actor:'watch'}}]:
      [{seq:1,at:start+2,kind:'test_result',body:{state:'failed',scope:'full'}}]
  }
  if(path.startsWith('project/tree'))return {files:[{path:'ledger.py',lines:5000,language:'python'}],truncated:false}
  if(path.startsWith('project/file')){
    const line=Number(new URLSearchParams(path.split('?')[1]).get('line'))
    const start=Math.max(1,line-20)
    return {start_line:start,total_lines:5000,path:'ledger.py',language:'python',
      lines:Array.from({length:Math.min(5001,line+100)-start},(_,i)=>'balance += '+(start+i))}
  }
}

export async function checkMonitor({page,screenshot,id,fixture,adaptive,watch,requests}){
  const btn=name=>page.getByRole('button',{name,exact:true})
  await btn('并行编码').click()
  // The full group ID is the option value. Titles and visible ID prefixes can be identical.
  const picker=page.locator('select[aria-label="切换任务组"]')
  await picker.locator('option[value="'+id+'"]').waitFor({state:'attached'})
  if(await picker.isVisible())await picker.selectOption(id)
  else{
    const index=(await picker.locator('option').evaluateAll(options=>options.map(o=>o.value))).indexOf(id)
    assert.ok(index>0)
    await page.locator('.group-list button[aria-pressed]').nth(index-1).click()
  }
  await page.locator('.parallel-panel .spec code[title="'+id+'"]').waitFor()
  if(adaptive||fixture){
    const card=page.locator('.strategy-card').filter({hasText:'south · 断言失败'})
    await card.locator('summary').click()
    await card.filter({hasText:'同类连续 3 次'}).waitFor()
    assert.deepEqual(await card.locator('button b').allTextContents(),['回执纠偏','追踪调用链','停止自动重试'])
    await card.scrollIntoViewIfNeeded()
    await screenshot('adaptive-retry')
    if(adaptive)return
  }
  await btn('自动值守').click()
  const dialog=page.getByRole('dialog',{name:'自动值守'})
  if(watch){
    await dialog.filter({hasText:'值守结束'}).waitFor()
    await dialog.filter({hasText:'自动批准 6 / 6 次'}).waitFor()
    assert.equal(await dialog.locator('.watch-history button').count(),6)
    assert.equal(await dialog.locator('.watch-history button').filter({hasText:'bg_start'}).count(),3)
    assert.equal(await dialog.locator('.watch-history button').filter({hasText:'edit_files'}).count(),3)
    await screenshot('watch-finished')
    return
  }
  assert.ok(fixture)
  const submit=btn('确认开启值守')
  await page.getByLabel('值守文件').fill('*.py')
  await dialog.getByRole('checkbox').check()
  assert.ok(await submit.isDisabled())
  await page.getByLabel('值守文件').fill('north.py\nsouth.py')
  await page.getByLabel('值守时长').fill('45')
  await page.getByLabel('值守额度').fill('6')
  assert.ok(await submit.isDisabled())
  assert.ok(!requests.some(p=>p.endsWith('/watch')))
  await dialog.getByRole('checkbox').check()
  await screenshot('watch-setup')
  await submit.click()
  await dialog.filter({hasText:'自动批准 1 / 6 次'}).waitFor()
  await dialog.locator('.watch-history button').filter({hasText:'north.py'}).waitFor()
  await screenshot('watch-active')
  await btn('停止值守').click()
  await btn('确认停止值守').click()
  await dialog.filter({hasText:'已停止代批'}).waitFor()
  await btn('关闭值守').click()
  await btn('任务时间线').click()
  await page.locator('.activity-log button').filter({hasText:'值守自动批准'}).waitFor()
  await page.getByLabel('时间线类型').selectOption('test_result')
  assert.equal(await page.locator('.activity-log button').count(),3)
  await btn('代码工作台').click()
  await btn('项目文件').click()
  await btn('ledger.py').click()
  const reader=page.locator('.source-lines')
  await reader.filter({hasText:'balance += 10'}).waitFor()
  await page.getByLabel('跳至行列').fill('1700:4')
  await btn('跳转').click()
  await reader.locator('button[aria-pressed=true]').filter({hasText:'balance += 1700'}).waitFor()
  await reader.focus()
  await page.keyboard.press('End')
  await reader.filter({hasText:'balance += 5000'}).waitFor()
  assert.ok(await reader.locator('button').count()<=120)
  await screenshot('reader-segments')
  await page.keyboard.press('Home')
  await reader.filter({hasText:'balance += 10'}).waitFor()
}
