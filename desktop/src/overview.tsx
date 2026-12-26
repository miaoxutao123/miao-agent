import {useEffect,useRef,useState} from 'react'
import {Activity,ChevronRight,FolderGit2,GitFork,RotateCw,X} from 'lucide-react'
import {api,Job,Models,Session,status,Usage,usePoll} from './api'
import {Flowchart} from './flowchart'
import {layers} from './adaptive'
import {Monitor,watchState} from './monitor'
import {AutomationLog,WatchTimes,stamp} from './autonomy'
import type {Group,Member} from './parallel'
import {BudgetBar,cost} from './studio'
import {NodeInfo,ReceiptReplay,trace} from './trace'

type ActivityReport={runs:string[];local_jobs:string[];watches?:string[]}
type Props={models?:Models;jobs:Job[];pickJob:(job:Job)=>void;initial?:string;visit:(rid:string)=>void;
  open:(gid:string)=>void;close:()=>void;offline:boolean}
const present=(g:Group)=>g.watch?.state==='active'||['running','integrating','paused','waiting'].includes(g.state)
const rank=(g:Group)=>g.watch?.state==='attention'||g.state==='waiting'?0:present(g)?1:2
const counts=(g:Group)=>g.tasks.filter(t=>t.state==='completed'&&t.verdict==='pass').length+' / '+g.tasks.length
const memberState=(t:Member)=>t.verdict==='changes_requested'?'需修改':t.pending&&t.state==='waiting'?'审批 '+t.pending:
  t.state==='completed'&&t.verdict==='pass'?'复核通过':status(t.state)

export function Topology({group,visit}:{group:Group;visit:(rid:string)=>void}){
  const [focus,select]=useState<string>()
  const current=group.tasks.find(m=>m.id===focus)
  const lineage=current&&trace(group.tasks,current.id)
  const columns=layers(group.tasks,group.tasks)!
  const edges=group.tasks.flatMap(t=>t.depends_on.map(from=>({from,to:t.id,
    dim:lineage&&!lineage.through(from,t.id)})))
  for(const n of columns.flat()){
    const t=group.tasks.find(m=>m.id===n.id)!
    n.title=t.id+' · '+memberState(t)
    n.caption=(t.model||'自动路由')+' · '+(t.attempt||1)+' 次'
    if(t.verdict==='changes_requested')n.state='blocked'
    n.selected=t===current
    if(lineage)n.state+=' '+(n.selected?'chosen':lineage.parents.has(t.id)?'source':lineage.children.has(t.id)?'destination':'unrelated')
    n.open=()=>select(n.selected?undefined:t.id)
  }
  const rows=group.tasks.map(t=>({id:t.id,rid:t.run_id,label:t.text,badge:memberState(t),state:t.state,
    model:t.model,links:t.depends_on,from:t.decomposed_from}))
  const merge=group.integration
  return <>
    <div className="row spread trace-title"><b>任务依赖</b><small>选择节点追踪上下游</small></div>
    <Flowchart label="实时任务拓扑" columns={columns} edges={edges}/>
    {current&&lineage&&<NodeInfo task={current} lineage={lineage} visit={visit} select={select}/>}
    <div className="roster">{rows.map(t=><button key={t.id} disabled={!t.rid} onClick={()=>visit(t.rid!)}
      aria-label={'进入成员 '+t.id} title={t.label}>
      <b className="cut">{t.id}</b>
      <div className="grow"><div className="cut">{t.label}</div>
        <small className="cut">{t.model||'自动路由'}　{t.links.length?'前置 '+t.links.join(' + '):'独立启动'}{t.from&&' · 拆自 '+t.from}</small>
      </div>
      <span className={'badge '+(t.badge==='需修改'?'blocked':t.state)}>{t.badge}</span>{t.rid&&<ChevronRight/>}
    </button>)}
    {merge&&<button onClick={()=>visit(merge.run_id)}><GitFork/>整合运行<span className="grow"/>{status(merge.state)}<ChevronRight/></button>}
    </div>
  </>
}

