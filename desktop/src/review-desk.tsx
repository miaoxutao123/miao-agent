import {ReactNode,useEffect,useRef,useState} from 'react'
import {createPortal} from 'react-dom'
import {CircleCheck,FlaskConical,GitPullRequestArrow,ShieldCheck,X} from 'lucide-react'
import {api,Agent,Event,Judge,Run,status,time,Usage,usePoll} from './api'
import {BudgetBar,cost} from './studio'
import {codingRecovery,modelRole,SourceEvidence} from './run-activity'
import {Flowchart} from './flowchart'
import {Topology} from './overview'
import type {Group} from './parallel'
import './review-desk.css'

const factors:Record<string,string>={engineering:'工程步骤',multi_file:'多文件',interface:'调用或接口',
  mapping:'字段或参数对应',units:'单位换算',boundary:'分支或边界',arithmetic:'数值计算',evidence:'证据冲突',first_vote:'首审未通过'}
const vote={allow:'建议通过',manual:'需确认',unavailable:'复核不可用'}

export function pendingDecision(run:Run){
  const op=run.pending
  if(run.state!=='waiting'||!op)return
  return run.auto?.history.findLast(e=>!e.allowed&&e.operation_id===op.id&&e.fingerprint===op.fingerprint)
}

// Render judgments as read-only receipts. The current operation remains the only approval target.
export function JudgeEvidence({judge,reason}:{judge:Judge;reason:string}){
  const {review,routing,prediction}=judge
  return <div className="judge-receipt">
    <b title={judge.request_id}>{judge.model} · {vote[review?'allow':judge.verdict]}</b>
    {judge.intent&&judge.risk&&<div>
      {{match:'符合任务',other:'与任务无关',unclear:'意图待核对'}[judge.intent]} ·
      {{low:'低风险',high:'高风险',unclear:'风险待核对'}[judge.risk]}
    </div>}
    {routing&&<div className="desk-route">
      <b>{{risk:'按风险分流',always:'逐次复核',local:'仅本机'}[routing.policy]} → {{manual:'人工确认',strong:'强模型复核',local:'本机核对'}[routing.target]}</b>
      {routing.factors.length>0&&<small>{routing.factors.map(k=>factors[k]||k).join(' · ')}</small>}
    </div>}
    {prediction&&<div title={prediction.request_id}>本机独立预测 · {prediction.agrees?'一致':'未确认一致'}
      {prediction.basis==='integer_equivalence'?'（整数等价）':''}</div>}
    {!!judge.signals?.length&&<div className="signal">风险信号 · {judge.signals.join('、')}</div>}
    {judge.model_reason&&<div>模型原判断 · {judge.model_reason}</div>}
    {judge.reason!==reason&&<div>{judge.reason}</div>}
    {judge.checks?.map((check,i)=><div key={i} className={'assertion '+(check.passed?'pass':'fail')}>
      <div className="row">{check.passed?<CircleCheck/>:<FlaskConical/>}
        <b>{check.kind} · {check.passed?'通过':check.count?'未通过':'无法核验'} · {check.count} 例</b></div>
      <code>{check.path}</code>
      {check.example&&<dl aria-label="行为反例">
        <dt>输入</dt><dd>{check.example.input}</dd>
        <dt>预期</dt><dd>{check.example.expected}</dd>
        <dt>实际</dt><dd>{check.example.actual}</dd>
      </dl>}
    </div>)}
    {review&&<div className="review-vote">
      <b title={review.request_id}>强模型复核 · {review.model} · {vote[review.verdict]}</b>
      {!judge.reason.includes(review.reason)&&<div>{review.reason}</div>}
    </div>}
  </div>
}

function ModelLedger({events}:{events:Event[]}){
  const rows=new Map<string,{roles:Set<string>;tokens:number;calls:number;missing:number}>()
  for(const {kind,body} of events){
    if(kind!=='model'&&kind!=='team_model')continue
    const row=rows.get(body.model)||{roles:new Set<string>(),tokens:0,calls:0,missing:0}
    row.roles.add(modelRole(body))
    row.calls++
    const usage=body.usage
    const input=usage?.input_tokens??usage?.prompt_tokens, output=usage?.output_tokens??usage?.completion_tokens
    const tokens=usage?.total_tokens??(input!=null&&output!=null?input+output:null)
    if(tokens==null)row.missing++
    else row.tokens+=tokens
    rows.set(body.model,row)
  }
  if(!rows.size)return null
  return <section>
    <h3>本轮模型协作</h3>
    {[...rows].map(([name,row])=><div key={name} className="ledger-model">
      <b>{name}</b><small>{[...row.roles].join(' · ')}</small>
      <div>{row.calls} 次{row.missing<row.calls?' · '+row.tokens.toLocaleString()+' Token':''}
        {!!row.missing&&' · '+row.missing+' 次未计量'}</div>
    </div>)}
  </section>
}

