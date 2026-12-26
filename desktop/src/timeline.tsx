import {useEffect, useState} from 'react'
import {sourceLabel} from './recall'
import {MemoryVote,Lesson} from './learning'
import type {Evidence} from './recall'
import {CopyText,Formatted} from './markdown'
import {EngineeringReview} from './controls'
import {codingRecovery, SourceEvidence} from './run-activity'
import {JudgeEvidence,pendingDecision} from './review-desk'
import {CheckCircle2, ChevronRight, CircleAlert, CircleDashed, FileDiff, FlaskConical, Globe, ShieldCheck, UsersRound} from 'lucide-react'
import {Agent, Approval, CheckScope, Event, JobStatus, Run, api, json, remoteMcp, status, time, RunRow,usePoll,variableRequest} from './api'
import {defaultTest,isTest,testName} from './workbench'
import {Recovery} from './recovery'
import {checkName,Findings} from './reviewer'

export function Mark(){
  return <svg className="mark" width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
    <path fill="currentColor" d="M2.5 6q0-3.8 3.3-1.8l6.4 4a20 20 0 0 1 7.6 0l6.4-4q3.3-2 3.3 1.8v11c0 7-5.5 11.5-13.5 11.5S2.5 24 2.5 17z"/>
    <path stroke="white" fill="none" strokeWidth="2.3" strokeLinecap="round" d="M10 15v3m12-3v3M14 21q2 2 4 0"/>
  </svg>
}

export function Badge({state}:{state:string}){
  return <span className={'badge '+state}>{status(state)}</span>
}

function Reply({text,team,complete}:{text:string;team?:boolean;complete?:boolean}){
  return <section className="response">
    <h3><Mark/>{team?'汇总答复':'Miao'}</h3>
    <Formatted text={text}/>
    {complete&&<div className="row copy"><CopyText label="复制答复" text={text}/></div>}
  </section>
}

// Past turns show only user text and the final answer. Approvals come from the selected run.
function Previous({row,visit,loaded}:{row:RunRow;visit:(id:string)=>void;loaded:()=>void}){
  const {value,error}=usePoll(row.id,()=>api<Run>('runs/'+row.id),0)
  useEffect(()=>{if(value||error)loaded()},[value,error])
  return <section className="previous">
    <div className="bubble">{row.text}</div>
    {value?.answer?<Reply text={value.answer} team={value.mode==='team'} complete/>:
      <p className="turn-state muted">{error||(!value?'读取中…':status(value.state))}</p>}
    <button className="inspect-turn" onClick={()=>visit(row.id)}>查看本轮详情<ChevronRight/></button>
  </section>
}

function FileEdit({path,old,next,expected}:{path:string;old?:string;next:string;expected?:string}){
  return <div className="diff">
    <div className="row"><FileDiff/><span className="grow">{path}</span>
      {expected&&<small title={expected}>{expected==='new'?'新文件':'原文 '+expected.slice(0,12)}</small>}</div>
    {old!=null&&<pre className="minus">{old.split('\n').map(x=>'− '+x).join('\n')}</pre>}
    <pre className="plus">{next.split('\n').map(x=>'+ '+x).join('\n')}</pre>
  </div>
}

function remoteText(text:string){
  return text.replace(/[\u202a-\u202e\u2066-\u2069]/g,c=>'\\u'+c.charCodeAt(0).toString(16))
}

function RemoteArguments({args}:{args:Partial<Approval['body']['arguments']>}){
  const {query,...other}=args
  return <section className="remote-args" aria-label="将发送的参数">
    {typeof query==='string'?<>
      <b>查询正文</b><pre>{remoteText(json(query))}</pre>
      {!!Object.keys(other).length&&<><small>其他参数</small><pre>{remoteText(JSON.stringify(other))}</pre></>}
    </>:<><b>调用参数</b><pre>{remoteText(json(args))}</pre></>}
  </section>
}

