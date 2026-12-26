import {useEffect,useState} from 'react'
import {CheckCircle2, CircleAlert, Download, FilePlus2, Files, History, Play, RefreshCw, Square, Trash2, Upload, Workflow} from 'lucide-react'
import {api, usePoll} from './api'
import './flows.css'

const appNames={browser:'浏览器',visio:'Visio',blender:'Blender'}
const appKeys=Object.keys(appNames) as (keyof typeof appNames)[]
const statuses={running:'执行中',completed:'已完成',stopped:'已停止',interrupted:'已中断',blocked:'受阻'}
type Mode='local'|'team'
type Source={name:string;text:string}
type Product={name:string;bytes:number;sha256:string;verified:boolean}
type Step={tool:string;status:'ok'|'failed'|'verified';model:string;artifact?:string;error_code?:string;note?:string;ms?:number}
type Flow={
  id:string;goal:string;mode:Mode;apps:string[];status:keyof typeof statuses;limit:number;created:number
  files:Product[];steps:Step[];summary?:string;plan?:string[];active?:string;error?:string
  reviews?:{model:string;issues:string[]}[];input_names?:string[];suggestions?:unknown[]
}
type Catalog={runs:Flow[];capabilities:string[];team:boolean}
const workflows=<T,>(action:string,fields:object={})=>api<T>('workflows',{action,...fields})
const listRate=(s:Catalog)=>s.runs.some(r=>r.status==='running')?1600:5000
const maxBytes=256*1024
const inputName=/\.(txt|md|json|csv|html?)$/i
const outputName=/\.(txt|md|json|csv|html?|vsdx|blend|svg|png|stl)$/i
const stamp=(r:Flow)=>new Date(r.created*1000).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})
function scope(apps:string[]){
  return ['数据处理',...appKeys.filter(a=>apps.includes(a)).map(a=>appNames[a])].join(' · ')
}
function validName(name:string,ext:RegExp){
  return name.length<=120&&name===name.normalize()&&!/^[. ]/.test(name)&&ext.test(name)&&
    /^[\p{L}\p{N}_ .()\-]+$/u.test(name)&&!/^(con|prn|aux|nul|com[1-9]|lpt[1-9])\./i.test(name)
}

async function download(id:string,file:Product){
  const {name,data_base64}=await workflows<{name:string;data_base64:string}>('download',{id,name:file.name})
  if(name!==file.name||!validName(name,outputName))throw Error()
  const bytes=Uint8Array.from(atob(data_base64),c=>c.charCodeAt(0))
  const digest=new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))
  const sha=Array.from(digest,c=>c.toString(16).padStart(2,'0')).join('')
  if(bytes.length!==file.bytes||sha!==file.sha256.toLowerCase())throw Error()
  const link=document.createElement('a')
  link.href=URL.createObjectURL(new Blob([bytes],{type:'application/octet-stream'}))
  link.download=name
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),30000)
}

function Confirm({team,resume=false,apps,onYes,onNo}:{team:boolean;resume?:boolean;apps:string[];onYes:()=>void;onNo:()=>void}){
  return <div className="flow-confirm">
    <b>本次允许使用 {scope(apps)}</b>
    {team&&<p>仅限合成或公开材料。确认无私密信息，允许将本次完整任务、全部材料和执行记录发送给 Kimi 和 OpenAI。可能产生费用。</p>}
    <div className="row end"><button onClick={onNo}>取消</button>
      <button className="primary" onClick={onYes}>{team?'仅本次允许外发并':'确认授权并'}{resume?'恢复':'开始'}</button></div>
  </div>
}

