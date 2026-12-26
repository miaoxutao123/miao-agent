import {useEffect,useState} from 'react'
import {ArrowRight, Boxes, Check, ChevronRight, GitMerge, Layers, Plus, RotateCw, Square, Trash2, Workflow, X} from 'lucide-react'
import {api,errorText,status,TestProfile,usePoll,Models,Finding} from './api'
import {TestSelect,testName} from './workbench'
import {Quality,Metrics} from './quality'
import {MergeCandidates} from './merge'
import {SplitLog,Split,Replacement} from './split'
import {GroupTools,Repair} from './adaptive'
import {ModelChoice,Activity,Revision} from './mission'
import {Automation,AutomationLog,Verification} from './autonomy'
import {Monitor,StrategyCard,Strategy,Cause,Watch} from './monitor'
import {Flowchart,GraphNode} from './flowchart'

export type InputTask={id:string;text:string;depends_on:string[];model?:string}
type Plan={model:string;tasks:InputTask[];evidence?:{path:string;line:number;name:string;snippet:string}[]}
type Proposal={deferred?:boolean;auto_retry:boolean;review_model?:string;audit_model?:string;max_retries:number;title:string;tasks:InputTask[];message_id:string;test_profile:string;max_reworks:number;concurrency:number}
export type Member=InputTask & {strategy?:Strategy;can_rewire?:boolean;can_decompose?:boolean;decomposed_from?:string;
  history?:{strategy?:Strategy;run_id:string;state:string;verdict?:string;repair_id?:string;analysis?:{kind:string;summary:string}}[];can_retry?:boolean;attempt?:number
  analysis?:{cause?:Cause;summary:string;targets?:string[];findings?:Finding[]}
  run_id?:string;session?:string;state:string;verdict?:string;files:string[];pending?:string;error?:string}
type Integration={run_id:string;session:string;state:string;verdict?:string;published:boolean}
export type Group={verifications?:Verification[];deferred?:boolean;max_retries?:number;automations?:Automation[];watch?:Watch;decompositions?:Replacement[];decomposition_previews?:Split[];decomposition_limit?:number;repairs?:Repair[];revision?:number;can_revise?:boolean;amendments?:Amendment[];auto_retry?:boolean;planner?:Omit<Plan,'tasks'>;review_model?:string;audit_model?:string;retries_left?:number;id:string;title:string;state:string;test_profile:string;concurrency:number;tasks:Member[];integration?:Integration;quality?:Quality}
export type Amendment={revision:number;before?:Record<string,string[]>;add?:InputTask[];dependencies?:Record<string,string[]>}
type Room=ReturnType<typeof useParallel>
const initial=():Proposal=>({auto_retry:false,title:'',message_id:crypto.randomUUID(),test_profile:'python_unittest',max_reworks:1,max_retries:2,concurrency:2,
  tasks:['A1','A2'].map(id=>({id,text:'',depends_on:[]}))})
const active=['running','waiting','paused','ready_to_merge','integrating']
const canClean=['ready_to_merge','reviewed','published','blocked','cancelled']

export function useParallel(open:boolean,tick:number){
  const [selected,select]=useState<string>()
  const [draft,setDraft]=useState(initial)
  const [planning,plan]=useState(false)
  const [planner,setPlanner]=useState<string>()
  const [preview,setPreview]=useState<Plan>()
  const [pending,setPending]=useState(false)
  const [error,setError]=useState('')
  const [version,refresh]=useState(0)
  const groups=usePoll(open?'parallel':'',()=>api<Group[]>('parallel'),1800,tick+version)
  useEffect(()=>{
    if(open&&selected===undefined&&groups.value)select(groups.value[0]?.id??'')
  },[open,selected,groups.value])
  const id=selected??groups.value?.[0]?.id
  const path='parallel/'+id
  const detail=usePoll(open&&id?path:'',()=>api<Group>(path),1500,tick+version)
  function focus(next?:string){select(next);setError('');refresh(i=>i+1)}
  async function submit(action:string,body:object={}){
    setError('');setPending(true)
    try{
      const result=await api<Group>(action?path+'/'+action:'parallel',body)
      if(!action){setDraft(initial());setPreview(undefined)}
      focus(result.id)
      return true
    }catch(e){setError(errorText(e));return false}
    finally{setPending(false)}
  }
  async function decompose(fresh=false){
    setError('');plan(true)
    try{
      const {tasks,deferred,...options}=draft
      if(fresh)options.message_id=crypto.randomUUID()
      const result=await api<Plan>('parallel/plan',{...options,model:planner})
      setPreview(result)
      setDraft({...options,deferred,tasks:result.tasks})
    }catch(e){setError(errorText(e))}
    finally{plan(false)}
  }
  function edit(change:Partial<Proposal>){setDraft(d=>({...d,...change,message_id:preview?d.message_id:crypto.randomUUID()}))}
  return {planning,planner,setPlanner,preview,decompose,groups:groups.value,group:detail.value,id,draft,edit,submit,focus,pending:pending||planning,
    error:error||groups.error||detail.error}
}

