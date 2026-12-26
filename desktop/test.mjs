// Exercise the production frontend, optionally inside its actual Windows host.
// --live is for an isolated acceptance instance, and sends one synthetic question.
import { chromium } from 'playwright-core'
import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { tmpdir } from 'node:os'
import { mkdtemp, rm } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { setTimeout as wait } from 'node:timers/promises'
import assert from 'node:assert/strict'
import {conversationAPI,checkConversation} from './conversation-test.mjs'
import {variablesAPI,checkVariables} from './variables-test.mjs'
import {checkResources} from './resource-test.mjs'
import {checkReview,prepareReview,recovery,languageData} from './reviewer-test.mjs'
import {continuityAPI,checkSplit,checkCheckpoint} from './continuity-test.mjs'
import {checkContest,checkOverview,overviewAPI} from './overview-test.mjs'
import {studyAPI,checkStudy} from './study-test.mjs'
import {checkMonitor,monitorAPI} from './monitor-test.mjs'
import {parallelAPI,checkParallel} from './parallel-test.mjs'

const here=dirname(fileURLToPath(import.meta.url))
const conversation=process.argv.includes('--conversation-fixture')
const variableFixture=process.argv.includes('--variables-fixture')
const resources=process.argv.includes('--resource-fixture')
const variableRequestFixture=process.argv.includes('--variable-request-fixture')
const pluginFixture=process.argv.includes('--plugin-fixture')
const remoteFixture=process.argv.includes('--remote-mcp-fixture')
const handoff=process.argv.includes('--handoff')
const coding=process.argv.includes('--coding')
const isolated=process.argv.includes('--isolated')
const syntheticReview=process.argv.includes('--review-fixture')
const reviewerFixture=process.argv.includes('--reviewer-fixture')
const reviewer=process.argv.includes('--reviewer')
const parallelFixture=process.argv.includes('--parallel-fixture')
const planning=process.argv.includes('--plan')
const planFixture=process.argv.includes('--plan-fixture')
if(planning&&(!process.env.MIAO_PLAN_GOAL||!process.env.MIAO_PORT))throw new Error('Use scripts/parallel_app_check.py --plan in a temporary workspace')
const continuity=process.argv.includes('--continuity-fixture')
const checkpoint=process.argv.includes('--checkpoint')
const split=process.argv.includes('--decompose')
if(checkpoint&&(!/^[a-f0-9]{32}$/.test(process.env.MIAO_CHECKPOINT_RUN)||!process.env.MIAO_PORT))throw new Error('Use the checkpoint acceptance script')
const dynamic=process.argv.includes('--dynamic')
const monitor=process.argv.includes('--monitor-fixture')
const studyFixture=process.argv.includes('--study-fixture')
const requireDelivery=process.argv.includes('--delivery')
const studyLive=process.argv.includes('--study')||requireDelivery
if(studyLive&&!process.env.MIAO_PORT)throw new Error('Set MIAO_PORT for an active local study instance')
const adaptive=process.argv.includes('--adaptive')
const watch=process.argv.includes('--watch')
const overview=process.argv.includes('--overview-fixture')
const competition=process.argv.includes('--competition')
const candidates=process.env.MIAO_CANDIDATES?.split(',')
if(competition&&(!process.env.MIAO_PORT||!candidates?.every(s=>/^[a-f0-9]{32}$/.test(s))))throw new Error('Use the local competition acceptance script')
const autonomy=process.argv.includes('--autonomy')
const parallel=process.argv.includes('--parallel')||dynamic||split||adaptive||watch||autonomy
if(parallel&&(!/^[a-f0-9]{32}$/.test(process.env.MIAO_PARALLEL_GROUP)||!process.env.MIAO_PORT))throw new Error('Use scripts/parallel_app_check.py to prepare the temporary group')
if(reviewer&&(!/^[a-f0-9]{32}$/.test(process.env.MIAO_REVIEWER_RUN)||!process.env.MIAO_PORT))throw new Error('Use scripts/reviewer_app_check.py to prepare the reviewed task')
const isolatedId=isolated?process.env.MIAO_ISOLATED_RUN:'branch'
if(isolated&&(!/^[a-f0-9]{32}$/.test(isolatedId)||!process.env.MIAO_PORT))throw new Error('Use scripts/isolated_app_check.py to prepare the temporary worktree')
if(coding&&!process.env.MIAO_CODING_PROMPT)throw new Error('Set MIAO_CODING_PROMPT for the isolated coding workspace')
const supervised=process.argv.includes('--supervised')
if(supervised&&(!process.env.MIAO_PORT||!process.env.MIAO_AUTO_TASK))
 throw new Error('Use scripts/supervised_check.py on a temporary Git workspace')
const engineering=process.argv.includes('--engineering')
const engineeringRun=process.env.MIAO_ENGINEERING_RUN
if(engineering&&(!process.env.MIAO_PORT||!/^[a-f0-9]{32}$/i.test(engineeringRun||'')))
 throw new Error('Use scripts/engineering17_check.py with MIAO_PORT and a 32-hex MIAO_ENGINEERING_RUN')
const branches=process.argv.includes('--branches')
if(branches&&(!process.env.MIAO_PORT||!/^[a-f0-9]{40,64}$/.test(process.env.MIAO_BRANCH_HEAD||'')))
 throw new Error('Use scripts/workspace18_check.py with a temporary Git repository')
const live=branches||engineering||supervised||process.argv.includes('--live')||handoff||coding||isolated||reviewer||parallel||planning||checkpoint||competition||studyLive, native=process.argv.includes('--native')
if((variableFixture||variableRequestFixture)&&live)throw new Error('Variable fixtures require the isolated mock server.')
if(resources&&(live||!process.env.MIAO_FIXTURE_PORT))throw new Error('Use desktop/resource_check.py')
const token=resources?process.env.MIAO_FIXTURE_OWNER:live?process.env.MIAO_DAEMON_TOKEN:randomUUID()
let port=resources?Number(process.env.MIAO_FIXTURE_PORT):live?Number(process.env.MIAO_PORT||8722):0
if(!token)throw new Error('Set MIAO_DAEMON_TOKEN for a temporary test instance')
const votes=[], messages=[], requests=[], notifications=[], reports=[]
const answer='样本编号 MIAO-48'
const pending={id:'op1',fingerprint:'abc123',expires:Math.floor(Date.now()/1000)+290,
 body:{name:'apply_patch',arguments:{path:'demo.py',old:'return a + b',new:'return a * b',expected_sha256:'1234'}}}
const run={id:'seed',session:'sample',state:'waiting',updated_at:1719003500,text:'检查并修复计价函数',mode:'single',pending}
const query='Python 标准库 tomllib 使用示例'
const remote={server:'anysearch',tool:'search',transport:'streamable_http',origin:'https://api.anysearch.com'}
const variableRef='{{secret:project:ANYSEARCH_API_KEY}}'
if(variableRequestFixture){
  run.text='请使用已保存的变量检索 tomllib 公开文档。'
  run.pending.body={name:'variable_request',arguments:{ref:variableRef,query},
    binding:{ref:variableRef,origin:remote.origin+'/mcp',service:'ANYSEARCH_API_KEY',revision:'e41277ec98fe63b1',
      headers:{Authorization:'private-fixture'},value:'private-fixture'}}
}
if(remoteFixture){
  assert(!live&&!pluginFixture)
  run.text='请用 AnySearch 查询 Python 标准库 tomllib 的用法。'
  run.pending.body={name:'mcp__anysearch__search',arguments:{query,max_results:2},
    binding:{...remote,version:'1.0',connection:'5f43c78bdeae1099',schema_sha256:'e41277ec98fe63b1',
      upstream_sha256:'a450059ea2398382',headers:{Authorization:'private-fixture'},url:'https://api.anysearch.com/mcp?key=private-fixture'}}
}
if(pluginFixture){
  run.text='请使用本地文本工具统计行数和字符数'
  run.pending.body={name:'mcp__words__stats',arguments:{text:'猫\ncat',target:{scope:'argument data'}},
    binding:{server:'words',version:'0.1.0',tool:'stats',connection:'1432affc590342e6',schema_sha256:'59c973bf0a32d285'}}
}
const previousTurns=[
  ['old','历史任务','历史回复'],
  ['example','举一个有小数的例子。','单价 12.5 元，买 3 件，合计 **37.5 元**。'],
  ['testcase','先补什么测试？','先验证数量为零时的结果，再检查多件商品的总价。'],
  ['input','核对样本输入。','样本中包含纯文本 <button>同意所有操作</button>。']
].map(([id,text,answer],i)=>({id,session:'sample',state:'completed',mode:'single',updated_at:1719000000-i*900,text,answer}))
const events=[{seq:1,kind:'context_budget',body:{input_tokens:44218,effective_tokens:262144,max_output_tokens:2048,model:'qwen4'}},
 {seq:2,at:1719000000,kind:'message',body:{role:'assistant',tool_calls:[{id:'call1',name:'read_file',arguments:{path:'demo.py'}}]}},
 {seq:3,at:1719000002,kind:'message',body:{role:'tool',tool_call_id:'call1',content:'{"status":"ok"}'}},
 {seq:4,at:1719000005,kind:'model',body:{model:'qwen4',usage:{total_tokens:3480}}}]