function Composer({catalog,start,busy,draft}:{catalog?:Catalog;start:(args:object)=>Promise<boolean>;busy:boolean;draft:string}){
  const [goal,setGoal]=useState(draft),[mode,setMode]=useState<Mode>('local'),[limit,setLimit]=useState('16')
  const [apps,setApps]=useState<string[]>([]),[inputs,edit]=useState<Source[]>([])
  const [review,ask]=useState(false),[pending,setPending]=useState(false),[error,fail]=useState('')
  const team=mode==='team'
  const active=catalog?.runs.some(r=>r.status==='running')
  const total=inputs.reduce((n,f)=>n+new TextEncoder().encode(f.text).length,0)
  const invalid=inputs.some(f=>!validName(f.name,inputName))?'请使用普通文件名，保留受支持的扩展名。':
    new Set(inputs.map(f=>f.name.toLowerCase())).size!==inputs.length?'材料名称不可重复。':
    total>maxBytes?'材料合计不能超过 256 KiB。':''
  const ready=!!catalog&&!active&&!!goal.trim()&&goal.length<=3000&&!invalid&&(!team||catalog.team===true)&&
    apps.every(a=>catalog.capabilities.includes(a))&&Number.isInteger(+limit)&&+limit>=4&&+limit<=24
  const locked=pending||busy
  async function load(files:File[]){
    if(!files.length)return
    ask(false);fail('');setPending(true)
    try{
      if(inputs.length+files.length>12||total+files.reduce((n,f)=>n+f.size,0)>maxBytes||files.some(f=>!validName(f.name,inputName)))
        return fail('请选择普通文本文件，最多 12 件，合计 256 KiB。')
      const read=await Promise.all(files.map(async f=>({name:f.name,text:new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer())})))
      if(read.some(f=>f.text.includes('\0')))throw Error()
      edit([...inputs,...read])
    }catch{fail('读取失败，请选择 UTF-8 文本。')}
    finally{setPending(false)}
  }
  async function submit(){
    if(!ready||locked)return
    if(team&&!review)return ask(true)
    ask(false)
    const ok=await start({goal:goal.trim(),mode,apps,limit:+limit,allow_cloud:team,inputs:Object.fromEntries(inputs.map(f=>[f.name,f.text]))})
    setMode('local');setApps([])
    if(ok){setGoal('');edit([]);fail('')}
  }
  function update(i:number,part:Partial<Source>){
    edit(inputs.map((f,index)=>index===i?{...f,...part}:f))
  }
  return <section className="res-pane flow-draft">
    <h2><Workflow/>新建任务</h2>
    <p className="res-help">描述交付物和核验要求。可附文本材料，请勿填写凭据。</p>
    <fieldset disabled={locked} onChange={()=>ask(false)}>
      <div className="row spread"><b>任务目标</b><small>{goal.length} / 3000</small></div>
      <textarea aria-label="任务目标" rows={4} maxLength={3000} placeholder="例如，汇总表格数据，生成报告，核对总数并列出差异。" value={goal} onChange={e=>setGoal(e.target.value)}/>
      <div className="row spread"><b>输入材料</b><small>{inputs.length} / 12 件 · {Math.ceil(total/1024)} / 256 KiB</small></div>
      {inputs.map((f,i)=><div className="flow-source" key={i}>
        <div className="row">
          <input aria-label={`材料名 ${i+1}`} maxLength={120} value={f.name} onChange={e=>update(i,{name:e.target.value})}/>
          <button aria-label={'移除 '+f.name} onClick={()=>{ask(false);edit(inputs.filter(v=>v!==f))}}><Trash2/></button>
        </div>
        <textarea aria-label={`材料正文 ${i+1}`} value={f.text} rows={3} placeholder="粘贴 UTF-8 正文" spellCheck={false} onChange={e=>update(i,{text:e.target.value})}/>
      </div>)}
      <div className="row flow-add">
        <input hidden id="flow-input" type="file" multiple accept=".txt,.md,.json,.csv,.html,.htm" onChange={e=>{
          load(Array.from(e.target.files||[]));e.target.value=''
        }}/>
        <button className="outline grow" disabled={inputs.length>=12} onClick={()=>document.getElementById('flow-input')?.click()}><Upload/>选择文件</button>
        <button className="outline grow" disabled={inputs.length>=12} onClick={()=>{
          ask(false);fail('');edit([...inputs,{name:'材料'+(inputs.length+1)+'.txt',text:''}])
        }}><FilePlus2/>粘贴文本</button>
      </div>
      <small>UTF-8 · TXT、MD、JSON、CSV、HTML</small>
      {(error||invalid)&&<p role="alert" className="risk">{invalid||error}</p>}
      <div className="row spread flow-access"><b>本次允许的应用</b><small>数据处理始终可用</small></div>
      <div className="row flow-apps">
        {appKeys.map(a=>{
          const available=catalog?.capabilities.includes(a)
          return <label key={a} className="row"><input type="checkbox" checked={apps.includes(a)} disabled={!available&&!apps.includes(a)}
            onChange={e=>setApps(e.target.checked?[...apps,a]:apps.filter(v=>v!==a))}/>
            {appNames[a]}{!available&&<small>不可用</small>}
          </label>
        })}
      </div>
      <div className="row flow-options">
        <label className="grow">执行模式
          <select aria-label="执行模式" value={mode} onChange={e=>setMode(e.target.value as Mode)}>
            <option value="local">仅本机</option><option value="team" disabled={catalog?.team!==true}>团队协作{catalog?.team===true?' · 需外发':' · 未启用'}</option>
          </select>
        </label>
        <label>步数上限<input type="number" aria-label="步数上限" min={4} max={24} value={limit} onChange={e=>setLimit(e.target.value)}/></label>
      </div>
      {active&&<p className="muted">已有任务在执行，结束后可开始新任务。</p>}
      {team&&review&&ready?<Confirm apps={apps} team onNo={()=>ask(false)} onYes={submit}/>:
        <button className="primary flow-start" disabled={!ready} onClick={submit}><Play/>{team?'核对外发范围':'开始本机任务'}</button>}
    </fieldset>
  </section>
}