function Review({run,op,onVote,busy,tree}:{run:Run;op:Approval;tree?:string;onVote:(allow:boolean)=>void;busy:boolean}){
  const {name,arguments:args,binding}=op.body
  const decision=pendingDecision(run)
  const [now,setNow]=useState(Date.now())
  useEffect(()=>{const timer=setInterval(()=>setNow(Date.now()),1000);return()=>clearInterval(timer)},[])
  const remaining=Math.max(0,Math.ceil(op.expires-now/1000))
  if(name==='variable_request'){
    const request=variableRequest(op.body)
    const {id,fingerprint,expires}=op
    return <section className="review" aria-label="操作审批">
      <div className="row spread"><h3><ShieldCheck/>允许使用变量向远程服务查询？</h3>
        <small>{remaining?'剩余 '+remaining+' 秒':'审批已过期'}</small></div>
      <div className="review-target"><span className="method">{name}</span><span>变量授权 · 仅本次</span></div>
      {request?<>
        <section className="plugin-scope" aria-label="变量授权范围">
          <div className="row remote-target"><Globe/>网络目标 <b>{request.origin}</b></div>
          <div className="row">变量引用 <code>{request.ref}</code></div>
          <p>批准后，宿主将取出密钥，向上述服务认证并发送以下查询。仅批准本次调用。</p>
        </section>
        <RemoteArguments args={{query:request.query}}/>
      </>:<p role="alert">无法核对变量引用或网络目标，请拒绝本次调用。</p>}
      <details className="review-raw"><summary>核对参数与指纹</summary>
        <pre>{remoteText(json({id,fingerprint,expires,name,...request}))}</pre>
      </details>
      <div className="row end review-actions">
        <button className="outline" disabled={busy} onClick={()=>onVote(false)}>{remaining?'拒绝':'关闭过期审批'}</button>
        <button className="primary" disabled={!request||!remaining||busy} onClick={()=>onVote(true)}>允许一次</button>
      </div>
    </section>
  }
  const editing=name==='apply_patch'||name==='write_file'
  const plugin=name.startsWith('mcp__')
  const remote=plugin?remoteMcp(binding):undefined
  const profile=args.profile
  const testing=name==='bg_start'&&profile&&isTest(profile)
  const label:Record<string,string>={
    create_landscape:'允许本机生成一幅风景插画？',
    activate_capability:'允许本轮启用这项能力？',
    write_file:'允许创建文件？',apply_patch:'允许修改文件？',edit_files:'允许修改 '+args.edits?.length+' 个文件？',
    rollback_changes:'允许回滚这次变更？',
    bg_start:testing?(profile===defaultTest?'允许运行 Python 单元测试？':'允许运行 '+testName(profile)+'？'):'允许启动本机作业？',
    bg_kill:'确认终止本机作业？',
    ssh_job_start:'允许提交远程作业？',ssh_job_kill:'确认终止远程作业？',ssh_exec:'允许执行远端命令？',
    mcp__blender__inspect_scene:'允许 Blender 读取场景？'
  }
  return <section className="review" aria-label="操作审批">
    <div className="row spread"><h3><ShieldCheck/>{remote?'允许向远程服务发送请求？':binding?.parallel_group?'允许写入整合工作树？':
      binding?.source_run?'允许回写原工作区？':label[name]||(plugin?'允许调用此插件？':'允许调用此工具？')}</h3>
      <small>{remaining?'剩余 '+remaining+' 秒':'审批已过期'}</small></div>
    <div className="review-target">
      <span className="method">{name}</span>
      <span>{plugin?'MCP · 单次授权':binding?.source_run?'主工作区':binding?.parallel_group?'整合工作树':tree?'隔离副本':args.target||'本机'}</span>
    </div>
    {name==='create_landscape'&&<div className="plugin-scope"><b>本机模型 · 参数风景画</b>
      <p>仅批准本次生成。宿主将提交以下描述，完成后可在「媒体工作台」预览和导出 PNG。</p></div>}
    {name==='activate_capability'&&<p>只在本轮启用所列能力。后续实际操作仍按各自规则审批。</p>}
    {plugin&&<section className="plugin-scope" aria-label="插件授权范围">
      {remote&&<div className="row remote-target"><Globe/>网络目标 <b>{remote.origin}</b><small>Streamable HTTP</small></div>}
      <div className="row spread"><b>{binding?.server} / {binding?.tool}</b><small>版本 {binding?.version||'未提供'}</small></div>
      <div>连接 <code title={binding?.connection}>{binding?.connection?.slice(0,12)}</code>　工具定义 <code title={binding?.schema_sha256}>{binding?.schema_sha256?.slice(0,12)}</code></div>
      <p>{remote?'允许后，以下参数将发送给远程服务。请确认其中没有密钥或私人信息。':
        '仅批准以下参数的一次调用。插件以当前用户权限运行，连接重载后需重新核对。'}</p>
    </section>}
    {decision?.judge&&<div className="manual-evidence">
      <b>转人工核对 · {decision.reason}</b>
      <JudgeEvidence judge={decision.judge} reason={decision.reason}/>
    </div>}
    {binding?.source_run&&<p>从隔离运行 <code>{binding.source_run}</code> 回写以下文件。</p>}
    {binding?.parallel_group&&<>
      <p>将候选文件写入任务组 <code>{binding.parallel_group.slice(0,8)}</code> 的独立工作树。原工作区保持不变。</p>
      {Object.entries(binding.resolutions||{}).map(([file,id])=>
        <p key={file}><code>{file}</code>　{typeof id==='string'?'采用 '+id+' 的完整文件':
          <>手动合并　<code title={id.merged_sha256}>{id.merged_sha256.slice(0,12)}</code></>}</p>)}
    </>}
    {remote?<RemoteArguments args={args}/>:editing?<FileEdit path={args.path} old={args.old} next={args.new??args.content}/>:
      name==='edit_files'?args.edits?.map((e,i)=><FileEdit key={i} path={e.path} expected={e.expected_sha256}
        old={e.expected_sha256==='new'?undefined:e.old} next={e.new}/>):
      name==='rollback_changes'?<>
        <p>变更编号　<code>{args.change_id}</code></p>
        {binding?.files?.map(f=><div className="row" key={f.path}>
          <FileDiff/><span>{f.path}</span><small>{f.before_sha256?'恢复原文':'删除新建文件'}</small>
        </div>)}
      </>:!testing||Object.keys(args).some(k=>k!=='profile')?<pre>{json(args)}</pre>:null}
    {testing&&<>
      {binding?.targets?.length?<p><b>定向测试</b>　<code>{binding.targets.join('、')}</code><br/>
        定向检查通过后将单独申请完整回归。</p>:<p><b>完整回归</b>　运行所选预设的全部检查。</p>}
      {binding?.command&&<div className="review-command">
        <small>执行命令{binding.timeout_ms?' · 限时 '+binding.timeout_ms/1000+' 秒':''}</small>
        <pre>{[binding.command,...(binding.args||[])].map(x=>/^[a-zA-Z0-9_.:/\\-]+$/.test(x)?x:JSON.stringify(x)).join(' ')}</pre>
        {binding.identity&&<div>执行身份　{binding.identity}</div>}
        {binding.cache&&<div>离线缓存　{binding.cache}</div>}
      </div>}
      {tree&&<div className="muted">{tree}</div>}
      <p>测试会执行项目代码，请先核对改动和命令。</p>
    </>}
    {!plugin&&binding&&!(testing&&binding.command)&&!binding.source_run&&!binding.parallel_group&&name!=='rollback_changes'&&<div><div className="muted">实际执行配置</div><pre>{json(binding)}</pre></div>}
    <details className="review-raw"><summary>核对完整参数与指纹</summary>
      <pre>{remote?remoteText(json({...op,body:{...op.body,binding:remote}})):json(op)}</pre>
    </details>
    <div className="row end review-actions"><button className="outline" disabled={busy} onClick={()=>onVote(false)}>{remaining?'拒绝':'关闭过期审批'}</button>
      <button className="primary" disabled={!remaining||busy} onClick={()=>onVote(true)}>允许一次</button></div>
  </section>
}

