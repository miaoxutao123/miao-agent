import {useState} from 'react'
import {Clock3,ChevronRight,RotateCw} from 'lucide-react'
import {api,errorText,Event,Models,status,time,usePoll,modelLabel} from './api'
import {Split,SplitEditor} from './split'
import type {Repair} from './adaptive'
import type {Group,Member} from './parallel'

export function ModelChoice({label,models,value,change,coding=false,empty='自动路由',disabled=false}:{
  label:string;models?:Models;value?:string;change:(model:string|undefined)=>void;coding?:boolean;empty?:string;disabled?:boolean
}){
  return <label>{label}<select aria-label={label} disabled={disabled} value={value||''} onChange={e=>change(e.target.value||undefined)}>
    <option value="">{empty}</option>
    {Object.entries(models||{}).filter(([,m])=>!coding||m.tools).map(([alias,info])=>
      <option key={alias} value={alias} title={'运行中 '+info.inflight+' / '+info.max_inflight+' · 排队 '+(info.queued||0)}>{modelLabel(alias,info)}</option>)}
    {value&&!models?.[value]&&<option value={value}>{value}</option>}
  </select></label>
}

type RevisionProps={task:Member;group:Group;models?:Models;busy:boolean;retry:(payload:object)=>void}
export function Revision({task,group,models,busy,retry}:RevisionProps){
  const [text,setText]=useState(task.text)
  const [model,setModel]=useState(task.model)
  const [deps,setDeps]=useState(task.depends_on)
  const [planner,pick]=useState<string>()
  const [preview,show]=useState<Repair>()
  const [split,setSplit]=useState<Split>()
  const [message,renew]=useState(()=>crypto.randomUUID())
  const [loading,wait]=useState(false)
  const [error,fail]=useState('')
  const [accepted,adopt]=useState(false)
  const analysis=task.analysis
  const saved=group.decomposition_previews?.find(p=>p.task===task.id&&p.run_id===task.run_id&&p.revision===group.revision)
  const stale=preview&&preview.revision!==group.revision
  async function propose(decompose=false){
    wait(true);fail('')
    try{
      const base='parallel/'+group.id
      const payload={message_id:message,task:task.id,run_id:task.run_id,model:planner}
      if(decompose)setSplit(await api<Split>(base+'/decompose',payload))
      else {show(await api<Repair>(base+'/repair',payload));adopt(false)}
      renew(crypto.randomUUID())
    }catch(e){fail(errorText(e))}
    finally{wait(false)}
  }
  return <details className="revision">
    <summary><RotateCw/>重新安排 {task.id}　<small>第 {task.attempt||1} 次未通过 · 全组剩余 {group.retries_left} 次</small></summary>
    <p>{analysis?.summary||task.error||'未通过复核'}</p>
    {analysis?.findings?.map((item,i)=><div key={i}><code>{item.path}:{item.line}</code> {item.message}</div>)}
    {!!analysis?.targets?.length&&<small>相关测试　{analysis.targets.join('、')}</small>}
    {error&&<p role="alert">{error}</p>}
    {split?<SplitEditor key={split.decomposition_id} plan={split} group={group} task={task} models={models}
      busy={busy} retry={retry} close={()=>setSplit(undefined)}/>:<>
    <div className="row test-options propose">
      <ModelChoice models={models} label="修复建议模型" value={planner} change={model=>{pick(model);renew(crypto.randomUUID())}}/>
      <button className="outline" disabled={loading||busy} onClick={()=>propose()}>
        {loading?'正在分析…':preview?'重新生成建议':'预览修复'}
      </button>
      {task.can_decompose&&<button className="outline" disabled={loading||busy} onClick={()=>propose(true)}>
        预览拆解
      </button>}
    </div>
    {task.can_decompose&&saved&&<button disabled={loading||busy} onClick={()=>setSplit(saved)}>
      继续编辑最近的拆解方案 · {saved.planner_model}
    </button>}
    {preview&&<div className="repair-plan">
      <b>修复建议 · {preview.planner_model}</b>
      <p>{preview.reason}</p><p>{preview.text}</p>
      <small>前置　{preview.depends_on.join(' + ')||'独立'}</small>
      {stale?<p className="notice">编排已更新，请重新生成建议。</p>:
        <button disabled={loading||accepted} onClick={()=>{
          setText(preview.text);setDeps(preview.depends_on);adopt(true)
        }}>{accepted?'已采用，可继续编辑':'采用建议并编辑'}</button>}
    </div>}
    <div className="task-edit">
      <div className="row test-options">
        <ModelChoice coding models={models} label="重试模型" value={model} change={setModel}/>
        {model&&model!==task.model&&<small>模型接管　{task.model||'自动路由'} → {model}</small>}
      </div>
      <textarea aria-label="修订任务" value={text} onChange={e=>setText(e.target.value)}/>
      <div className="row prereq"><small>前置任务</small>
        {group.tasks.filter(t=>t.id!==task.id&&(deps.includes(t.id)||t.verdict==='pass'&&t.state==='completed')).map(t=>
          <button key={t.id} disabled={busy} aria-pressed={deps.includes(t.id)} title={t.text}
            onClick={()=>setDeps(deps.includes(t.id)?deps.filter(d=>d!==t.id):[...deps,t.id])}>{t.id}</button>)}
      </div>
    </div>
    <div className="row spread"><small>从新工作树重试，保留此前记录。编辑和测试需要重新审批。</small>
      <button className="primary" disabled={busy||loading||!!(accepted&&stale)||!text.trim()} onClick={()=>retry({
        task:task.id,run_id:task.run_id,text,model:model||'',depends_on:deps,
        ...(accepted?{repair_id:preview!.repair_id}:{})
      })}>仅重试 {task.id}</button>
    </div>
    </>}
  </details>
}

