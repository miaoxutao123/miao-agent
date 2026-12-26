import {useEffect,useRef,useState} from 'react'
import {ChevronRight,Eye,LockKeyhole,ShieldCheck,Square,X} from 'lucide-react'
import {api,errorText,Models,status} from './api'
import {Autonomy,autonomyAllowed,stamp,WatchTimes,WatchOptions} from './autonomy'
import type {Group,Member} from './parallel'

export type Cause={key:string;category:string;label:string;evidence:string}
export type Strategy={mode:'correct'|'trace'|'stop';streak:number;label:string;reason:string;cause:Cause;run_id:string}
type Receipt={at:number;task:string;run_id:string;operation_id:string;name:string;paths:string[]}
export type Moment={seq:number;at:number;task:string;run_id:string;kind:string;result?:string|number|null}
export type Watch={elapsed_seconds?:number;idle_seconds?:number;receipts?:Moment[];autonomy?:Autonomy|null;last_progress_at?:number;idle_minutes?:number;idle_until?:number|null;
  next_check_at?:number|null;next_start_at?:number|null;state:keyof typeof modes;id?:string;reason?:string;pinned?:boolean;paths?:string[];test_profile?:string;
  started_at?:number;expires_at?:number;max_approvals?:number;used?:number;history?:Receipt[]}
const modes={off:'未开启',active:'值守中',attention:'等待人工',expired:'已到期',finished:'值守结束',stopped:'已停止'}
export const watchState=(w:Watch)=>w.state==='active'&&(w.next_start_at||w.started_at||0)>Date.now()/1000?'已排期':modes[w.state]
type Props={group:Group;models?:Models;busy:boolean;visit:(id:string)=>void;refresh:()=>void}
export function Monitor({group,busy,visit,refresh,models}:Props){
  const [open,toggle]=useState(false)
  const watch=group.watch
  const total=group.tasks.length
  const ok=group.tasks.filter(t=>t.state==='completed'&&t.verdict==='pass').length
  const pending=group.tasks.find(t=>t.state==='waiting'&&t.run_id)
  const active=group.tasks.filter(t=>['inferring','running','ready'].includes(t.state)).length
  if(!watch)return null
  return <section className="monitor">
    <div className="row spread">
      <div className="row rollup">
        <b>{ok} / {total} 已通过</b>
        {active>0&&<small>{active} 项执行中</small>}
        {pending&&<button disabled={busy} onClick={()=>visit(pending.run_id!)}>{pending.id} 待审批<ChevronRight/></button>}
      </div>
      <button className={'watch-button '+watch.state} aria-label="自动值守" onClick={()=>toggle(true)}>
        <Eye/>{watch.state==='off'?'自动值守':watchState(watch)}
        {watch.id&&<small>{watch.used} / {watch.max_approvals}</small>}<ChevronRight/>
      </button>
    </div>
    <div className="phase-strip">{group.tasks.map(t=><span key={t.id} title={t.id+' · '+status(t.state)}
      className={t.verdict==='changes_requested'?'blocked':t.state}/>)}</div>
    {watch.state==='attention'&&<p className="notice">{watch.reason}</p>}
    {watch.state==='active'&&<small>{watch.next_start_at?'计划开始 '+stamp(watch.next_start_at):'有效至 '+stamp(watch.expires_at)}
      {watch.autonomy&&' · 自主编排'}{watch.idle_until&&' · 无进展截止 '+stamp(watch.idle_until)}</small>}
    {open&&<WatchDialog group={group} models={models} watch={watch} close={()=>toggle(false)} busy={busy} visit={id=>{toggle(false);visit(id)}} refresh={refresh}/>}
  </section>
}