export function GroupShelf({room,open}:{room:Room;open:(id:string)=>void}){
  const {groups,id,group,pending}=room
  return <>
    <section className="group-list">
      <button className="outline" disabled={pending} onClick={()=>open('')}><Plus/>新建任务组</button>
      {groups?.map(g=><button key={g.id} aria-pressed={id===g.id} disabled={pending} title={g.title} onClick={()=>open(g.id)}>
        <span className="cut grow">{g.title}</span><small>{g.watch?.state==='active'?'值守中':g.watch?.state==='attention'?'需人工':status(g.state)}</small>
      </button>)}
      {groups?.length===0&&<p className="muted">还没有并行任务。</p>}
    </section>
    {group?.quality&&<section className="group-quality">
      <h3><Layers/>本组质量</h3>
      <Metrics value={group.quality}/>
    </section>}
  </>
}

function Planner({room,busy,profiles,models}:{models?:Models;room:Room;busy:boolean;profiles?:TestProfile[]}){
  const {draft,edit,submit,planner,setPlanner,preview,planning,decompose}=room
  const [replace,setReplace]=useState(false)
  const {tasks,concurrency,test_profile,max_reworks}=draft
  const update=(i:number,change:Partial<InputTask>)=>edit({tasks:tasks.map((t,j)=>j===i?{...t,...change}:t)})
  const remove=(id:string)=>edit({tasks:tasks.filter(t=>t.id!==id)
    .map(t=>({...t,depends_on:t.depends_on.filter(d=>d!==id)}))})
  function add(){
    let n=1
    while(tasks.some(t=>t.id==='A'+n))n++
    edit({tasks:[...tasks,{id:'A'+n,text:'',depends_on:[]}]})
  }
  const valid=draft.title.trim()&&tasks.every(t=>t.text.trim())&&!profiles?.some(p=>p.name===test_profile&&!p.available)
  return <form className="planner" onSubmit={e=>{e.preventDefault();if(valid&&!busy)submit('',draft)}}>
    <h1>新建并行任务</h1>
    <p className="muted">每个 Agent 在独立工作树中编码。前置任务通过后启动下一项，合并前可逐文件核对。</p>
    <fieldset disabled={busy}>
      <label className="title-input">任务组名称
        <textarea required rows={1} aria-label="任务组名称" placeholder="输入开发目标，可自动拆解或手动分工" value={draft.title} onChange={e=>edit({title:e.target.value})}/>
      </label>
      <div className="test-options split-control">
        <ModelChoice label="规划模型" models={models} value={planner} change={value=>{setPlanner(value);edit({})}}/>
        <ModelChoice label="复核模型" models={models} value={draft.review_model} change={review_model=>edit({
          review_model,audit_model:!review_model||review_model===draft.audit_model?undefined:draft.audit_model
        })}/>
        {models&&Object.keys(models).length>1&&<ModelChoice label="交叉复核模型" disabled={!draft.review_model}
          empty={draft.review_model?'关闭':'先指定主审'}
          models={Object.fromEntries(Object.entries(models).filter(([name])=>name!==draft.review_model))}
          value={draft.audit_model} change={audit_model=>edit({audit_model})}/>}
        <button className="outline" type="button" disabled={!draft.title.trim()} onClick={()=>{
          if(tasks.some(t=>t.text.trim()))setReplace(true);else decompose()
        }}><Workflow/>{planning?'规划中…':preview?'重新拆解':'自动拆解'}</button>
      </div>
      {replace&&<div className="row notice">新方案将覆盖下方任务。
        <button type="button" onClick={()=>setReplace(false)}>保留原方案</button>
        <button type="button" onClick={()=>{setReplace(false);decompose(true)}}>确认重新拆解</button>
      </div>}
      {preview&&<details className="plan-evidence">
        <summary>由 {preview.model} 拆解 · {preview.evidence?.length||0} 段项目依据 · 仅预览，尚未启动</summary>
        {preview.evidence?.map((e,i)=><div key={i}><code>{e.path}:{e.line}  {e.name}</code><pre>{e.snippet}</pre></div>)}
      </details>}
      {tasks.map((t,i)=><div className="task-edit" key={t.id}>
        <div className="row spread">
          <b>{t.id}</b>
          <div className="test-options">
            <ModelChoice coding models={models} label={t.id+' 模型'} value={t.model} change={model=>update(i,{model})}/>
          </div>
          {tasks.length>2&&<button type="button" aria-label={'移除 '+t.id} onClick={()=>remove(t.id)}><X/></button>}
        </div>
        <textarea aria-label={t.id+' 任务'} required placeholder="说明目标、负责的文件与检查条件"
          value={t.text} onChange={e=>update(i,{text:e.target.value})}/>
        {i>0&&<div className="row prereq"><small>前置任务</small>{tasks.slice(0,i).map(p=>{
          const on=t.depends_on.includes(p.id)
          return <button key={p.id} type="button" title={p.text} aria-label={t.id+' 依赖 '+p.id} aria-pressed={on}
            onClick={()=>update(i,{depends_on:on?t.depends_on.filter(id=>id!==p.id):[...t.depends_on,p.id]})}>
            {on&&<Check/>}{p.id}
          </button>
        })}{!t.depends_on.length&&<small>可直接启动</small>}</div>}
      </div>)}
      {tasks.length<6&&<button type="button" className="more-task" onClick={add}><Plus/>添加任务</button>}
      <div className="test-options">
        <label>并发上限<select aria-label="并发上限" value={concurrency} onChange={e=>edit({concurrency:Number(e.target.value)})}>
          {[1,2,3,4].map(i=><option key={i}>{i}</option>)}
        </select></label>
        <TestSelect label="测试预设" profile={test_profile} profiles={profiles} onChange={test_profile=>edit({test_profile})}/>
        <label>组重试<select aria-label="组重试上限" value={draft.max_retries} onChange={e=>edit({max_retries:Number(e.target.value)})}>
          {[0,1,2,3,4,5,6].map(i=><option key={i} value={i}>{i?i+' 次':'关闭'}</option>)}
        </select></label>
        <label className="auto-retry" title="仅在已批准的测试执行失败后自动重开工作树。仍需审批每次编辑和测试。">
          <input type="checkbox" checked={draft.auto_retry} onChange={e=>edit({auto_retry:e.target.checked})}/>
          测试失败自动重试
        </label>
        <label className="auto-retry" title="先保存任务图，稍后手工启动或通过值守排期">
          <input type="checkbox" checked={!!draft.deferred} onChange={e=>edit({deferred:e.target.checked||undefined})}/>
          延后启动
        </label>
        <label>自动返工<select aria-label="并行返工上限" value={max_reworks} onChange={e=>edit({max_reworks:Number(e.target.value)})}>
          {[0,1,2].map(i=><option key={i} value={i}>{i?i+' 次':'关闭'}</option>)}
        </select></label>
      </div>
      <div className="row spread">
        <small>{draft.deferred?'仅保存任务图，可在值守中排期。':draft.auto_retry?'自动重试消耗组重试次数。':''}编辑、测试和回写均需审批。</small>
        <button className="primary" disabled={!valid}>{draft.deferred?'保存任务图':'启动任务组'}<ArrowRight/></button>
      </div>
    </fieldset>
  </form>
}