function describe(event:Event){
  const {kind,body}=event
  switch(kind){
    case 'state':return ['waiting','paused','completed','blocked','unknown','cancelled'].includes(body)?status(body):''
    case 'plan':return body.find((step:{state:string})=>step.state==='active')?.title||''
    case 'review_vote':return body.model+' · '+(body.verdict==='pass'?'通过':'要求修改')
    case 'autonomy':return '自主编排 · '+body.from_model+' → '+body.model
    case 'restored':return '已核验回执并恢复'
    case 'review':return body.verdict==='pass'?'复核通过':'复核要求修改'
    case 'test_result':return (body.scope==='targeted'?'定向测试':'完整回归')+' · '+status(body.state)
    case 'approval':return body.allowed?(body.actor==='watch'?'值守自动批准':'已批准'):'已拒绝'
    case 'isolated_change':return '已修改 '+body.files.map((f:{path:string})=>f.path).join('、')
    case 'parallel_context':return body.previous_attempt?'读取前次失败依据':'继承 '+body.tasks.map((t:{id:string})=>t.id).join('、')
    case 'isolation':return '已准备工作树'
    case 'published':return '已回写'
    default:return ''
  }
}

export function Activity({group,visit}:{group:Group;visit:(id:string)=>void}){
  const [show,toggle]=useState(false)
  const [filter,select]=useState('')
  const [category,pick]=useState('')
  const items=[...group.tasks,...(group.decompositions||[]).map(d=>d.original)].flatMap(t=>[...(t.history||[]),t].map((r,i)=>({
    id:r.run_id,name:t.id,label:t.id+(t.attempt&&t.attempt>1?' · '+(i+1):'')
  })))
  if(group.integration)items.push({id:group.integration.run_id,name:'整合',label:'整合'})
  const sources=items.filter(t=>t.id&&(!filter||filter===t.name))
  const key=sources.map(s=>s.id+'-'+s.label).join('/')
  type Entry={kind:string;seq:number;at:number;title:string;source:typeof items[number]}
  const data=usePoll<{rows:Entry[];cursors:number[]}>(show?key:'',async previous=>{
    const parts=await Promise.all(sources.map(async (source,i)=>{
      const cursor=previous?.cursors[i]||0
      const events=await api<Event[]>('runs/'+source.id+'/events?after='+cursor)
      return {cursor:events.at(-1)?.seq||cursor,rows:events.map(e=>({kind:e.kind,seq:e.seq,at:e.at,title:describe(e),source})).filter(e=>e.title)}
    }))
    const rows=[...(previous?.rows||[]),...parts.flatMap(p=>p.rows)].sort((a,b)=>b.at-a.at||b.seq-a.seq).slice(0,300)
    return {rows,cursors:parts.map(p=>p.cursor)}
  },['running','waiting','integrating','paused'].includes(group.state)?3000:0)
  const rows=data.value?.rows.filter(e=>!category||category.split(',').includes(e.kind))
  return <section className="mission-activity">
    <button className="activity-toggle" aria-expanded={show} onClick={()=>toggle(!show)}>
      <Clock3/>任务时间线<ChevronRight/>
    </button>
    {show&&<>
      <div className="row prereq">
        {['',...new Set(items.map(s=>s.name))].map(name=><button key={name} aria-pressed={filter===name}
          onClick={()=>select(name)}>{name||'全部'}</button>)}
        <select aria-label="时间线类型" value={category} onChange={e=>pick(e.target.value)}>
          <option value="">全部事件</option><option value="approval">审批</option>
          <option value="isolated_change,published">改动</option><option value="test_result">测试</option>
          <option value="autonomy">自主编排</option><option value="review_vote,review">复核</option><option value="state,plan,restored">阶段</option>
        </select>
      </div>
      {data.error&&<p className="notice">{data.error}</p>}
      <div className="activity-log">
        {rows?.map(e=><button key={e.source.id+'-'+e.seq} onClick={()=>visit(e.source.id!)}>
          <small title={new Date(e.at*1000).toLocaleString()}>{time(e.at)}:{String(new Date(e.at*1000).getSeconds()).padStart(2,'0')}</small><b>{e.source.label}</b><span className="cut grow">{e.title}</span><ChevronRight/>
        </button>)}
        {(!key||rows&&!rows.length)&&<small>暂无记录</small>}
      </div>
    </>}
  </section>
}