function WatchDialog({group,watch,close,busy,refresh,visit,models}:Props&{watch:Watch;close:()=>void}){
  const ref=useRef<HTMLDialogElement>(null)
  const [config,setConfig]=useState(watch.state==='off')
  const [version,capture]=useState(group.revision)
  const [agreed,agree]=useState(false)
  const [minutes,duration]=useState('60')
  const [budget,limit]=useState('12')
  const [files,edit]=useState('')
  const [working,wait]=useState(false)
  const [startAt,schedule]=useState('')
  const [idle,idleLimit]=useState('0')
  const [autonomy,grant]=useState<Autonomy>()
  const startTime=Math.floor(new Date(startAt).getTime()/1000)
  const wrongTime=()=>startAt&&(startTime<Math.floor(Date.now()/1000)||startTime>Date.now()/1000+86400)
  const invalidGrant=!!autonomy&&(!autonomyAllowed(group)||!autonomy.planner||!models?.[autonomy.planner]||
    !autonomy.decompose&&!autonomy.rewire&&!autonomy.takeover||!!autonomy.takeover&&!models?.[autonomy.takeover]?.tools)
  const [failure,fail]=useState('')
  const [stop,confirm]=useState<string>()
  const [receipt,update]=useState<Watch>()
  const current=receipt||watch
  const running=current.state==='active'
  const eligible=!running&&(group.deferred&&group.state==='paused'||['running','waiting'].includes(group.state))
  const editing=eligible&&config
  const stale=version!==group.revision
  const locked=working||busy
  const paths=[...new Set(files.split(/\r?\n/).map(p=>p.trim()).filter(Boolean))]
  const invalid=paths.length>32||paths.some(p=>/[*?:\\]/.test(p)||/^\//.test(p)||p.split('/').some(part=>['.','..',''].includes(part)))
  const endpoint='parallel/'+group.id+'/watch'
  useEffect(()=>{ref.current?.showModal()},[])
  useEffect(()=>{update(undefined)},[watch])
  async function send(start:boolean){
    if(start&&wrongTime()){fail('开始时间需在当前时间至未来 24 小时之间。');return}
    wait(true);fail('')
    try{
      const value=await api<Watch>(endpoint,start?{action:'start',revision:version,paths,
        test_profile:group.test_profile,minutes:+minutes,max_approvals:+budget,autonomy,
        ...(startAt?{start_at:startTime}:{}),...(+idle?{idle_minutes:+idle}:{})}:{action:'stop',id:stop})
      update(value);setConfig(false);agree(false);confirm(undefined);edit('');schedule('');idleLimit('0');grant(undefined)
    }catch(e){fail(errorText(e))}
    finally{wait(false);refresh()}
  }
  return <dialog ref={ref} className="watch-dialog" aria-label="自动值守" onCancel={e=>{if(working)e.preventDefault();else close()}}>
    <div className="row spread">
      <h3><ShieldCheck/>自动值守　<small>{watchState(current)}</small></h3>
      <button aria-label="关闭值守" disabled={working} onClick={close}><X/></button>
    </div>
    <p className="muted cut" title={group.title}>{group.title}</p>
    {failure&&<p className="notice" role="alert">{failure}</p>}
    {editing?<form onSubmit={e=>{e.preventDefault();if(!invalidGrant&&!invalid&&agreed&&paths.length&&!locked&&!stale)send(true)}}>
      <label>允许修改的已有文件 · {paths.length} / 32
        <textarea aria-label="值守文件" placeholder={'每行一个精确相对路径，例如\nsrc/price.py\nsrc/order.py'}
          value={files} required spellCheck={false} onChange={e=>{edit(e.target.value);agree(false)}}/>
      </label>
      {invalid&&<p role="alert" className="notice">最多 32 个已有文件。请使用 / 分隔路径，不支持目录或通配符。</p>}
      <div className="row test-options">
        <label>时长（分钟）<input aria-label="值守时长" value={minutes} required type="number" min={1} max={1440}
          onChange={e=>{duration(e.target.value);agree(false)}}/></label>
        <label>审批次数上限<input aria-label="值守额度" value={budget} required type="number" min={1} max={100}
          onChange={e=>{limit(e.target.value);agree(false)}}/></label>
      </div>
      <WatchOptions group={group} models={models} value={autonomy} idle={idle} start={startAt}
        when={v=>{schedule(v);agree(false);fail('')}} limit={v=>{idleLimit(v);agree(false)}} change={v=>{grant(v);agree(false)}}/>
      {autonomy&&<small>已选　规划 {autonomy.planner||'待选择'}{autonomy.decompose&&' · 拆解'}{autonomy.rewire&&' · 调整前置'}{autonomy.takeover&&' · 接管 '+autonomy.takeover}</small>}
      <p>本组可在上述范围内自动批准隔离编辑和 <code>{group.test_profile}</code> 测试。越界操作转人工处理。不会自动整合或回写。</p>
      <label className="consent"><input type="checkbox" checked={agreed} onChange={e=>agree(e.target.checked)}/>
        我信任此项目，并同意在本机运行测试，执行模型修改的代码。
      </label>
      {stale&&<p className="notice">任务组已变化。请关闭后重新核对任务与授权范围。</p>}
      <div className="row end">
        <button type="button" onClick={()=>current.id?setConfig(false):close()} disabled={working}>取消</button>
        <button className="primary" disabled={stale||locked||!agreed||!paths.length||invalid||invalidGrant}><LockKeyhole/>确认开启值守</button>
      </div>
    </form>:<>
      {current.id?<div className="watch-window">
        <div className="row spread"><b>自动批准 {current.used} / {current.max_approvals} 次</b>
          <code>{current.test_profile}</code></div>
        <WatchTimes watch={current}/>
        {current.pinned&&<p>已锁定授权文件的目标内容摘要。</p>}
        {current.reason&&<p>{current.reason}</p>}
        <details><summary>授权范围 · {current.paths?.length} 个文件</summary><pre>{current.paths?.join('\n')}</pre></details>
      </div>:<p className="muted">运行中或等待审批的任务组可设置自动值守。</p>}
      {running&&stop===current.id?<div className="notice">
        停止后只取消后续自动审批，已派发的任务会继续。
        <div className="row end"><button onClick={()=>confirm(undefined)} disabled={working}>返回</button>
          <button className="stop" onClick={()=>send(false)} disabled={locked}>确认停止值守</button></div>
      </div>:running?<button className="stop" onClick={()=>confirm(current.id)} disabled={locked}><Square/>停止值守</button>:
        eligible&&<button className="outline" disabled={locked} onClick={()=>{
          agree(false);capture(group.revision);setConfig(true)
        }}>重新设置值守</button>}
      {current.id&&<div className="watch-history">
        <h3>自动审批记录</h3>
        {!current.history?.length&&<small>暂无自动审批记录。</small>}
        {current.history?.map(h=><button key={h.operation_id} disabled={locked} onClick={()=>visit(h.run_id)} title={h.operation_id}>
          <div className="grow"><b>{h.task} · {h.name}</b>
            <small>{h.paths?.join('、')||current.test_profile} · {h.operation_id.slice(0,8)}</small></div>
          <small>{stamp(h.at)}</small><ChevronRight/>
        </button>)}
      </div>}
    </>}
  </dialog>
}

export function StrategyCard({task,visit}:{task:Member;visit:(rid:string)=>void}){
  const choice=task.strategy
  const history=(task.history||[]).flatMap(h=>h.strategy?[h.strategy]:[])
  const cause=task.analysis?.cause||choice?.cause||history.at(-1)?.cause
  if(!cause)return null
  if(choice&&!history.some(h=>h.run_id===choice.run_id))history.push(choice)
  return <details className="strategy-card">
    <summary>{task.id} · {cause.label}　{choice?.label}<small>{choice?' · 同类连续 '+choice.streak+' 次':''}</small></summary>
    {cause.evidence&&<pre>{cause.evidence}</pre>}
    {history.map(s=><button key={s.run_id} onClick={()=>visit(s.run_id)} title={'查看运行 '+s.run_id}>
      <div className="grow"><b>{s.label}</b> <small>{s.cause.label} · 连续 {s.streak} 次</small><p>{s.reason}</p></div>
      <ChevronRight/>
    </button>)}
    {task.can_decompose&&<small>可在“重新安排”中选择“预览拆解”。</small>}
  </details>
}