function Utilization({models,usage}:{models?:Models;usage?:Usage}){
  const meters=new Map(usage?.models.map(m=>[m.model,m]))
  const names=[...new Set([...Object.keys(models||{}),...meters.keys()])]
  return <section className="utilization">
    <div className="row spread"><h3>项目累计用量</h3><small>金额按项目币种显示</small></div>
    {usage&&<div className="cost-line">
      已计费 <b>{cost(usage.spent_micros)}</b>　预留 <b>{cost(usage.reserved_micros)}</b>　
      预算 <b>{usage.budget_micros==null?'未设置':cost(usage.budget_micros)}</b>
    </div>}
    {usage&&<BudgetBar usage={usage}/>}
    {names.map(name=>{
      const m=models?.[name],u=meters.get(name)
      return <section key={name}>
        <div className="row spread"><b>{name}</b><small>{m?'并发 '+m.inflight+' / '+m.max_inflight+'　排队 '+(m.queued||0):'历史模型'}</small></div>
        {m?.via_proxy&&<small>经代理连接</small>}
        {m?.reliability&&<small>网关记录　完成 {m.reliability.completed}　失败 {m.reliability.failed}　待核对 {m.reliability.unknown}</small>}
        {m?.retry_at&&m.retry_at>Date.now()/1000?<small className="notice">上游限流 · {stamp(m.retry_at)} 后重试</small>:null}
        {m&&<progress aria-label={name+' 并发占用'} max={m.max_inflight} value={m.inflight}/>}
        {u?<><p>输入 {u.input_tokens.toLocaleString()}　输出 {u.output_tokens.toLocaleString()} Token　费用 {cost(u.cost_micros)}</p>
          <small>已完成 {u.completed} / {u.requests}　已计量 {u.metered}　未计量 {u.unmetered}　待核对 {u.unknown}</small></>:
          <small>暂无用量记录</small>}
      </section>
    })}
  </section>
}