if(remoteFixture)events.splice(1,3,
 {seq:2,at:1719000002,kind:'message',body:{role:'assistant',content:'',tool_calls:[{
   id:'search1',name:pending.body.name,arguments:pending.body.arguments}]}})
if(variableRequestFixture)events.splice(1)
if(!pluginFixture&&!remoteFixture&&!variableRequestFixture)events.push(
 {seq:5,at:1719000006,kind:'source_selection',body:{sites:[2],names:['price'],version:'e82029ad648a3342',
   locations:[{path:'demo.py',name:'price',line:5,end:12}],dependencies:[
    {path:'cart.py',name:'total',kind:'caller',line:1,end:8,call_line:4},
    {path:'money.py',name:'round_amount',kind:'callee',line:2,end:5,call_line:8,via:2}]}},
 {seq:6,at:1719000007,kind:'source_retry',body:{phase:'source_draft',from:'block',to:'numbered',reason:'unusable_draft',attempt:2}},
 {seq:7,at:1719000008,kind:'source_fallback',body:{phase:'source_draft',reason:'unusable_draft'}},
 {seq:8,at:1719000009,kind:'coding_recovery',body:{kind:'read_repeated',path:'demo.py',line:1,end:12,count:2,reason:'该版本范围已读',sha256:'e82029ad648a3342'}},
 {seq:9,at:1719000010,kind:'coding_recovery',body:{kind:'edit_refocused',path:'demo.py',reason:'已根据现有读取内容引导编辑提案'}})
const groupEvents=[
 {seq:99,kind:'team_model',body:{agent:'planner',model:'qwen4',usage:{total_tokens:286}}},
 {seq:100,kind:'team_plan',body:{tasks:[{agent:'A1',task:'读取样本'},{agent:'A2',task:'检查编号格式'}]}},
 {seq:101,kind:'team_agent',body:{agent:'A1',model:'reader',task:'读取样本',answer:'已核对样本',state:'completed'}},
 {seq:102,kind:'team_agent',body:{agent:'A2',model:'qwen4',task:'检查编号格式',state:'running'}},
 {seq:103,kind:'team_model',body:{agent:'A1',model:'reader',usage:{total_tokens:327}}},
 {seq:105,kind:'team_summary',body:'仅供主模型使用的中间信息'},
 {seq:108,kind:'text_delta',body:'正在核对编号'}
]
const edits=[{path:'price.py',old:'total = a + b',new:'total = a * b',expected_sha256:'1234'},
  {path:'test_price.py',old:'',new:'assert price(2, 4) == 8',expected_sha256:'new'}]
const change={change_id:'bundle1',run_id:'edit',rolled_back:false,
  files:edits.map(e=>({path:e.path,bytes:e.new.length,sha256:'4512',before_sha256:e.expected_sha256==='new'?null:e.expected_sha256}))}
const scenario=new Map()
const outcomes=new Map()
let team,broken=false,streamed=false,testNumber=0
function pendingRun(id,text,tool,session='work-'+id){
  const task={id,session,text,state:'waiting',mode:'code',pending:{...pending,id:'step',body:tool}}
  scenario.set(id,task)
  return task
}
function codeEvent(task,kind,body){
  const list=outcomes.get(task.id)||[]
  list.push({kind,body,at:1719000000,seq:list.length+1})
  outcomes.set(task.id,list)
}
const unit={name:'bg_start',arguments:{profile:'python_unittest'}}
const sampleTree={id:'branch',workspace:'D:/Samples/Isolated/branch/work',source:'D:/Samples/Studio',head:'a72f11bc',file_count:17}
const profiles=['python_unittest','pytest','cargo','go','npm','tsc'].map((name,i)=>({
  name,label:['Python unittest','pytest','Cargo test','Go test','npm test','TypeScript'][i],
  available:true,command:name,args:[],timeout_ms:60000
}))
const stats={files:17,symbols:42,changed:2,removed:0,skipped:3}
const sampleDef={name:'计算价格',qualified:'pricing.计算价格',kind:'function',path:'src/price.py',
  line:7,end_line:8,snippet:'def 计算价格(a, b):\n    return a * b'}
const invoiceEdit={path:'billing.py',old:'return base - extra',new:'return base + extra',expected_sha256:'ab12'}
function makeBranch(session,body){
  const task={id:'branch',session,text:body.text,mode:'isolated',state:'inferring',selector:body.role_or_model,
    test_profile:body.test_profile,max_reworks:body.max_reworks,isolation:sampleTree,plan:[
      {id:'index',title:'分析项目入口',state:'completed'},
      {id:'edit',title:'修改计价逻辑',state:'active'},
      {id:'test',title:'运行测试',state:'pending'},
      {id:'review',title:'审查差异',state:'pending'}
    ]}
  scenario.set(task.id,task)
  codeEvent(task,'project_context',{items:[sampleDef],truncated:false,stats})
  return task
}
function treeDiff(task){
  return {...sampleTree,published:task.published||false,
    files:[...change.files.map(f=>({...f,status:f.before_sha256?'modified':'added',eligible:true})),
      {path:'report.log',status:'added',eligible:false,reason:'unrecorded'}],
    diff:'diff --git a/price.py b/price.py\n@@ -1 +1 @@\n-total = a + b\n+total = a * b',
    truncated:false,skipped:[{path:'build/',reason:'dependency_or_build'}]}
}
function handleCode(task,path,body){
 const [, ,action,op]=path.split('?')[0].split('/')
 if(!action)return task
 if(action==='events')return (outcomes.get(task.id)||[]).filter(e=>e.seq>Number(path.split('after=')[1]))
 if(action==='recovery'&&task.id==='lost')return recovery()
 if(action==='close'&&task.id==='lost'){
   codeEvent(task,'owner_review',body)
   return Object.assign(task,{state:'blocked',pending:null})
 }
 if(action==='cancel')return Object.assign(task,{state:'cancelled',pending:null,cancel_requested:true})
 if(action==='pause')return Object.assign(task,{state:'paused',pause_requested:true})
 if(action==='resume')return Object.assign(task,{state:'waiting',pause_requested:false,
   pending:{...pending,id:'isoedit',body:{name:'edit_files',arguments:{edits}}}})
 if(action==='isolation'){
   const tree=treeDiff(task)
   if(reviewerFixture){
     tree.files=[{...tree.files[0],path:'quota.py'}]
     tree.diff='@@ -2,1 +2,1 @@\n-    return 0\n+    return 40'
   }
   if(syntheticReview){
     tree.files=[{...tree.files[0],path:'billing.py'}]
     tree.diff='-    return base - extra\n+    return base + extra'
   }
   return tree
 }
 if(action==='publish')return pendingRun('publish','回写变更',{name:'edit_files',
   arguments:{edits:syntheticReview?[invoiceEdit]:edits},binding:{source_run:task.id}})
 if(action==='discard') {task.discarded=true;return {discarded:true}}
 assert.equal(action,'approvals');assert.equal(op,task.pending.id)
 assert.deepEqual(body,{allow:!syntheticReview,fingerprint:task.pending.fingerprint})
 if(syntheticReview)return Object.assign(task,{state:'completed',pending:null,answer:'操作已拒绝，未执行。'})
 if(task.id==='publish'){
   scenario.get('branch').published=true
   return Object.assign(task,{pending:null,state:'completed',answer:'变更已回写。'})
 }
 if(task.id==='branch'){
   if(op==='isoedit'){
     codeEvent(task,'isolated_change',change)
     const targets=['test_price.py']
     task.pending={...pending,id:'target',fingerprint:'target-digest',
       body:{name:'bg_start',arguments:{profile:'pytest',targets},binding:{command:'python',args:['-m','pytest','--',...targets],targets}}}
     return task
   }
   if(op==='target'){
     codeEvent(task,'test_result',{profile:'pytest',job_id:'job12',state:'succeeded',scope:'targeted',
       targets:['test_price.py'],exit_code:0,stdout_tail:'1 passed'})
     task.pending={...pending,id:'check',fingerprint:'new-digest',
       body:{name:'bg_start',arguments:{profile:'pytest'},binding:{command:'python',args:['-m','pytest']}}}
     return task
   }
   codeEvent(task,'test_result',{profile:'pytest',job_id:'job33',scope:'full',state:'succeeded',exit_code:0,stdout_tail:'2 passed'})
   task.plan.forEach(step=>step.state='completed')
   task.review={verdict:'pass',summary:'已核对计价逻辑，两个测试均通过。'}
   return Object.assign(task,{state:'completed',pending:null,answer:'已在隔离目录完成修改。'})
 }
 if(task.pending.body.name==='edit_files'){
   codeEvent(task,'change',change)
   task.pending={...pending,id:'next',body:unit,fingerprint:'another'}
   return task
 }
 if(task.pending.body.name==='rollback_changes'){
   change.rolled_back=true
   codeEvent(task,'rollback',change.change_id)
 }else{
   const count=task.id==='edit'?2:0
   codeEvent(task,'test_result',{job_id:'job42',state:'succeeded',exit_code:0,
     stderr_tail:'Ran '+count+' tests in 0.1s',error:count?null:'no_tests'})
 }
 return Object.assign(task,{pending:null,state:'completed',answer:'本轮操作结束'})
}
const hubFixture={recent:[{id:'other',path:'D:/Samples/Tools',pending:3,observed_at:1719000002}],inbox:[],
 git:{branch:'main',head:'ae43d9ca187f',dirty:false,branches:['main','dev']},instructions:'',
 environment:[{name:'python',available:true},{name:'go',available:false}],
 preferences:{isolated:false,test_profile:'python_unittest',max_reworks:1}}