function GroupActions({group,busy,submit}:{group:Group;busy:boolean;submit:Room['submit']}){
  const [decision,set]=useState('')
  const {state}=group
  const cancel=active.includes(state),clean=canClean.includes(state)
  if(decision&&((decision==='cancel'&&cancel)||(decision==='discard'&&clean)))return <div className="notice">
    {decision==='cancel'?'停止后续调度和在途运行。已执行的操作会保留。':'永久清理本组的隔离目录和未回写的改动，保留运行记录。'}
    <div className="row end">
      <button disabled={busy} onClick={()=>set('')}>返回</button>
      <button disabled={busy} className="stop" onClick={()=>{submit(decision);set('')}}>
        {decision==='cancel'?'确认取消任务组':'确认清理任务组'}
      </button>
    </div>
  </div>
  return <div className="row group-actions">
    {(['paused','running'].includes(state)||group.integration?.state==='ready'||
      group.tasks.some(t=>['paused','ready'].includes(t.state)))&&<button disabled={busy}
      title="重启服务后可重新调度未完成的任务" onClick={()=>submit('resume')}><RotateCw/>{group.deferred&&group.state==='paused'?'立即启动':'恢复调度'}</button>}
    {cancel&&<button disabled={busy} onClick={()=>set('cancel')}><Square/>取消任务组</button>}
    {clean&&<button className="stop" disabled={busy} onClick={()=>set('discard')}><Trash2/>清理任务组</button>}
  </div>
}

