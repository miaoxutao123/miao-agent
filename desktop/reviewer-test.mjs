// Read-only review assertions are shared by a temporary fixture and a local Qwen4 run.
import assert from 'node:assert/strict'

const path='quota.py'
const test='test_quota.py'
const evidence={tests:[{path:test,line:5,qualified:'QuotaTests.test_quota',snippet:'self.assertEqual(int(quota()), 40)'}],
  checked:[path,test],callers:[test],unverified:[]}

export function prepareReview(task,event,scenario){
  const issue={path,line:2,column:12,source:'Pyright',severity:'error',code:'reportReturnType',message:'函数应返回整数，当前返回字符串。'}
  const shared={model:'qwen4',checked:[path,test],unverified:[]}
  const reviews=[
    {...shared,round:1,summary:'虽然测试通过，返回值仍与标注类型不符。',verdict:'changes_requested',findings:[issue]},
    {...shared,round:2,summary:'已改为整数，完整回归通过，未发现新增诊断。',verdict:'pass',findings:[]}
  ]
  reviews[0].votes=[
    {model:'qwen4',verdict:'pass',summary:'测试已通过。',findings:[]},
    {model:'checker',verdict:'changes_requested',summary:'返回值与公开接口不符。',findings:[issue]}
  ]
  Object.assign(task,{state:'completed',review:reviews[1],reviews,published:true,max_reworks:1,
    answer:'已按复核意见修复返回类型，定向测试和完整回归均通过。',plan:[
      {id:'1',title:'修改配额函数',state:'completed'},
      {id:'repair-1',title:'复核返工 1。修复返回类型。',state:'completed'},
      {id:'review',title:'独立复核差异与检查结果',state:'completed'}
    ]})
  for(const review of reviews){
    for(const scope of ['targeted','full']){
      event(task,'test_result',{profile:'python_unittest',scope,targets:scope==='full'?[]:[test],
        state:'succeeded',exit_code:0,job_id:scope+review.round,
        stderr_tail:'Ran '+(scope==='full'?'2 tests':'1 test')+' in 0.01s\nOK'})
    }
    event(task,'review_context',evidence)
    event(task,'review',review)
  }
  scenario.set('lost',{session:'lost',id:'lost',text:'核对文件写入',mode:'code',state:'unknown',
    pending:{id:'write-op',state:'unknown',body:{name:'write_file',arguments:{path:'quota.txt',content:'40'}}},
    failure:{reason:'runner_receipt_lost'}})
}

export function recovery(){
  return {name:'write_file',operation_id:'write-op',change_id:'write-op',state:'after',applied:true,rolled_back:false,
    files:[{path:'quota.txt',state:'after',before_sha256:null,sha256:'abcd12',actual_sha256:'abcd12'}]}
}

export function languageData(params){
  assert.equal(params.get('run_id'),'branch')
  const file=params.get('path'),line=Number(params.get('line')),column=Number(params.get('column'))
  const point={path:file,line,column,end_line:line,end_column:column+5}
  const value={...point,server:'pyright',language:'Python',available:true,reason:null,
    hover:'(function) def quota() -> int',diagnostics_ready:true,truncated:false,
    definitions:[{...point,path,line:1,column:5,snippet:'def quota() -> int:'}],
    references:[{...point,path:test,line:6,column:26,snippet:'self.assertEqual(int(quota()), 40)'}],
    diagnostics:[{...point,line:3,column:1,severity:'warning',source:'Pyright',message:'未使用的导入。'}]}
  if(file==='演示/库.rs')return {...value,available:false,server:'rust-analyzer',reason:'未安装语言服务',
    definitions:[{...point,snippet:'fn verify() {}'}],references:[],diagnostics:[],hover:'',diagnostics_ready:false}
  assert.equal(file,path)
  return value
}

