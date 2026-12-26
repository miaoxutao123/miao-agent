import {useState} from 'react'
import {ChevronLeft,ChevronRight} from 'lucide-react'
import type {Member} from './parallel'
import type {Moment} from './monitor'
import {stamp} from './autonomy'

export function trace(tasks:Member[],id:string){
  function reach(next:(t:Member)=>string[]){
    const seen=new Set<string>()
    function walk(at:string){
      for(const key of next(tasks.find(t=>t.id===at)!)){
        if(!seen.has(key)){seen.add(key);walk(key)}
      }
    }
    walk(id)
    return seen
  }
  const parents=reach(t=>t.depends_on)
  const children=reach(t=>tasks.filter(n=>n.depends_on.includes(t.id)).map(n=>n.id))
  const through=(from:string,to:string)=>parents.has(from)&&(to===id||parents.has(to))||
    children.has(to)&&(from===id||children.has(from))
  return {parents,children,through}
}

export function NodeInfo({task:t,lineage,select,visit}:{task:Member;lineage:ReturnType<typeof trace>;
  select:(id?:string)=>void;visit:(rid:string)=>void}){
  function branch(title:string,ids:Set<string>){
    return <div className="row"><small>{title}　{ids.size}</small>
      {Array.from(ids,id=><button key={id} onClick={()=>select(id)}>{id}</button>)}</div>
  }
  return <aside className="node-info">
    <div className="row spread"><b>{t.id}　{t.model||'自动路由'}</b>
      <button onClick={()=>select()}>退出追踪</button></div>
    <p>{t.text}</p>
    {t.files.length>0&&<code>{t.files.join(' · ')}</code>}
    {branch('全部上游',lineage.parents)}
    {branch('影响下游',lineage.children)}
    {t.error&&<p className="notice">{t.error}</p>}
    {t.run_id?<button onClick={()=>visit(t.run_id!)}>进入运行 <ChevronRight/></button>:<small>尚未创建运行</small>}
  </aside>
}

const labels:Record<string,string>={isolated_change:'隔离修改',test_result:'测试结果',review:'独立复核',
  autonomy:'调整任务图',watch_approval:'自动批准',watch_revoked:'撤回授权'}
function describe(r:Moment){
  const result=r.kind==='test_result'&&typeof r.result==='number'?(' · 退出码 '+r.result):
    r.result==='pass'?' · 通过':r.result==='changes_requested'?' · 需修改':''
  return (labels[r.kind]||r.kind)+result
}

// A frozen sequence survives the rolling window advancing while the owner reads.
export function ReceiptReplay({items,visit}:{items:Moment[];visit:(id:string)=>void}){
  const [frozen,freeze]=useState<Moment[]>()
  const [index,seek]=useState(0)
  const events=frozen||items.slice().reverse()
  const i=frozen?index:events.length-1
  const row=events[i]
  function go(n:number){
    if(!frozen)freeze(events)
    seek(n)
  }
  const style=row.result==='changes_requested'||(row.kind==='test_result'&&!!row.result)?'notice':''
  return <details className="receipt-player">
    <summary>回执回放　{frozen?'已固定':'最近 '+events.length+' 条'}　<small>{row.task} · {describe(row)}</small></summary>
    <div className="row">
      <button aria-label="上一条回执" disabled={!i} onClick={()=>go(i-1)}><ChevronLeft/></button>
      <input className="grow" type="range" aria-label="按时间回放回执" min={0} max={events.length-1} value={i}
        onChange={e=>go(Number(e.target.value))}/>
      <button aria-label="下一条回执" disabled={i===events.length-1} onClick={()=>go(i+1)}><ChevronRight/></button>
      <small>{i+1} / {events.length}</small>
      {frozen&&<button onClick={()=>freeze(undefined)}>跟随最新</button>}
    </div>
    <div className="row spread">
      <span className={style}><b>{row.task}　{describe(row)}</b><small>{stamp(row.at)} · #{row.seq}</small></span>
      <button onClick={()=>visit(row.run_id)}>原运行 {row.run_id.slice(0,8)}<ChevronRight/></button>
    </div>
    <small>只读查看最近 32 条记录，不重新执行。</small>
  </details>
}
