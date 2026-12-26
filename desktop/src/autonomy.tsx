import {ChevronRight,GitFork} from 'lucide-react'
import type {Group} from './parallel'
import type {Models} from './api'
import type {Watch} from './monitor'
import {ModelChoice} from './mission'

export type Autonomy={planner:string;decompose:boolean;rewire:boolean;takeover?:string}
export type Verification={revision:number;task:string;status:'pending'|'verified'|'unresolved'|'contradicted';reason:string;
  test:string;inputs:{task:string;path:string;symbol:string}[];checked:string[];expected:string[]}
const stateNames={pending:'核验中',verified:'已核验',unresolved:'证据不足',contradicted:'与证据不符'}

function Proof({proof:p}:{proof?:Verification}){
  if(!p)return null
  return <div className={'cause-proof '+p.status}>
    <b>根因{stateNames[p.status]} {p.checked.length}/{p.expected.length}</b>
    <small>{p.test}</small>
    {p.inputs.map(x=><code key={x.task+x.path+x.symbol}>{x.task} → {x.path} · {x.symbol}</code>)}
    {p.reason}
    {p.checked.length>0&&<small>通过全量测试与复核　{p.checked.join('、')}</small>}
  </div>
}
const duration=(s:number)=>Math.floor(s/3600)+'时 '+Math.floor(s%3600/60)+'分 '+s%60+'秒'
export type Automation={kind:'retry'|'decompose';task:string;run_id:string;revision:number;reason:string;
  planner:string;from_model:string;model:string;before:string[];depends_on:string[];children:string[];
  watch_id:string;job_id:string;at:number}
export const stamp=(time?:number|null)=>time?new Date(time*1000).toLocaleString('zh-CN'):'—'
const parents=(links:string[])=>links.join(' + ')||'独立启动'
export function WatchTimes({watch:w}:{watch:Watch}){
  const a=w.autonomy
  const start=w.next_start_at||w.started_at
  return <div className="watch-times">
    <small>有效期　{stamp(start)} 至 {stamp(w.expires_at)}</small>
    {w.elapsed_seconds!=null&&<small>已用 {duration(w.elapsed_seconds)}{w.idle_seconds!=null&&' · 无新进展 '+duration(w.idle_seconds)}</small>}
    {w.last_progress_at&&<small>上次进展　{stamp(w.last_progress_at)}</small>}
    {w.state==='active'&&w.next_check_at&&<small>下次检查　{stamp(w.next_check_at)}</small>}
    {!!w.idle_minutes&&<small>{w.idle_minutes} 分钟无进展转人工{w.idle_until&&w.state==='active'?' · '+stamp(w.idle_until):''}</small>}
    {a&&<small>自主编排 · {a.planner} {a.decompose&&' · 拆解'}{a.rewire&&' · 调整前置'}{a.takeover&&' · 接管 '+a.takeover}</small>}
  </div>
}

export function AutomationLog({group,visit,expanded=false}:{group:Group;visit:(id:string)=>void;expanded?:boolean}){
  const rows=group.automations
  if(!rows?.length)return null
  function decisions(task:string){
    const original=group.decompositions?.find(x=>x.original.id===task)?.original
    return original&&[...(original.history||[]),original].map(t=>t.strategy?.label).filter(Boolean).join(' → ')
  }
  return <details className="automation-log" open={expanded}>
    <summary>自主编排记录　{rows.length}</summary>
    {rows.slice().sort((a,b)=>b.revision-a.revision).map(a=><button key={a.revision} onClick={()=>visit(a.run_id)}>
      <GitFork/>
      <div className="grow">
        <b>{a.task} · {a.kind==='decompose'?'自动拆解':'自动重试'}　{a.from_model} → {a.model}</b>
        <small>前置　{parents(a.before)} → {parents(a.depends_on)}{a.children.length?'　子任务 '+a.children.join('、'):''}</small>
        {decisions(a.task)&&<small>{decisions(a.task)}</small>}
        <p>调整理由　{a.reason}</p>
        <Proof proof={group.verifications?.find(v=>v.revision===a.revision&&v.task===a.task)}/>
        <small>版本 {a.revision} · 规划 {a.planner==='scheduler'?'调度器':a.planner} · {stamp(a.at)} · 任务回执 {a.job_id.slice(0,8)}</small>
      </div>
      <ChevronRight/>
    </button>)}
  </details>
}

export function autonomyAllowed(group:Group){
  return group.auto_retry&&(group.max_retries||0)>=3&&(group.retries_left||0)>0&&group.tasks.every(t=>t.model)
}
type FormProps={group:Group;models?:Models;value?:Autonomy;change:(a?:Autonomy)=>void;
  idle:string;limit:(v:string)=>void;start:string;when:(v:string)=>void}
export function WatchOptions({group,models,value,change,idle,limit,start,when}:FormProps){
  const ready=autonomyAllowed(group)
  return <details className="watch-options">
    <summary>排期与自主编排　<small>{start?start.replace('T',' '):'立即'}{+idle>0?' · '+idle+' 分钟无进展转人工':''}{value?' · 自主编排':''}</small></summary>
    <div className="test-options">
      <label>开始时间<input type="datetime-local" value={start} onChange={e=>when(e.target.value)}/></label>
      <label>无进展转人工（分钟）<input type="number" min={0} max={1440} value={idle} onChange={e=>limit(e.target.value)}/></label>
    </div>
    <small>按本机时间，限未来 24 小时。留空立即开始，0 分钟关闭无进展检查。</small>
    {!group.deferred&&start&&<p className="notice">排期不会暂停正在执行的任务，也不会延长已有审批的有效期。长排期建议用“延后启动”建组。</p>}
    <label className="consent"><input aria-label="授权自主编排" type="checkbox" disabled={!ready} checked={!!value}
      onChange={e=>change(e.target.checked?{planner:'',decompose:false,rewire:false}:undefined)}/>授权自主编排</label>
    {!ready&&<small>需开启失败自动重试、初始额度至少 3 次且有余量，并为每位成员指定编码模型。</small>}
    {value&&<>
      <div className="test-options">
        <ModelChoice label="自主规划模型" models={models} empty="请选择" value={value.planner}
          change={m=>change({...value,planner:m||''})}/>
        <ModelChoice label="接管模型" models={models} coding empty="不切换" value={value.takeover}
          change={takeover=>change({...value,takeover})}/>
        <label><input type="checkbox" checked={value.decompose} onChange={e=>change({...value,decompose:e.target.checked})}/>允许拆解失败成员</label>
        <label><input type="checkbox" checked={value.rewire} onChange={e=>change({...value,rewire:e.target.checked})}/>允许调整前置</label>
      </div>
      <small>指定规划模型并至少授权一项。自动重排会使用组重试额度、产生模型用量，仍受值守文件范围限制。</small>
    </>}
  </details>
}