export function PendingReview({run,act,busy}:{run:Run;busy:boolean;act:(path:string,data:object)=>void}){
  const op=run.pending
  if(run.state!=='waiting'||!op)return null
  return <Review run={run} key={op.id+':'+op.fingerprint} op={op} busy={busy||!!run.cancel_requested}
    tree={run.isolation?.workspace}
    onVote={allow=>act('runs/'+run.id+'/approvals/'+op.id+'?async=1',{allow,fingerprint:op.fingerprint})}/>
}

function Team({agents}:{agents:Agent[]}){
  return <section className="team"><h3><UsersRound/>分工进度　{agents.filter(a=>a.state==='completed').length} / {agents.length}</h3>
    {agents.map(a=><details key={a.agent}>
      <summary><div className="row"><ChevronRight/><b>{a.agent}</b>{a.model&&<small>{a.model}</small>}<span className="grow">{a.task}</span><Badge state={a.state}/></div></summary>
      <Formatted text={a.answer||a.error||status(a.state)}/>
      {!!a.sources?.length&&<pre>{json(a.sources)}</pre>}
    </details>)}
  </section>
}

function TestResult({job}:{job:JobStatus & CheckScope & {job_id:string;error?:string;profile?:string}}){
  return <section className="test-result">
    <div className="row spread"><h3><FlaskConical/>{job.scope&&checkName(job.scope)+' · '}{testName(job.profile||defaultTest)}</h3>
      <Badge state={job.error?'failed':job.state}/></div>
    {!!job.targets?.length&&<code>{job.targets.join('、')}</code>}
    <small>退出码 {job.exit_code??'—'}　作业 {job.job_id}</small>
    {job.error&&<p className="notice">{job.error==='no_tests'?'没有发现测试用例，本次验证未通过。':job.error==='tests_failed'?'测试未通过。':job.error}</p>}
    {job.stdout_tail&&<pre>{job.stdout_tail}</pre>}
    {job.stderr_tail&&<pre>{job.stderr_tail}</pre>}
  </section>
}