const stateLabel=(t:Pick<Member,'state'|'verdict'>)=>t.state==='completed'&&t.verdict==='pass'?'复核通过':
  t.verdict==='changes_requested'&&t.state==='completed'?'需修改':status(t.state)
function TaskMap({tasks,busy,visit}:{tasks:Member[];busy:boolean;visit:(id:string)=>void}){
  const columns:GraphNode[][]=[]
  const byId=new Map(tasks.map(t=>[t.id,t]))
  const depth=(task:Member):number=>task.depends_on.length?
    1+Math.max(...task.depends_on.map(id=>depth(byId.get(id)!))):0
  for(const t of tasks){
    const level=depth(t)
    const nodes=columns[level]??=[]
    nodes.push({id:t.id,title:t.id+' · '+stateLabel(t),caption:t.text,state:t.state,
      open:t.run_id&&!busy?()=>visit(t.run_id!):undefined})
  }
  const edges=tasks.flatMap(t=>t.depends_on.map(from=>({from,to:t.id})))
  return <>
    {!!edges.length&&<Flowchart columns={columns} edges={edges} label="任务依赖图"/>}
    <div className="task-map">
    {tasks.map(t=><button className={'member '+t.state} key={t.id}
      aria-label={'查看任务 '+t.id} title={t.text} disabled={busy||!t.run_id} onClick={()=>visit(t.run_id!)}>
      <span className="row spread"><b>{t.id}</b><span className={'badge '+(t.verdict==='changes_requested'?'blocked':t.state)}>{stateLabel(t)}</span></span>
      <span className="task-label">{t.text}</span>
      {t.decomposed_from&&<small>拆自 {t.decomposed_from}</small>}
      <small>{t.depends_on.length?'依赖 '+t.depends_on.join(' + '):'独立启动'}</small>
      {(t.model||!!t.history?.length)&&<small>{t.model||'自动路由'} · 第 {t.attempt||1} 次</small>}
      {(t.error||t.strategy)&&<small className={t.strategy?.mode==='stop'||t.error?'bad':''}>{t.strategy?.label||t.error}</small>}
      <span className="row member-next"><span className="cut grow">
        {t.pending&&t.state==='waiting'?'审批 · '+t.pending:t.files?.join('、')||(t.run_id?'查看运行':'等待调度')}
      </span>{t.run_id&&<ChevronRight/>}</span>
    </button>)}
    </div>
  </>
}