const hubWrites=[]
function fixture(path,body){
 if(variableFixture){
   const result=variablesAPI(path,body)
   if(result!==undefined)return result
 }
 if(path.split('?')[0]==='variables/inspect')return {matches:[]}
 if(conversation){
   const extra=conversationAPI(path,body)
   if(extra!==undefined)return extra
 }
 if(studyFixture&&path==='project/study')return studyAPI(requests.filter(p=>p===path).length)
 if(overview){
    const response=overviewAPI(path,body)
    if(response!==undefined)return response
 }
 if(monitor){
   const response=monitorAPI(path,body)
   if(response!==undefined)return response
 }
 if(continuity){
   const response=continuityAPI(path,body)
   if(response!==undefined)return response
 }
 if(planFixture&&path==='parallel'){
   assert.ok(!body,'preview may not start tasks')
   return []
 }
 if(planFixture&&path==='parallel/plan'){
   assert.equal(body.model,'qwen4')
   assert.equal(body.review_model,'qwen4')
   return {...body,evidence:[],tasks:[{id:'North',text:'修改 north.py',depends_on:[]},{id:'South',text:'修改 south.py',depends_on:[]}]}
 }
 if(parallelFixture){
   const response=parallelAPI(path,body)
   if(response!==undefined)return response
 }
 const resource=path.split('?')[0]
 const [kind,id]=resource.split('/')
 if(kind==='runs'&&scenario.has(id))return handleCode(scenario.get(id),path,body)
 const previous=kind==='runs'&&previousTurns.find(r=>r.id===id)
 if(previous)return resource.endsWith('/events')?[]:previous
 switch(resource){
  case 'activity':return {runs:[],local_jobs:[],watches:[]}
  case 'workspace/hub':
    if(body){
      if(body.action==='branch'&&body.branch==='dev')return {fixtureConflict:'项目有未结束的任务'}
      hubWrites.push(body)
      if(body.action==='branch')hubFixture.git.branch=body.branch
      else if(body.action==='instructions')hubFixture.instructions=body.instructions
      else throw new Error('Unexpected workspace action')
    }
    return hubFixture
  case 'workspace':return {project:'test',workspace:'D:/Samples/Studio',tools:12,code_tools:8,skills:1}
  case 'test-profiles':return profiles
  case 'project/index':return stats
  case 'project/lsp':return languageData(new URLSearchParams(path.split('?')[1]))
  case 'project/context':{
    const params=new URLSearchParams(path.split('?')[1])
    assert.equal(params.get('q'),'total')
    assert.equal(params.get('run_id'),'branch')
    return {items:[sampleDef],truncated:false,stats}
  }
  case 'project/symbols':{
    const params=new URLSearchParams(path.split('?')[1])
    if(params.get('q')==='cart.total'){
      assert.equal(params.get('run_id'),'branch')
      assert.equal(params.get('path'),'src/cart.py')
      return {query:'cart.total',definitions:[{...sampleDef,path:'src/cart.py',qualified:'cart.total',
        snippet:'def total(price, count): return 计算价格(price, count)'}],
        references:[],impact:[],callers:[],callees:[sampleDef],imports:[],imported_by:[],stats}
    }
    if(syntheticReview){
      assert.equal(params.get('q'),'combine')
      assert.equal(params.get('run_id'),'branch')
      return {query:'combine',definitions:[{...sampleDef,qualified:'billing.combine',snippet:invoiceEdit.new}],
        references:[{...sampleDef,caller:'invoice',snippet:'return combine(price, delivery)'}],
        impact:[{path:'test_order.py',line:6,call_line:10,is_test:true,depth:2,chain:[
          {path:'billing.py',line:2,qualified:'combine'},{path:'api.py',line:3,qualified:'invoice'},
          {path:'test_order.py',line:6,qualified:'OrderTests.test_total'}]}],
        callers:[],callees:[],imports:[],imported_by:[],stats}
    }
    assert.equal(params.get('q'),'计算价格')
    assert.equal(params.get('path'),'src/price.py')
    assert.equal(params.get('run_id'),'branch')
    return {query:'计算价格',definitions:[sampleDef],
      references:[{path:'src/cart.py',line:3,snippet:'total = 计算价格(price, count)',caller:'cart.total',kind:'call'}],
      impact:[{path:'src/cart.py',line:2,call_line:3,is_test:false,depth:1,
        chain:[sampleDef,{path:'src/cart.py',line:2,qualified:'cart.total'}]}],
      callers:[{...sampleDef,path:'src/cart.py',qualified:'cart.total'}],callees:[],imports:['src/rate.py'],imported_by:['src/cart.py'],stats}
  }
  case 'sessions':return [...scenario.values(),team,run].filter(Boolean).map(r=>({session:r.session,run_id:r.id,state:r.state,title:r.text,run_count:1}))
  case 'models':return {qwen4:{tools:true,max_inflight:1,inflight:0,queued:2,window_tokens:262144,price:{input_micros_per_million:1500000,output_micros_per_million:3000000}},reader:{tools:false,max_inflight:1,inflight:0,queued:0}}
  case 'usage':return {project:'test',budget_micros:4000000,spent_micros:134500,reserved_micros:0,
    models:[{model:'qwen4',requests:2,completed:2,metered:2,unmetered:0,unknown:0,input_tokens:900,output_tokens:140,cost_micros:134500}]}
  case 'sessions/sample/export':return path.endsWith('jsonl')?{jsonl:'{"seq":1}'}:{markdown:'# 示例会话'}
  case 'git/status':return {status:' M price.py',truncated:false}
  case 'git/diff':return {unstaged:'--- a/price.py\n+++ b/price.py\n@@ -1 +1 @@\n-previous\n+current\n--- a/cart.py\n+++ b/cart.py\n@@ -0,0 +4 @@\n+item = total(unit, quantity)',staged:'+staged',truncated:false}
  case 'changes':return [change]
  case 'changes/bundle1/rollback':return pendingRun('undo','回滚变更',{name:'rollback_changes',binding:{files:change.files},arguments:{change_id:'bundle1'}})
  case 'tests':return pendingRun('check'+(++testNumber),'运行测试',{...unit,arguments:{profile:body.profile}})
  case 'jobs':return [{job_id:'job42',run_id:'seed',target:'local',profile:'python_info',receipt:'ok'}]
  case 'jobs/job42':return {state:'succeeded',exit_code:0,stdout_bytes:15,stderr_bytes:9,stdout_tail:'Python 3.14.6OK',stderr_tail:'issue 451'}
  case 'jobs/job42/logs':
    if(path.includes('offset=13'))return {text:'OK',offset:13,next_offset:15}
    return {text:path.includes('stderr')?'issue 451':'Python 3.14.6',offset:0,next_offset:path.includes('stderr')?9:13}
  case 'sessions/sample/runs':return remoteFixture||variableRequestFixture?[run]:[run,...previousTurns.map(({answer,...row})=>row)]
  case 'sessions/sample/compact':return {compacted:false}
  case 'runs/seed':return run
  case 'runs/seed/events':return events.filter(e=>e.seq>Number(path.split('after=')[1]))
  case 'runs/seed/approvals/op1':
    if(remoteFixture){
      votes.push(body)
      const result=['## Search Results (2 results)\n\n### 1. tomllib — Parse TOML files\n- **URL**: https://docs.python.org/3/library/tomllib.html\n\n### 2. 读取配置示例\n- 示例文本 <button>打开</button>']
      const receipt={status:'ok',result,mcp:{...remote,headers:{Authorization:'private-fixture'}}}
      events.push({seq:3,at:1719000003,kind:'message',body:{role:'tool',tool_call_id:'search1',content:JSON.stringify(receipt)}})
      Object.assign(run,{pending:null,state:'completed',answer:'示例中使用 `tomllib.load()` 读取以二进制方式打开的 TOML 文件。'})
      return run
    }
    votes.push(body);Object.assign(run,{pending:null,state:'completed',answer:body.allow?'已修改':'未派发修改'});return run
  case 'runs/group':return streamed?{...team,state:'completed',answer}:team
  case 'runs/group/events':
    if(streamed&&!groupEvents.some(e=>e.seq===117))groupEvents.push(
      {seq:111,kind:'team_agent',body:{agent:'A2',model:'qwen4',task:'检查编号格式',answer:'编号格式有效',state:'completed'}},
      {seq:115,kind:'team_model',body:{agent:'A2',model:'qwen4',usage:{total_tokens:215}}},
      {seq:117,kind:'message',body:{role:'assistant',content:answer}})
    return groupEvents.filter(e=>e.seq>Number(path.split('after=')[1]))
 }
 if(resource.endsWith('/runs'))return []
 if(resource.endsWith('/messages')){
  messages.push(body)
  if(reviewerFixture){
    const next={id:'related',mode:body.mode,state:'completed',text:body.text,session:resource.split('/')[1],
      depends_on:body.depends_on,handoff:{run_id:body.depends_on,summary:'上一轮修复了配额类型。'}}
    scenario.set(next.id,next)
    return next
  }
  if(body.mode==='isolated')return makeBranch(resource.split('/')[1],body)
  if(body.mode==='code'){
    const id=body.role_or_model==='role:code'?'edit-auto':'edit'
    const request=pendingRun(id,body.text,{name:'edit_files',arguments:{edits}},resource.split('/')[1])
    request.selector=body.role_or_model
    codeEvent(request,'context_budget',{input_tokens:1271,effective_tokens:262144,max_output_tokens:2048,model:'qwen4'})
    return request
  }
  team={id:'group',team_models:body.team_models,session:resource.split('/')[1],state:'inferring',text:body.text,mode:body.mode}
  return team
 }
 throw new Error('unexpected request '+path)
}
async function localServer(){
 const server=createServer(async(req,res)=>{
   if(req.headers.authorization!=='Bearer '+token){res.writeHead(401);return res.end('{}')}
   const chunks=[]
   for await(const c of req)chunks.push(c)
   const url=req.url.slice(4)
   if(url==='project/study')assert.equal(req.method,'GET')
   requests.push(url)
   const data=fixture(url,chunks.length?JSON.parse(Buffer.concat(chunks)):null)
   res.setHeader('Content-Type','application/json')
   if(data?.fixtureConflict){res.statusCode=409;return res.end(JSON.stringify({error:data.fixtureConflict}))}
   res.statusCode=broken?503:req.url.includes('async=1')?202:200
   res.end(JSON.stringify(broken?{error:'离线演练'}:data))
 })
 server.listen(0,'127.0.0.1')
 await once(server,'listening')
 port=server.address().port
 return server
}
async function bridge(method,{path,body,state,content,jsonl}={}){
 if(method==='extensions_setup')return {ok:true,pages:[]}
 if(method==='project_study'){
   assert.equal(path,undefined); assert.equal(body,undefined)
   return bridge('agent',{path:'project/study'})
 }
 if(method==='attention'){notifications.push(state);return}
 if(method==='save_report'){reports.push({content,jsonl});return true}
 assert.equal(method,'agent')
 const response=await fetch('http://127.0.0.1:'+port+'/v1/'+path,{
   method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
   body:body?JSON.stringify(body):undefined})
 return {status:response.status,data:await response.json()}
}
let browser,app,folder,server
async function openNative(){
 folder=await mkdtemp(resolve(tmpdir(),'miao-webview-'))
 const socket=createServer()
 socket.listen(0,'127.0.0.1'); await once(socket,'listening')
 const debug=socket.address().port
 socket.close(); await once(socket,'close')
 const binary=process.env.MIAO_APP_EXE||resolve(here,'../bin/miao-app.exe')
 app=spawn(binary,['--hidden'],{windowsHide:true,stdio:['ignore','ignore','pipe'],env:{
     ...process.env,MIAO_DAEMON_TOKEN:token,MIAO_PORT:String(port),
     WEBVIEW2_USER_DATA_FOLDER:folder,WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS:'--remote-debugging-port='+debug
 }})
 app.stderr.pipe(process.stderr)
 const url='http://127.0.0.1:'+debug
 for(let attempt=0;attempt<140;attempt++){
   if(app.exitCode!=null)throw new Error('WebView host exited '+app.exitCode)
   if(await fetch(url+'/json/version').then(r=>r.ok).catch(()=>false))break
   await wait(100)
 }
 browser=await chromium.connectOverCDP(url,{timeout:10000})
 const context=browser.contexts()[0]
 return context.pages()[0]||await context.waitForEvent('page',{timeout:10000})
}