function Trace({events,profile}:{events:Event[];profile?:string}){
  const calls=new Map<string,{name:string;arguments:unknown}>()
  const steps=[]
  for(const event of events){
    const {body:b,kind,seq,at}=event
    if(kind==='message'){
      for(const c of b.tool_calls||[])calls.set(c.id,c)
      if(b.role!=='tool')continue
      const c=calls.get(b.tool_call_id)
      let result
      try{result=JSON.parse(b.content)}catch{result={status:'unknown',content:b.content}}
      const remote=remoteMcp(result?.mcp)
      if(remote){
        steps.push({seq,at,name:'远程回执 · '+remote.server+' / '+remote.tool+' · '+remote.origin,
          val:remoteText(json({arguments:c?.arguments,...result,mcp:remote})),state:result.status,
          output:Array.isArray(result.result)&&result.result.every((item:unknown)=>typeof item==='string')
            ?remoteText(result.result.join('\n\n')):''})
      }else steps.push({seq,at,name:c?.name||'工具回执',val:{arguments:c?.arguments,...result},state:result.status})
    }else if(kind==='coding_recovery'){
      steps.push({seq,at,name:codingRecovery(b),val:b,state:'recovery'})
    }else if(kind==='change'||kind==='isolated_change'){
      steps.push({seq,at,name:(kind==='isolated_change'?'隔离修改':'已记录变更')+' · '+b.files.length+' 个文件',val:b,state:'ok'})
    }else if(kind==='published'){
      steps.push({seq,at,name:'已回写原工作区',val:b,state:'ok'})
    }else if(kind==='rollback'){
      steps.push({seq,at,name:'已回滚 · '+b.slice(0,8),val:{change_id:b},state:'ok'})
    }else if(kind==='test_result'){
      steps.push({seq,job:{profile,...b}})
    }else if(kind==='review'){
      steps.push({seq,at,review:b,name:(b.round?'第 '+b.round+' 轮 · ':'')+'独立复核',
        state:b.verdict==='pass'?'ok':'changes_requested'})
    }else if(kind==='checkpoint'){
      steps.push({seq,at,name:'压缩上下文 · '+b.before_bytes+' → '+b.after_bytes+' B',val:b,state:'ok'})
    }else if(kind==='job_reconciliation'){
      steps.push({seq,at,name:'已核对原作业',val:b,state:b.found?'ok':'unknown'})
    }else if(kind==='owner_review'){
      steps.push({seq,at,name:'人工核对记录',val:b.note,state:'completed'})
    }else if(kind==='parallel_context'){
      if(b.previous_attempt)steps.push({seq:seq+'-prior',at,name:'前次失败依据',
        val:[b.previous_attempt.analysis.summary,b.previous_attempt.note,b.previous_attempt.run_id].join('\n'),state:'ok'})
      if(b.tasks)steps.push({seq,at,name:'已继承前置任务 '+b.tasks.map((t:{id:string})=>t.id).join(' + '),
        val:['文件　'+b.files.join('、'),...b.tasks.map((t:{id:string;summary:string})=>t.id+'　'+t.summary)].join('\n'),state:'ok'})
    }
  }
  return <div className="trace">{steps.map(s=>'job' in s?<TestResult key={s.seq} job={s.job}/>:<details key={s.seq}>
    <summary><div className="row">{s.state==='ok'?<CheckCircle2/>:<CircleAlert/>}
      <span className="grow">{s.name}{s.state==='recovery'?'':' · '+status(s.state)}</span><small>{time(s.at)}</small><ChevronRight/></div></summary>
    {'review' in s?<div className="review-trace"><p>{s.review.summary}</p><Findings review={s.review}/></div>:
      'output' in s&&s.output?<div className="remote-receipt">
        <pre>{s.output}</pre>
        <details><summary>查看调用参数与原始回执</summary><pre>{s.val}</pre></details>
      </div>:<pre>{typeof s.val==='string'?s.val:json(s.val)}</pre>}
  </details>)}</div>
}