export function Overview({models,initial,visit,open,close,offline,jobs,pickJob}:Props){
  const dialog=useRef<HTMLDialogElement>(null)
  const [tick,bump]=useState(0)
  const [selected,pick]=useState(initial)
  const [tab,switchTab]=useState('groups')
  const [filter,search]=useState('')
  const [priority,restrict]=useState(false)
  const refresh=()=>bump(n=>n+1)
  useEffect(()=>{dialog.current?.showModal()},[])
  const list=usePoll('parallel',()=>api<Group[]>('parallel'),2400,tick)
  const activity=usePoll('activity',()=>api<ActivityReport>('activity'),5000,tick)
  const usage=usePoll('usage',()=>api<Usage>('usage'),8000,tick)
  const sessions=usePoll('sessions',()=>api<Session[]>('sessions?limit=50&offset=0'),3500,tick)
  const groups=(list.value||[]).slice().sort((a,b)=>rank(a)-rank(b))
  const term=filter.trim().toLowerCase()
  const matches=(value:string)=>value.toLowerCase().includes(term)
  const filtered=groups.filter(g=>(!priority||rank(g)<2)&&matches([g.title,g.id,...g.tasks.flatMap(t=>[t.id,t.text,t.model])].join(' ')))
  const id=filtered.find(g=>g.id===selected)?.id||filtered[0]?.id
  useEffect(()=>{if(id&&!selected)pick(id)},[id,selected])
  const path='parallel/'+id
  const detail=usePoll(id&&tab==='groups'?path:'',()=>api<Group>(path),1800,tick)
  const g=detail.value
  const active=activity.value
  const recent=sessions.value||[]
  const extra=active?.runs.filter(rid=>!recent.some(r=>r.run_id===rid))||[]
  const pending=recent.filter(s=>['waiting','unknown','paused'].includes(s.state)).length
  const total=usage.value?.models.reduce((n,m)=>n+m.input_tokens+m.output_tokens,0)
  const problem=list.error||activity.error||usage.error||detail.error||sessions.error
  function change(next:string){search('');switchTab(next)}
  return <dialog ref={dialog} className="overview" aria-label="运行监控" onCancel={close}>
    <div className="row spread">
      <h3><Activity/>运行监控</h3>
      <div className="row"><small>自动刷新</small>
        <button aria-label="刷新运行监控" onClick={refresh}><RotateCw/></button>
        <button aria-label="关闭运行监控" onClick={close}><X/></button>
      </div>
    </div>
    <div className="overview-tabs">
      <button aria-pressed={tab==='groups'} onClick={()=>change('groups')}>
        <b>任务组　{list.value?groups.filter(present).length:'—'} 活动</b>
        <small>{active?.watches?.length||0} 组值守 · {groups.filter(g=>g.watch?.state==='attention').length} 组转人工</small>
      </button>
      <button aria-pressed={tab==='runs'} onClick={()=>change('runs')}>
        <b>运行　{active?.runs.length??'—'} 在途</b>
        <small>{pending} 个会话待处理 · {active?.local_jobs.length??'—'} 项本机作业</small>
      </button>
      <button aria-pressed={tab==='models'} onClick={()=>change('models')}>
        <b>用量　{total?.toLocaleString()??'—'} Token</b>
        <small>项目累计 · {usage.value?'已计费 '+cost(usage.value.spent_micros):'读取中'}</small>
      </button>
    </div>
    {problem&&<p role="alert" className="notice">{problem}</p>}
    {tab==='models'?<Utilization models={models} usage={usage.value}/>:<>
      <div className="overview-filter row">
        <input className="grow" aria-label="筛选监控" value={filter} onChange={e=>search(e.target.value)}
          placeholder={tab==='groups'?'最近 50 组 · 按目标、成员或模型筛选':'最近 50 个会话及活动任务 · 搜索目标或编号'}/>
        {tab==='groups'&&<button aria-pressed={priority} onClick={()=>restrict(!priority)}>仅活动与转人工</button>}
      </div>
      {tab==='groups'?<div className="overview-main">
        <div className="overview-groups">
          {filtered.map(item=><button key={item.id} title={item.title} aria-pressed={id===item.id} onClick={()=>pick(item.id)}>
            <div className="cut">{item.title}</div>
            <small>{status(item.state)} · {counts(item)} 通过</small>
            {item.watch?.id&&<small className={item.watch.state==='attention'?'bad':''}>{watchState(item.watch)} · {item.watch.used} / {item.watch.max_approvals}</small>}
          </button>)}
          {list.value&&!filtered.length&&<small>没有匹配的任务组。</small>}
        </div>
        {g&&<section className="overview-detail" key={g.id}>
          <div className="row spread">
            <div className="grow"><h3 className="cut">{g.title}</h3>
              <small>{status(g.state)}　版本 {g.revision} · {g.id.slice(0,8)}　并发上限 {g.concurrency}</small>
            </div>
            <button className="outline" onClick={()=>open(g.id)}><FolderGit2/>进入任务组</button>
          </div>
          <Monitor group={g} busy={offline} visit={visit} models={models} refresh={refresh}/>
          {g.watch?.id&&<WatchTimes watch={g.watch}/>}
          {!!g.watch?.receipts?.length&&<ReceiptReplay key={g.watch.id} items={g.watch.receipts} visit={visit}/>}
          <Topology group={g} visit={visit}/>
          <AutomationLog group={g} visit={visit} expanded/>
        </section>}
      </div>:<div className="roster overview-runs">
        {active?.local_jobs.map(jid=>{
          const job=jobs.find(j=>j.job_id===jid)
          return matches(jid+' '+job?.profile)&&<button key={jid} disabled={!job} onClick={()=>job&&pickJob(job)}>
            本机作业　{job?.profile}　<code>{jid.slice(0,10)}</code><ChevronRight/>
          </button>
        })}
        {extra.filter(matches).map(rid=><button key={rid} onClick={()=>visit(rid)}>在途运行　{rid.slice(0,12)}<ChevronRight/></button>)}
        {recent.filter(s=>matches(s.title+' '+s.session+' '+s.run_id)).map(s=><button key={s.run_id} onClick={()=>visit(s.run_id)}>
          <span className="grow cut">{s.title}</span>
          <small>{s.run_id.slice(0,8)}</small><span className={'badge '+s.state}>{status(s.state)}</span><ChevronRight/>
        </button>)}
        {!recent.length&&!extra.length&&!active?.local_jobs.length&&<small>暂无运行。</small>}
      </div>}
    </>}
  </dialog>
}