function ProjectBudget(){
  const {value,error}=usePoll('usage',()=>api<Usage>('usage'),6000)
  return <section>
    <h3>项目累计预算</h3>
    {error&&<small>{error}</small>}
    {value&&<>
      <b>{cost(value.spent_micros)} 已计费</b> · 预留 {cost(value.reserved_micros)}
      <BudgetBar usage={value}/>
      <small>上限 {value.budget_micros===null?'未设置':cost(value.budget_micros)} · 按项目币种</small>
      {value.models.length>0&&<details className="desk-cost"><summary>各模型结算占比</summary>
        {value.models.toSorted((a,b)=>(b.cost_micros??-1)-(a.cost_micros??-1)).map(m=>{
          const share=m.cost_micros!=null&&value.spent_micros>0?m.cost_micros/value.spent_micros:null
          return <div key={m.model}>
            <b>{m.model}</b>
            <div>{cost(m.cost_micros)}{share!=null&&' · '+(share*100).toFixed(1)+'%'}　{m.requests} 次</div>
            {share!=null&&<div className="budget-track"><i style={{width:100*share+'%'}}/></div>}
          </div>
        })}
      </details>}
    </>}
  </section>
}

function TeamMap({events,run}:{events:Event[];run:Run}){
  const [focus,select]=useState('')
  const members=new Map<string,Agent>()
  let planner='',final=''
  for(const {kind,body} of events){
    if(kind==='team_plan')for(const a of body.tasks)members.set(a.agent,{...a,state:'queued'})
    if(kind==='team_agent')members.set(body.agent,body)
    if(kind==='team_model'&&body.agent==='planner')planner=body.model
    if(kind==='model')final=body.model
  }
  if(!members.size)return null
  const current=members.get(focus)
  const workers=[...members.values()].map(a=>({id:'member-'+a.agent,title:a.agent+' · '+status(a.state),
    caption:a.model||a.task,state:a.state,selected:focus===a.agent,open:()=>select(focus===a.agent?'':a.agent)}))
  const edges=workers.flatMap(a=>[{from:'plan',to:a.id},{from:a.id,to:'finish'}])
  return <section className="team-map">
    <h3>实时协作 · {workers.filter(a=>a.state==='completed').length}/{workers.length} 名成员完成</h3>
    <Flowchart label="团队执行拓扑" edges={edges} columns={[
      [{id:'plan',title:'任务规划',state:'completed',caption:planner||'已拆分'}],workers,
      [{id:'finish',title:'汇总答复',state:run.state,caption:final||(run.state==='delegating'?'等待成员':status(run.state))}]]}/>
    {current?<p><b>{current.agent}</b>　{current.task}{current.error&&' · '+current.error}</p>:<small>选择成员查看任务</small>}
  </section>
}

function GroupMap({id,visit}:{id:string;visit:(rid:string)=>void}){
  const path='parallel/'+id
  const {value,error}=usePoll(path,()=>api<Group>(path),1500)
  return <section className="group-map">
    {error&&<div className="notice">{error}</div>}
    {value&&<Topology group={value} visit={visit}/>}
  </section>
}