function Timeline({run}:{run:Flow}){
  return <>
    {run.plan?.length?<details className="flow-plan"><summary>执行计划 · {run.plan.length} 项</summary>
      <ol>{run.plan.map((item,i)=><li key={i}>{item}</li>)}</ol></details>:null}
    <h3>执行时间线 <small>{run.steps.length} 步 · 上限 {run.limit}</small></h3>
    <ol className="flow-events">
      {run.steps.map((step,i)=><li key={i}>
        <div className="row">
          {step.status==='failed'?<CircleAlert className="risk"/>:<CheckCircle2 className={step.status==='verified'?'good':'muted'}/>}
          <b>{i+1} · {step.tool}</b>
          <small>{step.model}{step.ms!=null&&' · '+step.ms.toLocaleString()+' ms'}</small>
          <strong className={step.status==='failed'?'risk':'good'}>{{ok:'成功',failed:'失败',verified:'已核验'}[step.status]}</strong>
        </div>
        <div className="flow-caption">
          {step.artifact&&<span>{step.artifact}</span>}
          {step.note&&<div>{step.note}</div>}{step.error_code&&<div className="risk">{step.error_code}</div>}
        </div>
      </li>)}
      {run.status==='running'&&<li className="row good"><RefreshCw/>正在执行 · {run.active||'准备中'}</li>}
    </ol>
    {!!run.reviews?.length&&<details className="flow-plan"><summary>团队复核 · {run.reviews.length} 条</summary>
      {run.reviews.map((r,i)=><p key={i}><b>{r.model}</b> · {r.issues.join(' / ')||'未提出问题'}</p>)}
    </details>}
    {!!run.suggestions?.length&&<p className="muted">已生成 {run.suggestions.length} 条经验建议，可在「项目记忆」核对。</p>}
  </>
}

function Results({run}:{run:Flow}){
  const [saving,save]=useState(''),[error,fail]=useState('')
  async function request(file:Product){
    if(saving)return
    fail('');save(file.name)
    try{await download(run.id,file)}
    catch{fail('文件下载失败或摘要不符，请刷新后重新核对。')}
    finally{save('')}
  }
  return <div className="flow-products">
    <h3><Files/>任务文件 <small>{run.files.filter(f=>f.verified).length} / {run.files.length} 已核验</small></h3>
    {run.files.length>0&&run.status==='running'&&<p className="muted">等待任务结束后下载。</p>}
    {error&&<p role="alert" className="risk">{error}</p>}
    {!run.files.length&&<p className="muted">暂无文件</p>}
    {run.files.map(f=><div className="res-card" key={f.name}>
      <div className="row">
        <div className="grow"><b>{f.name}</b><div><small className={f.verified?'good':'muted'}>{f.verified?'已核验':'未核验'}</small>
          <small> · {f.bytes.toLocaleString()} 字节</small></div></div>
        <button className="outline" aria-label={'下载 '+f.name} disabled={!!saving||run.status==='running'||f.bytes>32*1024*1024} onClick={()=>request(f)}>
          <Download/>{saving===f.name?'核对中':'下载'}</button>
      </div>
      <details><summary>SHA-256</summary><code>{f.sha256}</code></details>
    </div>)}
  </div>
}