function RecallEvidence({run,remember}:{run:Run;remember?:()=>void}){
  const [detail,show]=useState<{label:string;body:string;verified?:boolean}>()
  const [busy,loading]=useState(false)
  const refs=run.recall?.sources
  if(!refs?.length)return null
  async function resolve(ref:Evidence){
    if(!ref.label||busy)return
    show(undefined);loading(true)
    try{
      const r=await api<{source:Evidence&{text:string}}>('recall',{action:'resolve',run_id:run.id,label:ref.label})
      if(r.source.sha256!==ref.sha256)throw Error()
      show({label:ref.label,body:r.source.text,verified:true})
    }catch{show({label:ref.label,body:'来源已变更、被移除或暂时无法读取。'})}
    finally{loading(false)}
  }
  return <details className="r-evidence" onToggle={e=>{if(!e.currentTarget.open)show(undefined)}}>
    <summary>使用了 {refs.length} 条本机依据</summary>
    {refs.map((ref,i)=><div key={i}>
      <button className="r-resolve" disabled={busy} onClick={()=>resolve(ref)}>[{ref.label}] {sourceLabel(ref)} · {ref.sha256.slice(0,8)}　回看</button>
      {detail&&detail.label===ref.label&&<><p>{detail.body}</p>
          {detail.verified&&ref.kind==='memory'&&run.state==='completed'&&<MemoryVote id={run.id} label={detail.label}/>}</>}</div>)}
    <button onClick={remember}>项目记忆</button>
  </details>
}