export async function checkReview({page,screenshot,id,fixture,requests,messages}){
  const btn=name=>page.getByRole('button',{name,exact:true})
  const text=value=>page.getByText(value,{exact:true}).first()
  await page.locator('.kicker').filter({hasText:id.slice(0,8)}).waitFor()
  await page.locator('aside .verdict.pass').waitFor()
  const checks=page.locator('.test-result')
  assert.equal(await checks.filter({hasText:'定向测试'}).count(),2)
  assert.equal(await checks.filter({hasText:'完整回归'}).count(),2)
  assert.equal(await checks.locator('.succeeded').count(),4)
  await checks.last().scrollIntoViewIfNeeded()
  await screenshot('reviewer-checks')
  await btn('查看 2 轮复核记录').click()
  const verdict=page.locator('.tree-review .verdict')
  await verdict.locator('.evidence summary').click()
  await verdict.locator('.evidence').filter({hasText:'完整回归'}).waitFor()
  await verdict.locator('.evidence').filter({hasText:test}).waitFor()
  await screenshot('reviewer-passed')
  await btn('第 1 轮 · 需修改').click()
  await verdict.locator('.finding').first().waitFor()
  if(fixture){
    assert.equal(await verdict.locator('.cross-vote').count(),2)
    await text('checker · 需修改').click()
    await text('返回值与公开接口不符。').waitFor()
  }
  await screenshot('reviewer-finding')
  await verdict.locator('.finding button').filter({hasText:path}).first().click()
  const modal=page.getByRole('dialog',{name:'语义定位'})
  await modal.locator('.provider .badge.ok').waitFor({timeout:30000})
  assert.equal(await modal.getByLabel('定位文件').inputValue(),path)
  await modal.getByLabel('行',{exact:true}).fill('1')
  await modal.getByLabel('列',{exact:true}).fill('5')
  await btn('定位符号').click()
  await modal.locator('.hover').filter({hasText:'quota'}).waitFor({timeout:30000})
  await modal.getByRole('button',{name:/^引用 [1-9]/}).click()
  await modal.locator('.location').filter({hasText:test}).first().waitFor()
  await screenshot('reviewer-lsp')
  if(fixture){
    await btn('诊断 1').click()
    await text('未使用的导入。').waitFor()
    await modal.getByLabel('定位文件').fill('演示/库.rs')
    await btn('定位符号').click()
    await text('静态索引').waitFor()
    await text('fn verify() {}').waitFor()
    await btn('上一处').click()
    await text('LSP').waitFor()
  }
  await btn('关闭定位').click()
  await btn('第 2 轮 · 通过').click()
  await verdict.locator('h3').filter({hasText:'审查通过'}).waitFor()
  if(!fixture)return
  await btn('基于此任务新建').click()
  await btn('取消关联').waitFor()
  await page.getByLabel('输入任务').fill('查看前序任务')
  await btn('发送').click()
  await text('接续摘要').click()
  await text('上一轮修复了配额类型。').waitFor()
  assert.equal(messages[0].depends_on,'branch')
  await screenshot('related')
  await page.getByRole('button',{name:/^前序任务/}).click()
  await btn('查看 2 轮复核记录').waitFor()
  await page.getByRole('button',{name:/核对文件写入/}).click()
  await btn('核对文件状态').click()
  await text('匹配修改后版本').waitFor()
  await page.locator('.compare summary').click()
  await page.locator('.compare pre').filter({hasText:'abcd12'}).waitFor()
  assert.ok(!requests.includes('runs/lost/resume?async=1'))
  await screenshot('recovery')
  await text('已人工核验并关闭此轮').click()
  assert.equal(await btn('记录并关闭').isDisabled(),true)
  await page.getByPlaceholder('记录核验依据').fill('已查看原始指纹并完成核对')
  await btn('记录并关闭').click()
  await page.locator('header .blocked').waitFor()
  await page.locator('.trace summary').filter({hasText:'人工核对记录'}).click()
  await text('已查看原始指纹并完成核对').waitFor()
}