const flowRate=(r:Flow)=>r.status==='running'?1200:5000

export function Flows({tick,draft=''}:{tick:number;draft?:string}){
  const [selected,select]=useState(''),[version,refresh]=useState(0),[busy,lock]=useState(false)
  const [review,ask]=useState(''),[error,fail]=useState('')
  const [stopping,setStopping]=useState('')
  const catalog=usePoll('workflows',()=>workflows<Catalog>('list'),listRate,tick+version)
  const rows=catalog.value?.runs||[]
  const id=selected||rows[0]?.id||''
  const detail=usePoll(id,()=>workflows<Flow>('get',{id}),flowRate,tick+version)
  const run=detail.value?.id===id?detail.value:undefined
  const team=run?.mode==='team'
  const stale=!!(catalog.error||detail.error)
  const canResume=!!run&&!stale&&!busy&&run.steps.length<48&&!rows.some(r=>r.status==='running')&&(!team||catalog.value?.team===true)&&
    ['stopped','interrupted','blocked'].includes(run.status)
  const prompt=run&&JSON.stringify([run.id,run.mode,run.apps,run.status,run.steps.length,run.goal,run.input_names])
  useEffect(()=>{
    if(run?.id===stopping&&run.status!=='running')setStopping('')
  },[run,stopping])
  async function change(action:string,args:object){
    if(busy)return false
    ask('');lock(true);fail('')
    try{
      const next=await workflows<Flow>(action,args)
      setStopping(action==='stop'&&next.status==='running'?next.id:'')
      select(next.id);return true
    }catch{
      fail('未收到成功回执。请刷新并核对历史任务、输入材料和授权，再决定是否重试。')
      return false
    }finally{refresh(n=>n+1);lock(false)}
  }
  return <div className="flows">
    <Composer draft={draft} catalog={catalog.error?undefined:catalog.value} start={args=>change('start',args)} busy={busy}/>
    <section className="res-pane tint flow-current">
      <div className="row"><h2><History/>任务记录</h2>
        <select aria-label="选择跨应用任务" className="grow" disabled={!rows.length||busy} value={id} onChange={e=>{select(e.target.value);ask('');fail('')}}>
          {!rows.some(r=>r.id===id)&&<option value={id}>{id?'正在更新…':'暂无任务'}</option>}
          {rows.map(r=><option key={r.id} value={r.id}>{stamp(r)} · {statuses[r.status]} · {r.goal.slice(0,60)}</option>)}
        </select>
      </div>
      {(error||stale)&&<p className="risk" role="alert">{error||'读取失败，当前记录可能已过期，请刷新工作台。'}</p>}
      {run?<div key={run.id}>
        <div className="row flow-tools">
          <span className="res-tag" role="status">{statuses[run.status]}</span>
          <span className="grow">{team?'团队':'本机'} · {scope(run.apps)}</span>
          {run.status==='running'&&<button disabled={busy||stopping===id} className="outline risk" onClick={()=>change('stop',{id})}><Square/>{stopping===id?'正在停止':'停止任务'}</button>}
          {canResume&&review!==prompt&&<button className="outline" onClick={()=>ask(prompt!)}><Play/>恢复任务</button>}
        </div>
        <div className="flow-goal">{run.goal}</div>
        <small>{stamp(run)} · {run.id}</small>
        {!!run.input_names?.length&&<p className="muted">输入材料 · {run.input_names.join('、')}</p>}
        {run.status==='running'&&<p className="muted">{stopping===id?'已请求停止，等待当前操作结束。':'关闭面板不会停止任务。'}</p>}
        {canResume&&review===prompt&&<Confirm team={team} apps={run.apps} resume onNo={()=>ask('')} onYes={()=>change('resume',{id,allow_cloud:team})}/>}
        {run.error&&<p className="risk">{run.error}</p>}
        {run.summary&&<p className="flow-summary">{run.summary}</p>}
        <Timeline run={run}/>
        <Results run={run}/>
      </div>:<div className="res-empty"><Workflow/><h3>{id?'正在读取任务…':'在这里查看执行进度'}</h3>
        <p>任务开始后，可核对每一步使用的工具、模型和结果，下载生成的文件。</p></div>}
    </section>
  </div>
}