type PanelProps={models?:Models;room:Room;profiles?:TestProfile[];offline:boolean;visit:(id:string)=>void;open:(id:string)=>void}
export function ParallelPanel({room,profiles,models,offline,visit,open}:PanelProps){
  const {group,id,groups,submit,pending,error}=room
  const busy=offline||pending
  const target=group?.integration
  const waiting=group?.tasks.filter(t=>t.state==='waiting').length||0
  return <article className="parallel-panel">
    <div className="row spread parallel-title">
      <div className="row"><Workflow/>并行编码</div>
      <div className="row compact-groups">
        <select aria-label="切换任务组" value={id||''} onChange={e=>open(e.target.value)} disabled={busy}>
          <option value="">新建任务组</option>
          {groups?.map(g=><option key={g.id} value={g.id}>{g.title}</option>)}
        </select>
      </div>
    </div>
    {error&&<p className="notice" role="alert">{error}</p>}
    {!id&&groups?<Planner room={room} models={models} profiles={profiles} busy={busy}/>:group?<>
      <div className="row spread heading">
        {group.title.length>80?<details className="group-goal">
          <summary>开发目标　{group.title.slice(0,64)}…</summary><p>{group.title}</p>
        </details>:<h1>{group.title}</h1>}<span className={'badge '+group.state}>{status(group.state)}</span>
      </div>
      <div className="row muted spec">
        <span>{group.tasks.length} 个 Agent</span><span>并发上限 {group.concurrency}</span>
        {waiting>0&&<span className="pending-note">{waiting} 项待审批</span>}
        <span title="测试失败后自动重开工作树，重试次数由全组共享">
          自动重试{group.auto_retry?'开':'关'}{group.retries_left!==undefined?' · 剩余 '+group.retries_left+' 次':''}
        </span>
        {group.review_model&&<span>复核 · {group.review_model}</span>}
        {group.audit_model&&<span>交叉复核 · {group.audit_model}</span>}
        <span>{testName(group.test_profile)}</span><code title={group.id}>{group.id.slice(0,8)}</code>
      </div>
      <Monitor key={'monitor-'+group.id} group={group} busy={busy} models={models} visit={visit} refresh={()=>room.focus(group.id)}/>
      {group.deferred&&group.state==='paused'&&<p className="muted">已保存任务图。点击“自动值守”设置开始时间，或在下方手动启动。</p>}
      <AutomationLog group={group} visit={visit}/>
      {group.planner&&<details className="plan-evidence">
        <summary>{group.planner.model} · 原始规划依据</summary>
        {group.planner.evidence?.map((e,i)=><div key={i}><code>{e.path}:{e.line}　{e.name}</code><pre>{e.snippet}</pre></div>)}
      </details>}
      <GroupTools key={'tools-'+group.id} group={group} busy={busy} models={models} submit={body=>submit('revise',body)}>
        <h3><Boxes/>任务与依赖</h3>
      </GroupTools>
      <SplitLog group={group} visit={visit}/>
      <TaskMap tasks={group.tasks} busy={busy} visit={visit}/>
      {group.tasks.map(t=><StrategyCard key={t.id} task={t} visit={visit}/>)}
      {group.tasks.filter(t=>t.can_retry).map(t=>
        <Revision key={t.run_id} task={t} group={group} models={models} busy={busy} retry={body=>submit('retry',body)}/>)}
      {group.tasks.some(t=>t.history?.length)&&<details className="attempts">
        <summary>过往尝试</summary>{group.tasks.flatMap(t=>t.history?.map((h,i)=>
          <button disabled={busy} key={h.run_id} title={h.analysis?.summary} onClick={()=>visit(h.run_id)}>
            {t.id} · 第 {i+1} 次　{stateLabel(h)}{h.analysis?.kind==='test'?' · 测试失败':''}　<code>{h.run_id.slice(0,8)}</code><ChevronRight/>
          </button>))}
      </details>}
      <Activity group={group} key={'activity-'+group.id} visit={visit}/>
      {target&&<button className="integration" aria-label="查看整合运行" disabled={busy} onClick={()=>visit(target.run_id)}>
        <GitMerge/><span className="grow">整合运行
        <small>{group.state==='discarded'?'工作树已清理，运行记录保留':target.published?'已回写原工作区':
          target.verdict==='pass'?'复核通过，可查看差异并申请回写':'查看整合、测试和复核记录'}</small></span>
        <span className={'badge '+target.state}>{stateLabel(target)}</span><ChevronRight/>
      </button>}
      {((target&&group.state!=='discarded')||group.state==='ready_to_merge')&&
        <MergeCandidates key={group.id+!!target+':'+group.revision} id={group.id} ready={group.state==='ready_to_merge'} busy={busy}
          integrate={resolutions=>submit('integrate',{resolutions})}/>}
      <GroupActions key={group.id} group={group} busy={busy} submit={submit}/>
    </>:!error&&<p className="muted">正在读取任务组…</p>}
  </article>
}