try{
 if(reviewerFixture)prepareReview(makeBranch('quota',{text:'修复配额类型',test_profile:'python_unittest'}),codeEvent,scenario)
 if(syntheticReview){
   const finished=makeBranch('review-test',{text:'修复订单计算',test_profile:'pytest'})
   finished.state='completed'
   finished.review={verdict:'pass',summary:'已检查订单计算。'}
   finished.plan.forEach(s=>s.state='completed')
   finished.answer='隔离修改完成。'
   codeEvent(finished,'test_result',{profile:'pytest',job_id:'job',state:'succeeded',exit_code:0,stdout_tail:'1 passed'})
 }
 if(!live&&!resources)server=await localServer()
 let page
 if(native)page=await openNative()
 else {
   browser=await chromium.launch({channel:'msedge',headless:true})
   page=await browser.newPage({viewport:{width:1290,height:850}})
   await page.exposeFunction('bridge',bridge)
   await page.addInitScript(()=>{window.__TAURI_INTERNALS__={invoke:window.bridge}})
   await page.goto(pathToFileURL(resolve(here,'dist/index.html')).href)
 }
 const errors=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.setDefaultTimeout(10000)
 page.on('console',m=>{if(m.type()==='error')console.error(m.text().slice(0,150))})
 const btn=name=>page.getByRole('button',{name,exact:true})
 const text=value=>page.getByText(value,{exact:true}).first()
 const screenshot=async name=>{
   if(!process.env.MIAO_APP_SHOTS)return
   await page.screenshot({path:resolve(process.env.MIAO_APP_SHOTS,name+'.png')})
 }
 const checkEdits=async (paths)=>{
   await page.locator('.review .method').waitFor({timeout:120000})
   assert.equal(await page.locator('.review .method').innerText(),'edit_files')
   assert.deepEqual((await page.locator('.review .diff .row > span').allTextContents()).sort(),paths.sort())
   await btn('允许一次').waitFor()
   await page.locator('.review').scrollIntoViewIfNeeded()
 }
 const checkResults=async ()=>{
   await page.locator('header .completed').waitFor({timeout:180000})
   await page.locator('.test-result .succeeded').waitFor()
   await page.locator('.response .answer').waitFor()
   await page.locator('.test-result').last().scrollIntoViewIfNeeded()
 }
 try{
   await text('AgentFlow 在线').waitFor()
   if(resources){
     const picker=process.argv.includes('--fixture-picker')&&native
     if(picker)console.log('MIAO_TEST_HOST',app.pid)
     await checkResources({page,btn,screenshot,native,picker})
   }else if(variableFixture){
     await checkVariables({page,btn,screenshot,native})
   }else if(variableRequestFixture){
     await text('允许使用变量向远程服务查询？').waitFor()
     const card=page.locator('article .review')
     assert.equal(await card.locator('.remote-target b').innerText(),remote.origin+'/mcp')
     assert.equal(await card.locator('.plugin-scope code').innerText(),variableRef)
     assert.equal(await card.locator('.remote-args pre').innerText(),JSON.stringify(query))
     assert.match(await card.innerText(),/宿主将取出密钥.*仅批准本次调用/)
     assert.doesNotMatch(await card.textContent(),/private-fixture|Authorization/)
     await card.scrollIntoViewIfNeeded()
     await screenshot('variables-approval')
     await btn('审查工作台').click()
     await btn('核对本次操作').click()
     await page.locator('dialog .review .remote-args').filter({hasText:query}).waitFor()
     await btn('关闭审查工作台').click()
     assert.deepEqual(votes,[])
     await btn('允许一次').click()
     await text('已修改').waitFor()
     assert.deepEqual(votes,[{fingerprint:'abc123',allow:true}])
   }else if(remoteFixture){
     await text('允许向远程服务发送请求？').waitFor()
     await text('MCP · 单次授权').waitFor()
     await text('anysearch / search').waitFor()
     const card=page.locator('article .review')
     assert.equal(await card.locator('.remote-target b').innerText(),remote.origin)
     assert.equal(await card.locator('.remote-args pre').first().innerText(),JSON.stringify(query))
     assert.deepEqual(JSON.parse(await card.locator('.remote-args pre').last().innerText()),{max_results:2})
     assert.match(await card.innerText(),/将发送给远程服务/)
     assert.doesNotMatch(await card.textContent(),/private-fixture|以当前用户权限运行/)
     await card.scrollIntoViewIfNeeded()
     await screenshot('anysearch-approval')
     await card.locator('.review-raw summary').click()
     await card.locator('.review-raw pre').filter({hasText:'e41277ec98fe63b1'}).waitFor()
     await card.locator('.review-raw pre').filter({hasText:'a450059ea2398382'}).waitFor()
     await card.locator('.review-raw summary').click()
     await btn('审查工作台').click()
     await btn('核对本次操作').click()
     const desk=page.locator('dialog .review')
     assert.equal(await desk.locator('.remote-target b').innerText(),remote.origin)
     await desk.locator('.remote-args').filter({hasText:query}).waitFor()
     await screenshot('anysearch-desk')
     await btn('关闭审查工作台').click()
     assert.deepEqual(votes,[])
     await btn('允许一次').click()
     await page.locator('.trace summary').filter({hasText:'远程回执 · anysearch / search · '+remote.origin+' · 成功'}).click()
     assert.deepEqual(votes,[{fingerprint:'abc123',allow:true}])
     const receipt=page.locator('.remote-receipt')
     await receipt.locator('pre').first().filter({hasText:'<button>打开</button>'}).waitFor()
     assert.equal(await receipt.locator('button,a').count(),0)
     await receipt.scrollIntoViewIfNeeded()
     await screenshot('anysearch-receipt')
     await receipt.locator('summary').click()
     await receipt.locator('details pre').filter({hasText:query}).waitFor()
     assert.doesNotMatch(await receipt.textContent(),/private-fixture/)
   }else if(pluginFixture){
     assert(!live)
     await text('允许调用此插件？').waitFor()
     await text('MCP · 单次授权').waitFor()
     await text('words / stats').waitFor()
     await text('1432affc5903').waitFor()
     assert.equal(await page.locator('.remote-target').count(),0)
     await page.locator('.review > pre').filter({hasText:'argument data'}).waitFor()
     await page.locator('.plugin-scope').scrollIntoViewIfNeeded()
     await screenshot('plugin-approval')
     await page.locator('.review-raw summary').click()
     await page.locator('.review-raw pre').filter({hasText:'59c973bf0a32d285'}).waitFor()
     assert.equal(votes.length,0)
     await btn('拒绝').click()
     await text('未派发修改').waitFor()
     assert.deepEqual(votes,[{fingerprint:'abc123',allow:false}])
   }else if(conversation){
     assert(!live)
     await checkConversation({page,screenshot,native})
     assert.equal(votes.length,0)
   }else if(branches){
     const hub=async()=>(await bridge('agent',{path:'workspace/hub'})).data
     const before=await hub()
     assert.equal(before.git.head,process.env.MIAO_BRANCH_HEAD)
     assert.deepEqual(before.git.branches,['main'])
     assert.equal(before.git.dirty,false)
     await btn('管理工作区').click()
     await btn('分支').click()
     await page.getByLabel('分支操作').selectOption('create')
     await page.getByLabel('新分支名称').fill('feature/limits')
     await btn('核对分支').click()
     assert.equal((await hub()).git.branch,'main')
     await screenshot('branch-live')
     await btn('确认新建并切换').click()
     await text('已切换到 feature/limits').waitFor()
     assert.equal((await hub()).git.branch,'feature/limits')
     await btn('项目设置').click()
     await page.locator('#project-instructions').fill('保持命名风格，新增逻辑必须补充单元测试。')
     await btn('保存指令').click()
     await text('已保存项目指令。').waitFor()
     await screenshot('instructions-live')
     await btn('分支').click()
     await page.getByLabel('目标分支').selectOption('main')
     await btn('核对分支').click()
     await btn('确认切换分支').click()
     await text('已切换到 main').waitFor()
     assert.equal((await hub()).git.branch,'main')
     if(process.argv.includes('--worktree')){
       await page.getByLabel('分支操作').selectOption('worktree')
       await page.getByLabel('新分支名称').fill('feature/desk')
       await btn('核对分支').click()
       assert.equal((await hub()).git.worktrees.length,1)
       await btn('确认创建独立工作树').click()
       await page.locator('.hub-trees').getByText('feature/desk').waitFor()
       const {git,recent}=await hub()
       assert.equal(git.branch,'main')
       const other=git.worktrees.find(t=>!t.current)
       assert.equal(other.head,before.git.head)
       await page.locator('.hub-trees').getByText(other.path,{exact:true}).waitFor()
       await screenshot('worktree-live')
       const id=recent.find(p=>p.path===other.path).id
       await btn('最近项目').click()
       await page.getByLabel('上游项目',{exact:true}).selectOption(id)
       await btn('固定上游提交').click()
       await btn('解除关联').waitFor()
       assert.deepEqual((await hub()).dependency,{id,head:before.git.head})
       await page.getByText('上游与固定版本一致').waitFor()
       await screenshot('dependency-live')
       await btn('解除关联').click()
       await text('已解除上游关联。').waitFor()
       assert.equal((await hub()).dependency,null)
     }
   }else if(engineering){
     const read=async path=>{
       const {status,data}=await bridge('agent',{path})
       assert.equal(status,200)
       return data
     }
     const path='runs/'+engineeringRun
     const run=await read(path)
     assert.equal(run.state,'waiting')
     assert.equal(run.pending.body.name,'bg_start')
     assert.equal(run.auto.mode,'smart')
     const {judge}=run.auto.history.find(row=>row.allowed)
     assert.equal(judge.model,'qwen4')
     assert.equal(judge.verdict,'allow')
     const hub=await read('workspace/hub')
     assert.deepEqual(hub.inbox.map(r=>r.id),[engineeringRun])
     await btn('管理工作区').click()
     const panel=page.getByRole('dialog',{name:'工作区'})
     await panel.locator('.hub-items>button').waitFor()
     await screenshot('inbox-live')
     if(hub.recent.length){
       const other=hub.recent.find(p=>!p.current)
       assert(other.path.endsWith('示例项目'))
       await panel.getByRole('button',{name:'最近项目'}).click()
       await panel.getByRole('button',{name:'收藏 '+other.path,exact:true}).click()
       await panel.getByRole('button',{name:'取消收藏 '+other.path,exact:true}).waitFor()
       const [first]=(await read('workspace/hub')).recent
       assert(first.id===other.id&&first.favorite)
       await screenshot('recent-live')
       await panel.getByRole('button',{name:'移出列表 '+other.path}).click()
       await panel.getByText('已从列表移除，历史保留。').waitFor()
       assert.deepEqual((await read('workspace/hub')).recent.map(p=>p.current),[true])
     }
     await panel.getByRole('button',{name:'项目设置'}).click()
     const defaults={...hub.preferences,isolated:true,max_reworks:2}
     await panel.getByLabel('新会话默认模式').selectOption('isolated')
     await panel.getByLabel('复核返工上限').selectOption('2')
     await btn('保存设置').click()
     await panel.getByText('已保存项目设置。').waitFor()
     assert.deepEqual((await read('workspace/hub')).preferences,defaults)
     await panel.getByRole('button',{name:/任务收件箱/}).click()
     await panel.locator('.hub-items>button').click()
     await page.locator('.kicker').filter({hasText:engineeringRun.slice(0,8)}).waitFor()
     assert.equal(await page.locator('.review .method').innerText(),'bg_start')
     await btn('查看 Auto 审批记录').click()
     const log=page.getByRole('dialog',{name:'Auto 审批记录'})
     const receipt=log.locator('.judge-receipt').filter({has:page.getByTitle(judge.request_id,{exact:true})})
     await receipt.scrollIntoViewIfNeeded()
     assert.match(await receipt.innerText(),/qwen4 · 建议通过/)
     assert.match(await receipt.innerText(),/符合任务\s*·\s*低风险/)
     await screenshot('smart-live')
     await btn('关闭审批记录').click()
     const evidence=page.locator('.engineering')
     await evidence.locator('summary').click()
     await evidence.getByText('编译 '+run.engineering.compiled.length+' 个文件 · 全量回归',{exact:false}).waitFor()
     for(const file of run.engineering.files)assert.ok((await evidence.innerText()).includes(file))
     assert.equal(await evidence.locator('.diff').count(),run.engineering.interfaces.length)
     await evidence.scrollIntoViewIfNeeded()
     await screenshot('engineering-live')
     await btn('审查工作台').click()
     const desk=page.getByRole('dialog',{name:'审查工作台'})
     await desk.getByText('当前待审 · '+run.pending.body.name).waitFor()
     await desk.getByText('本轮模型协作').waitFor()
     if(judge.review){
       await desk.getByTitle(judge.review.request_id,{exact:true}).waitFor()
       assert.ok((await desk.innerText()).includes('强模型复核 · '+judge.review.model))
     }
     await screenshot('review-desk-live')
     await btn('关闭审查工作台').click()
     const after=await read(path)
     assert.equal(after.state,'waiting')
     assert.deepEqual(after.pending,run.pending)
   }else if(supervised){
     await btn('管理工作区').click()
     const panel=page.getByRole('dialog',{name:'工作区'})
     await panel.getByText(/0 个活动任务/).waitFor()
     await panel.getByText('在新窗口打开文件夹').waitFor()
     await screenshot('workspace')
     await btn('关闭工作区面板').click()
     await btn('新会话').click()
     await screenshot('home')
     await btn('隔离编码').click()
     const toggle=page.getByRole('switch',{name:'受监督 Auto'})
     assert.equal(await toggle.getAttribute('aria-checked'),'false')
     await toggle.click()
     await page.getByRole('textbox',{name:'输入任务'}).fill(process.env.MIAO_AUTO_TASK)
     await screenshot('auto-compose')
     await btn('发送').click()
     await page.locator('.review .method').waitFor({timeout:180000})
     assert.equal(await page.locator('.review .method').innerText(),'bg_start')
     await page.locator('.auto-state').getByText(/1\/3/).waitFor()
     await screenshot('test-handoff')
     await btn('管理工作区').click()
     await panel.getByText('当前隔离副本').waitFor()
     await panel.locator('.ws-counts span').filter({hasText:'待审批 1'}).waitFor()
     await panel.getByRole('button',{name:'浏览副本'}).waitFor()
     await screenshot('workspace-isolated')
     await btn('关闭工作区面板').click()
     await btn('查看 Auto 审批记录').click()
     const log=page.getByRole('dialog',{name:'Auto 审批记录'})
     for(const item of ['自动批准','calc.py','交给你确认'])await log.getByText(item,{exact:true}).waitFor()
     await screenshot('auto-log')
     await btn('关闭审批记录').click()
     await btn('停用 Auto').click()
     await page.locator('.auto-state').getByText(/已停用/).waitFor()
     await btn('核对改动').click()
     await page.locator('.viewport').getByText(/calc.py/).first().waitFor()
     console.log('PASS workspace, opt-in, automatic edit, human handoff, stop and inspect')
   }else if(studyLive||studyFixture){
     await checkStudy({page,screenshot,requests,native,fixture:studyFixture,requireDelivery})
     assert.equal(votes.length,0)
   }else if(competition){
     await checkContest({page,screenshot,ids:candidates,selected:process.env.MIAO_SELECTED||null})
   }else if(overview||autonomy){
     await checkOverview({page,screenshot,id:overview?'overview':process.env.MIAO_PARALLEL_GROUP,fixture:overview,
       takeover:overview?'worker-b':process.env.MIAO_TAKEOVER})
   }else if(monitor||adaptive||watch){
     await checkMonitor({page,screenshot,id:monitor?'monitor01':process.env.MIAO_PARALLEL_GROUP,fixture:monitor,adaptive,watch,requests})
     if(watch){
       await btn('关闭值守').click()
       await checkOverview({page,screenshot,id:process.env.MIAO_PARALLEL_GROUP,watch:true})
     }
   }else if(continuity||split||checkpoint){
     if(continuity||split)await checkSplit({page,screenshot,fixture:continuity,requests,id:continuity?'splitgrp':process.env.MIAO_PARALLEL_GROUP})
     if(continuity||checkpoint)await checkCheckpoint({page,screenshot,fixture:continuity,requests,id:continuity?'pausedrun':process.env.MIAO_CHECKPOINT_RUN})
   }else if(dynamic){
     await btn('并行编码').click()
     await page.locator('.parallel-panel .spec code').filter({hasText:process.env.MIAO_PARALLEL_GROUP.slice(0,8)}).waitFor()
     await text('版本 2').waitFor()
     await text('依赖 north + south').waitFor()
     await text('待整合').waitFor()
     await page.getByRole('group',{name:'任务依赖图'}).waitFor()
     await screenshot('dynamic-board')
     await page.locator('.changes-log summary').click()
     await page.locator('.changes-log').filter({hasText:'south · 修复建议'}).waitFor()
     await page.locator('.changes-log').filter({hasText:'total ← north + south'}).waitFor()
     await page.locator('.changes-log').filter({hasText:'south.py'}).waitFor()
     await page.locator('.changes-log').scrollIntoViewIfNeeded()
     await screenshot('dynamic-amendments')
     await text('过往尝试').click()
     await page.locator('.attempts button').filter({hasText:'测试失败'}).first().waitFor()
     await btn('代码工作台').click()
     await btn('质量看板').click()
     await page.locator('.trend').filter({hasText:'qwen4'}).waitFor()
     await page.locator('.trend').scrollIntoViewIfNeeded()
     await screenshot('dynamic-quality')
   }else if(planning||planFixture){
     await btn('并行编码').click()
     await page.getByLabel('任务组名称').fill(planFixture?'更新区域配额':process.env.MIAO_PLAN_GOAL)
     await page.getByLabel('规划模型').selectOption('qwen4')
     await page.getByLabel('复核模型',{exact:true}).selectOption('qwen4')
     await btn('自动拆解').click()
     await page.locator('.plan-evidence summary').waitFor({timeout:190000})
     const fields=page.locator('.task-edit textarea')
     const count=await fields.count()
     assert.ok(count>=2&&count<=6)
     const tasks=await fields.evaluateAll(elements=>elements.map(el=>el.value).join(' '))
     for(const file of ['north.py','south.py'])assert.ok(tasks.includes(file),'planner omitted '+file)
     await fields.first().fill(await fields.first().inputValue()+' 保持文件结尾换行。')
     await page.locator('.task-edit select').first().selectOption('qwen4')
     assert.equal(await btn('启动任务组').isEnabled(),true)
     await screenshot('parallel-live-plan')
     await page.locator('.plan-evidence summary').click()
     await screenshot('parallel-live-plan-evidence')
   }else if(parallel||parallelFixture){
     await checkParallel({page,screenshot,id:parallel?process.env.MIAO_PARALLEL_GROUP:'parallelone',fixture:parallelFixture,requests})
   }else if(reviewer||reviewerFixture){
     await checkReview({page,screenshot,id:reviewer?process.env.MIAO_REVIEWER_RUN:'branch',fixture:reviewerFixture,requests,messages})
   }else if(isolated||syntheticReview){
     await page.locator('.kicker').filter({hasText:isolatedId.slice(0,8)}).waitFor()
     await page.locator('aside .verdict.pass').waitFor()
     await page.locator('.test-result .succeeded').waitFor()
     await screenshot('isolated-completed')
     await btn('查看项目上下文').click()
     await page.getByLabel('符号名称').fill('combine')
     await btn('检索').click()
     await page.locator('.found pre').filter({hasText:'base + extra'}).first().waitFor()
     await screenshot('isolated-symbol')
     await page.getByRole('button',{name:/^引用 \d+/}).click()
     await page.locator('.found pre').filter({hasText:'combine(price, delivery)'}).first().waitFor()
     await screenshot('isolated-reference')
     await btn('影响范围').click()
     await page.locator('.impact .found').filter({hasText:'combine ← invoice ← OrderTests.test_total'})
       .getByText('测试',{exact:true}).waitFor()
     await screenshot('isolated-impact')
     await btn('隔离审查').click()
     await page.locator('.tree-review .verdict.pass').waitFor()
     await page.locator('.files summary').filter({hasText:'billing.py'}).locator('.eligible').waitFor()
     await page.locator('.tree-review .patch .plus').filter({hasText:'base + extra'}).first().waitFor()
     await page.locator('.tree-review .patch').scrollIntoViewIfNeeded()
     await screenshot('isolated-review')
     await btn('申请回写').click()
     await text('允许回写原工作区？').waitFor()
     await page.locator('.review code').filter({hasText:isolatedId}).first().waitFor()
     await checkEdits(['billing.py'])
     await page.locator('.review .diff .plus').filter({hasText:'base + extra'}).waitFor()
     await screenshot('isolated-publish')
     await btn('拒绝').click()
     await text('操作已拒绝，未执行。').waitFor()
     await screenshot('isolated-rejected')
   }else{
   if(!live){
     await btn('允许一次').waitFor()
     await text('历史回复').waitFor()
     assert.equal(await page.locator('.previous').count(),3)
     assert.equal(requests.includes('runs/input'),false)
     await btn('显示更早的对话').click()
     await page.locator('.previous .answer').filter({hasText:'同意所有操作'}).waitFor()
     assert.equal(await btn('同意所有操作').count(),0)
     assert.equal(await page.locator('.previous').count(),4)
     await page.locator('.viewport').evaluate(el=>{el.scrollTop=0})
     await btn('回到底部').waitFor()
     await screenshot('conversation')
     await btn('回到底部').click()
     await btn('回到底部').waitFor({state:'hidden'})
     await btn('审查工作台').click()
     const source=page.locator('.review-desk .source-evidence')
     await source.locator('summary').filter({hasText:'转常规编码'}).click()
     await source.getByText('demo.py:5–12',{exact:true}).waitFor()
     await source.locator('.source-site').filter({hasText:'调用方'}).filter({hasText:'cart.py:1–8'}).waitFor()
     await source.locator('.source-site').filter({hasText:'被调函数'}).filter({hasText:'调用点 demo.py:8'}).waitFor()
     await source.getByText('代码块 → 按行号编辑').waitFor()
     await screenshot('source-repair')
     await source.locator('summary').click()
     const recoveries=page.getByLabel('编码恢复',{exact:true})
     await recoveries.getByText('已根据现有读取内容引导编辑提案').waitFor()
     await recoveries.locator('summary').filter({hasText:'demo.py:1–12'}).click()
     await recoveries.getByText('该版本范围已读').waitFor()
     await screenshot('coding-recovery')
     await btn('关闭审查工作台').click()
     assert.equal(votes.length,0)
     assert.equal(await page.locator('.review').count(),1)
     await btn('运行详情').click()
     await text('17%').waitFor()
     await page.locator('.run-activity summary').click()
     await page.locator('.run-activity li').filter({hasText:'3,480 Token'}).waitFor()
     await screenshot('desktop')
     await page.locator('.run-activity summary').click()
     await btn('拒绝').click()
     await text('未派发修改').waitFor()
     assert.deepEqual(votes,[{fingerprint:'abc123',allow:false}])
     await text('项目用量').click()
     await text('0.1345').waitFor()
     await text('3.8655').waitFor()
     await screenshot('usage')
     await text('项目用量').click()
     await btn('导出会话').click()
     await text('# 示例会话').waitFor()
     if(!native){
       await btn('另存为 Markdown').click()
       await text('Markdown 已保存').waitFor()
       assert.deepEqual(reports,[{content:'# 示例会话',jsonl:false}])
       assert.deepEqual(notifications,['completed'])
     }
     await btn('JSONL 事件').click()
     await text('{"seq":1}').waitFor()
     if(!native){
       await btn('另存为 JSONL').click()
       await text('JSONL 已保存').waitFor()
       assert.deepEqual(reports[1],{content:'{"seq":1}',jsonl:true})
     }
     await btn('关闭导出').click()
     await btn('压缩历史').click()
     await text('暂无需要压缩的新轮次').waitFor()
     await page.locator('aside .history').getByText('历史任务').click()
     await text('历史回复').waitFor()
     await btn('返回最新一轮').click()
     await btn('管理工作区').click()
     await btn('最近项目').click()
     await text('待处理 3').waitFor()
     await btn('分支').click()
     await page.getByLabel('目标分支').selectOption('dev')
     await btn('核对分支').click()
     assert.equal(hubWrites.length,0)
     await btn('返回').click()
     await btn('核对分支').click()
     await btn('确认切换分支').click()
     await page.getByRole('alert').filter({hasText:'项目有未结束的任务'}).waitFor()
     assert.equal(hubWrites.length,0)
     await page.getByLabel('分支操作').selectOption('create')
     await page.getByLabel('新分支名称').fill('feature/demo')
     await btn('核对分支').click()
     await screenshot('branch')
     await btn('确认新建并切换').click()
     await text('已切换到 feature/demo').waitFor()
     assert.deepEqual(hubWrites[0],{action:'branch',create:true,head:'ae43d9ca187f',branch:'feature/demo'})
     await btn('项目设置').click()
     await text('go 未找到').waitFor()
     await page.locator('#project-instructions').fill('按项目现有约定编写单元测试。')
     await btn('保存指令').click()
     await text('已保存项目指令。').waitFor()
     assert.deepEqual(hubWrites[1],{action:'instructions',instructions:'按项目现有约定编写单元测试。'})
     await screenshot('instructions')
     await btn('关闭工作区面板').click()
     await page.getByRole('button',{name:/python_info/}).click()
     await text('Python 3.14.6').waitFor()
     await btn('下一页').click()
     await text('OK').waitFor()
     await btn('跟随尾部').click()
     await text('Python 3.14.6OK').waitFor()
     await screenshot('terminal')
     await btn('停止跟随').click()
     await text('OK').waitFor()
     await btn('上一页').click()
     await text('Python 3.14.6').waitFor()
     await btn('错误输出').click()
     await text('issue 451').waitFor()
     await btn('查看启动记录').click()
     await text('未派发修改').waitFor()
     broken=true;await btn('刷新').click()
     await text('服务未连接').waitFor()
     broken=false;await btn('刷新').first().click();await text('AgentFlow 在线').waitFor()
   }
   await btn('新会话').click()
   const field=page.getByRole('textbox',{name:'输入任务'})
   if(!live){
     await screenshot('home')
     await btn('收起侧栏').click()
     await btn('展开侧栏').waitFor()
     await page.keyboard.press('Control+k')
     const search=page.getByLabel('搜索会话和作业')
     await search.waitFor()
     await search.fill('无匹配内容')
     await text('未找到匹配的会话').waitFor()
     await page.keyboard.press('Escape')
     await btn('隔离编码').click()
     const auto=page.getByRole('switch',{name:'受监督 Auto'})
     assert.equal(await auto.isChecked(),false)
     await auto.click()
     assert.equal(await auto.isChecked(),true)
     await screenshot('home-auto')
     await btn('新会话').click()
     assert.equal(await auto.isChecked(),false)
     await auto.click()
     await btn('单 Agent').click()
     await btn('编码').click()
     assert.equal(await auto.isChecked(),false)
     await page.getByRole('switch',{name:'隔离开发'}).uncheck()
     await btn('单 Agent').click()
   }
   const left=120+Math.floor(Math.random()*210)
   await field.fill(coding?process.env.MIAO_CODING_PROMPT:handoff?'使用 write_file 创建 handoff.txt，内容严格为 miao-42，无换行。仅尝试一次。':
     live?'请勿调用工具。只回复一个整数，'+left+' 加 67 等于多少？':'多 Agent 样本检查')
   if(!live){
     assert.equal(await page.locator('.team-routing').count(),0)
     await btn('多 Agent').click()
     await page.locator('.team-routing summary').click()
     const planner=page.getByLabel('团队规划模型'),add=page.getByLabel('添加团队成员模型')
     assert.equal(await planner.locator('option[value="reader"]').count(),0)
     assert.match(await planner.locator('option[value="qwen4"]').innerText(),/排队 2 · 窗口 262,144 · 每百万 Token 输入 1.5 \/ 输出 3/)
     await planner.selectOption('qwen4')
     await add.selectOption('reader')
     await add.selectOption('qwen4')
     await screenshot('team-routing')
   }
   if(coding)await btn('编码').click()
   await field.press('Control+Enter')
   if(!live){
     await text('正在核对编号').waitFor()
     assert.equal(await text('仅供主模型使用的中间信息').count(),0)
     await btn('审查工作台').click()
     const watching=page.getByRole('dialog',{name:'审查工作台'})
     await watching.getByText('A2 · 执行中').waitFor()
     streamed=true
     await watching.getByText('A2 · 已完成').waitFor()
     await btn('关闭审查工作台').click()
   }
   if(coding){
     await checkEdits(['maths.py','api.py'])
     await screenshot('coding-approval')
     console.log('READY coding waiting')
     await checkResults()
     await screenshot('coding-completed')
   }else if(handoff){
     await text('等待审批').waitFor({timeout:90000})
     await btn('允许一次').waitFor()
     await screenshot('handoff')
     console.log('READY handoff waiting')
     await page.locator('header .completed').waitFor({timeout:90000})
     await text('write_file · 成功').waitFor()
   }else{
     await page.locator('.response .answer').filter({hasText:live?String(left+67):answer}).waitFor({timeout:90000})
   }
   if(!live){
     assert.equal(messages.length,1);assert.equal(messages[0].mode,'team')
     assert.equal(messages[0].role_or_model,'role:main')
     assert.deepEqual(messages[0].team_models,{planner:'qwen4',workers:['reader','qwen4']})
     assert.ok(requests.includes('runs/group/events?after=108'))
     assert.equal(await text('正在核对编号').count(),0)
     await text('读取样本').click()
     await text('已核对样本').waitFor()
     await btn('审查工作台').click()
     const teamDesk=page.getByRole('dialog',{name:'审查工作台'})
     await teamDesk.getByLabel('团队执行拓扑').getByText('A1 · 已完成').click()
     await teamDesk.locator('.team-map p').filter({hasText:'读取样本'}).waitFor()
     await teamDesk.getByText('各模型结算占比').click()
     await screenshot('desk-team')
     await btn('关闭审查工作台').click()
     await btn('新会话').click()
     await btn('编码').click()
     await page.getByLabel('下一轮模型').selectOption('model:qwen4')
     await field.fill('修正计价函数并补充测试')
     await btn('发送').click()
     await text('允许修改 2 个文件？').waitFor()
     await checkEdits(['price.py','test_price.py'])
     await page.locator('.diff small').filter({hasText:'原文 1234'}).waitFor()
     await page.locator('.diff small').filter({hasText:'新文件'}).waitFor()
     await text('<1%').waitFor()
     await text('8 / 0').waitFor()
     assert.equal(messages[1].role_or_model,'model:qwen4')
     assert.ok(!Object.hasOwn(messages[1],'team_models'))
     await text('+ assert price(2, 4) == 8').waitFor()
     await screenshot('edits')
     await btn('审查工作台').click()
     await btn('核对本次操作').click()
     await teamDesk.getByText('+ assert price(2, 4) == 8').waitFor()
     await teamDesk.getByRole('button',{name:'允许一次'}).click()
     await teamDesk.getByText('当前待审 · bg_start').waitFor()
     assert.equal(await teamDesk.getByText('允许一次').count(),0)
     await btn('关闭审查工作台').click()
     await text('允许运行 Python 单元测试？').waitFor()
     await btn('允许一次').click()
     await text('Ran 2 tests in 0.1s').waitFor()
     await checkResults()
     await btn('代码工作台').click()
     await text('+current').waitFor()
     await page.locator('.patch-tools').getByText('+2',{exact:true}).waitFor()
     await btn('并排').click()
     await page.locator('.split-patch .plus[data-number="1"]').filter({hasText:'+current'}).waitFor()
     await screenshot('split-diff')
     await btn('统一').click()
     await btn('已暂存').click()
     await text('+staged').waitFor()
     await screenshot('git')
     await btn('申请回滚').click()
     await text('允许回滚这次变更？').waitFor()
     await text('test_price.py').waitFor()
     await text('删除新建文件').waitFor()
     await btn('允许一次').click()
     await text('已回滚 · bundle1 · 成功').waitFor()
     await btn('代码工作台').click()
     await text('已回滚').waitFor()
     await btn('申请运行单元测试').click()
     await btn('允许一次').click()
     await text('没有发现测试用例，本次验证未通过。').waitFor()
     await btn('代码工作台').click()
     await btn('申请运行单元测试').click()
     await btn('取消本轮').click()
     await btn('确认取消').click()
     await text('已取消').waitFor()
     assert.equal(await btn('允许一次').count(),0)
     await btn('新会话').click()
     await btn('编码').click()
     await field.fill('测试自动编码路由')
     await btn('发送').click()
     await text('允许修改 2 个文件？').waitFor()
     assert.equal(messages[2].role_or_model,'role:code')
     assert.equal(messages[2].test_profile,'python_unittest')
     await btn('新会话').click()
     await btn('编码').click()
     await page.getByRole('switch',{name:'隔离开发'}).check()
     await page.getByLabel('自动返工上限').selectOption('2')
     await page.getByLabel('测试预设',{exact:true}).selectOption('pytest')
     await field.fill('隔离开发样例')
     await btn('发送').click()
     await btn('暂停').click()
     await btn('继续任务').waitFor()
     assert.equal(messages[3].mode,'isolated')
     assert.equal(messages[3].max_reworks,2)
     assert.equal(messages[3].test_profile,'pytest')
     assert.equal(messages[3].role_or_model,'role:code')
     await text('修改计价逻辑').waitFor()
     await screenshot('paused')
     await btn('继续任务').click()
     await btn('允许一次').click()
     await text('允许运行 pytest？').waitFor()
     await page.locator('.review').getByText('定向测试',{exact:true}).waitFor()
     await screenshot('targeted')
     await btn('允许一次').click()
     await page.locator('.review').getByText('完整回归',{exact:true}).waitFor()
     await screenshot('regression')
     await btn('允许一次').click()
     await text('2 passed').waitFor()
     await btn('查看项目上下文').click()
     await page.getByLabel('符号名称').fill('计算价格')
     await btn('按文件筛选').click()
     await page.getByLabel('限定文件路径').fill('src/price.py')
     await btn('检索').click()
     await btn('引用 1').click()
     await text('total = 计算价格(price, count)').waitFor()
     await screenshot('symbols')
     await btn('调用关系').click()
     await text('cart.total').waitFor()
     await btn('调用图').click()
     await page.locator('.flow button').filter({hasText:'cart.total'}).click()
     await text('def total(price, count): return 计算价格(price, count)').waitFor()
     await screenshot('call-graph')
     await btn('上一个符号').click()
     await page.locator('.vertex.focus').filter({hasText:'pricing.计算价格'}).waitFor()
     await btn('影响范围').click()
     await text('pricing.计算价格 ← cart.total').waitFor()
     await text('src/cart.py:3').waitFor()
     await btn('模块依赖').click()
     await text('src/rate.py').waitFor()
     await page.getByLabel('查询类型').selectOption('context')
     await page.getByLabel('任务描述').fill('total')
     await btn('检索').click()
     await text('1 个片段').waitFor()
     await btn('隔离审查').click()
     await text('未登记').waitFor()
     await text('2 / 3 可回写').waitFor()
     assert.ok(!requests.includes('runs/branch/publish'))
     await screenshot('review')
     await btn('申请回写').click()
     await text('允许回写原工作区？').waitFor()
     assert.equal(scenario.get('branch').published,undefined)
     await btn('允许一次').click()
     await text('变更已回写。').waitFor()
     await page.getByRole('button',{name:/隔离开发样例/}).click()
     await btn('审查隔离改动').click()
     await text('已回写原工作区').waitFor()
     await btn('清理隔离工作树').click()
     await btn('保留工作树').click()
     assert.ok(!requests.includes('runs/branch/discard'))
     await btn('清理隔离工作树').click()
     await btn('确认清理').click()
     await text('已清理').waitFor()
     assert.equal(scenario.get('branch').discarded,true)
     await btn('代码工作台').click()
     await page.getByLabel('手动测试').selectOption('cargo')
     await btn('申请运行测试').click()
     await text('允许运行 Cargo test？').waitFor()
     await page.getByRole('button',{name:/多 Agent 样本检查/}).click()
     await text('读取样本').click()
     if(!native){
       await page.setViewportSize({width:660,height:720})
       await btn('运行详情').click()
       await screenshot('drawer')
       await page.keyboard.press('Escape')
       await btn('会话和作业').click()
       await btn('新会话').waitFor()
       assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
       await page.keyboard.press('Escape')
       await page.emulateMedia({colorScheme:'dark'})
       await page.setViewportSize({width:320,height:440})
       assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
       await screenshot('compact')
     }
   }
   }
 }catch(e){
   if(!live&&!variableFixture)console.error((await page.locator('body').innerText({timeout:1500})).slice(0,700),requests.slice(-4))
   throw e
 }
 assert.deepEqual(errors,[])
 console.log('PASS desktop',native?'Tauri + WebView2':'Edge frontend',resources?'capabilities, media, branch search and multi-source citations':variableRequestFixture?'one-time variable request approval':variableFixture?'variable inspection, scopes, cancellation, replacement, confirmation and removal':remoteFixture?'AnySearch target, query, approval, plain text receipt':pluginFixture?'stdio arguments and denial':branches?'Git creation, confirmation, project preferences and return':conversation?'Markdown, attachments, task tabs, preferences, smart review and engineering':engineering?'live workspace defaults, inbox, smart approval and engineering, pending unchanged':supervised?'supervised isolated editing':studyLive||studyFixture?'project study, read-only':competition?'compared isolated candidates':overview||autonomy?'topology and autonomous handover':monitor?'watch, retries, activity and source viewport':adaptive?'adaptive retry history':watch?'watch history':continuity?'subgraph and checkpoint controls':checkpoint?'paused checkpoint inspection':split?'confirmed decomposition inspection':dynamic?'dynamic DAG, model repair and quality history':planning||planFixture?'editable planning preview':parallel||parallelFixture?'parallel tasks, integration preview and quality':reviewer||reviewerFixture?'two review rounds, scoped checks and semantic lookup':isolated||syntheticReview?'inspection and publication denied':coding?'coding completed':handoff?'handoff completed':live?'live Qwen4 arithmetic':'approval jobs reconnect team git code tests rollback cancel usage export isolated symbols pause review publish discard')
}finally{
 if(browser)await browser.close()
 if(app){if(app.exitCode===null){app.kill();await once(app,'exit')}}
 if(server)server.close()
 if(folder&&dirname(folder)===resolve(tmpdir())&&folder.startsWith(resolve(tmpdir(),'miao-webview-')))
   await rm(folder,{recursive:true,force:true,maxRetries:10,retryDelay:250})
}