type Props={run:Run;events:Event[];approval:ReactNode;error?:string;visit:(rid:string)=>void}
function Desk({run,events,approval,error,visit,close}:Props&{close:()=>void}){
  const ref=useRef<HTMLDialogElement>(null)
  const current=pendingDecision(run)
  const history=run.auto?.history.filter(entry=>entry!==current).reverse()||[]
  const checks=history.flatMap(entry=>entry.judge?.checks||[])
  const [issuesOnly,filter]=useState(false)
  const [inspecting,inspect]=useState('')
  const operation=run.pending&&run.pending.id+':'+run.pending.fingerprint
  const selected=history.filter(entry=>!issuesOnly||!entry.allowed)
  const recoveries=events.filter(event=>event.kind==='coding_recovery').reverse()
  useEffect(()=>ref.current?.showModal(),[])
  return <dialog ref={ref} aria-label="审查工作台" className="review-desk" onClose={close}>
    <div className="desk-top row">
      <h3><ShieldCheck/>审查工作台</h3>
      <span className="cut grow" title={run.text}>{run.text}</span>
      <small>{status(run.state)} · {run.id.slice(0,8)}</small>
      <button onClick={()=>ref.current?.close()} aria-label="关闭审查工作台"><X/></button>
    </div>
    <div className="desk-layout">
      <div className="desk-body">
        {error&&<div className="notice" role="alert">{error}</div>}
        {run.pending&&operation&&run.state==='waiting'&&<div className="desk-current" key={operation}>
          <div className="row spread">
            <div>
              <b>当前待审 · {run.pending.body.name}</b>
              <small title={run.pending.fingerprint}>指纹 {run.pending.fingerprint.slice(0,12)}</small>
            </div>
            <button className="outline" aria-expanded={inspecting===operation}
              onClick={()=>inspect(inspecting===operation?'':operation)}>{inspecting===operation?'收起操作':'核对本次操作'}</button>
          </div>
          {inspecting===operation?approval:<>
            <div>{current?.reason||'先核对本次操作的目标、参数和指纹。'}</div>
            {current?.judge&&<JudgeEvidence judge={current.judge} reason={current.reason}/>}
          </>}
        </div>}
        {run.mode==='team'&&<TeamMap run={run} events={events}/>}
        {run.parallel&&<GroupMap id={run.parallel.id} visit={id=>{close();visit(id)}}/>}
        <SourceEvidence events={events}/>
        {!!recoveries.length&&<section className="recovery-list" aria-label="编码恢复">
          <h3>编码恢复 · {recoveries.length} 条</h3>
          {recoveries.map(({seq,at,body})=><details key={seq} open={seq===recoveries[0].seq}>
            <summary>{codingRecovery(body)}</summary>
            <div>{body.reason}</div>
            <small>{time(at)}{body.sha256&&<>　版本 <code title={body.sha256}>{body.sha256.slice(0,12)}</code></>}</small>
          </details>)}
        </section>}
        {run.review&&<section>
          <h3>交付复核 · {run.review.verdict==='pass'?'通过':'需修改'}</h3>
          {run.review.votes?.map(v=><details key={v.model}>
            <summary>{v.model} · {v.verdict==='pass'?'通过':'需修改'}</summary>
            <p>{v.summary}</p>
          </details>)}
          {!run.review.votes?.length&&<p>{run.review.summary}</p>}
        </section>}
        <div className="row spread desk-filter">
          <h3>历史审批 · {selected.length}</h3>
          {history.length>0&&<button aria-pressed={issuesOnly} onClick={()=>filter(!issuesOnly)}>仅看转人工</button>}
        </div>
        {checks.length>0&&<small>行为断言 {checks.length} 组 · {checks.filter(c=>!c.passed).length} 组未通过</small>}
        {!selected.length&&<p className="muted">{issuesOnly?'没有转人工记录。':'本轮暂无历史审批。'}</p>}
        {selected.map(e=><details className="desk-entry" key={e.operation_id} open={!!e.judge&&(!e.allowed||!!e.judge.review)}>
          <summary><span className={e.allowed?'ok':'attention'}>{e.allowed?'代批':'转人工'}</span>
            <b>{e.paths.join('、')||e.name}</b><small>{time(e.at)}</small></summary>
          <div>{e.reason}</div>
          {e.judge&&<JudgeEvidence judge={e.judge} reason={e.reason}/>}
          <small>操作 {e.operation_id.slice(0,12)} · 指纹 {e.fingerprint.slice(0,12)}</small>
        </details>)}
      </div>
      <div className="desk-side">
        {!!run.plan?.length&&<section>
          <h3>任务步骤 · {run.plan.filter(s=>s.state==='completed').length}/{run.plan.length}</h3>
          <ol aria-label="执行步骤">{run.plan.map(step=><li key={step.id} className={step.state}>
            <b>{step.title}</b><div>{status(step.state)}</div>
            {step.summary&&<small>{step.summary}</small>}</li>)}</ol>
        </section>}
        <ModelLedger events={events}/>
        <ProjectBudget/>
      </div>
    </div>
  </dialog>
}

export function ReviewDesk(props:Props){
  const [open,toggle]=useState(false)
  return <>
    <button aria-label="审查工作台" title="审查工作台" aria-haspopup="dialog" onClick={()=>toggle(true)}>
      <GitPullRequestArrow/>
    </button>
    {open&&createPortal(<Desk {...props} close={()=>toggle(false)}/>,document.body)}
  </>
}