export function Timeline({run,events,busy,act,history,visit,loaded,remember}:{
  remember?:()=>void
  run:Run;events:Event[];busy:boolean;act:(path:string,data:object)=>void
  history?:RunRow[];visit:(id:string)=>void;loaded:()=>void
}){
  const [limit,show]=useState(3)
  const offset=history?.findIndex(r=>r.id===run.id)??-1
  const prior=offset<0?[]:history!.slice(offset+1)
  let temp='',answer=''
  const agents=new Map<string,Agent>()
  for(const {kind,body} of events){
    if(kind==='team_plan')for(const a of body.tasks)agents.set(a.agent,{...a,state:'queued'})
    if(kind==='team_agent')agents.set(body.agent,body)
    if(kind==='text_delta')temp+=body
    if(kind==='message'&&body.role==='assistant'){
      temp=''
      if(!body.tool_calls?.length)answer=body.content
    }
  }
  const path='runs/'+run.id, op=run.pending
  const reply=run.answer||answer||(run.state==='inferring'?temp:'')
  const resume=()=>act(path+'/resume?async=1',{})
  return <article className="chat">
    {prior.length>limit&&<button className="more-turns" onClick={()=>show(limit+5)}>显示更早的对话</button>}
    {prior.slice(0,limit).reverse().map(row=><Previous key={row.id} row={row} visit={visit} loaded={loaded}/>)}
    <h1 className="bubble">{run.text}</h1>
    <div className="kicker">{run.mode==='team'?'多 Agent':run.mode==='isolated'?'隔离开发':run.mode==='code'?'编码':'单 Agent'} · {run.id.slice(0,8)}</div>
    {run.team_models&&<p className="muted">规划 {run.team_models.planner||'跟随主模型'}　成员 {run.team_models.workers?.join(' → ')||'跟随主模型'}</p>}
    {agents.size>0&&<Team agents={[...agents.values()]}/>}
    <Trace events={events} profile={run.test_profile}/>
    <SourceEvidence events={events}/>
    {run.recall?.reason==='candidate'&&<button className="outline r-evidence" onClick={remember}>本轮有记忆建议 · 打开项目记忆核对</button>}
    <RecallEvidence key={'recall-'+run.id} run={run} remember={remember}/>
    {run.engineering&&<EngineeringReview data={run.engineering}/>}
    {run.plan?.some(s=>s.state==='active'&&s.id.startsWith('repair-'))&&run.review&&
      <div className="notice">正在按第 {run.review.round} 轮复核意见返工。回归测试仍需审批。
        <Findings review={run.review}/>
      </div>}
    {reply&&<Reply text={reply} team={run.mode==='team'} complete={run.state==='completed'}/>}
    <Lesson key={'lesson-'+run.id} run={run} local={events.some(e=>e.kind==='local_memory_source')} remember={remember}/>
    <PendingReview run={run} act={act} busy={busy}/>
    {run.state==='inferring'&&<div className="row muted"><CircleDashed className="spin"/>正在生成</div>}
    {run.state==='paused'&&<section className="pause-point row spread">
      <div><h3>已暂停</h3><small>从已记录的进度继续，已确认的操作将保留。</small></div>
      <button className="primary" disabled={busy} onClick={resume}>继续任务</button>
    </section>}
    {run.state!=='paused'&&run.pause_requested&&!run.cancel_requested&&
      <p className="muted">已请求暂停，等待当前步骤完成。</p>}
    {run.state==='cancelled'?<p className="muted">本轮已取消。已完成的操作仍然保留。</p>:
      run.cancel_requested&&<p className="notice">已请求取消，等待在途操作返回结果。</p>}
    {run.state==='ready'&&!run.pause_requested&&!run.cancel_requested&&(op?.state==='dispatching'?
      <div className="row muted"><CircleDashed className="spin"/>正在执行 {op.body.name.startsWith('mcp__')?op.body.name:op.body.arguments.profile||op.body.name}</div>:
      <div className="row muted">准备中<button className="outline" disabled={busy} onClick={resume}>继续运行</button></div>)}
    {run.state==='unknown'&&<Recovery run={run} busy={busy} act={act} preview={temp}/>}
    {run.state==='blocked'&&<div className="notice">本轮已停止 · {run.failure?.reason||'已关闭'}</div>}
  </article>
}
