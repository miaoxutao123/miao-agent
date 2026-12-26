import {useRef,useState} from 'react'
import {createPortal} from 'react-dom'
import {invoke} from '@tauri-apps/api/core'
import {ArrowUpRight,ChevronDown,ChevronRight,Folder,FolderOpen,FolderTree,Network,ShieldCheck,X} from 'lucide-react'
import {api,AutoMode,Engineering,Models,Run,TestProfile,time,usePoll,Workspace} from './api'
import {WorkspaceHub} from './workspace-hub'
import {JudgeEvidence,pendingDecision} from './review-desk'
import './controls.css'

type WorkspaceActions={onBranch:()=>void;models?:Models;profiles?:TestProfile[];visit:(session:string,rid:string)=>void;ws?:Workspace;run?:Run;title:string;refresh:()=>void;onDesk?:(view:'files'|'study')=>void}
type Activity={runs:string[];local_jobs:string[];watches?:string[]}

export function WorkspaceControl({ws,run,models,profiles,visit,title,refresh,onDesk,onBranch}:WorkspaceActions){
  const dialog=useRef<HTMLDialogElement>(null)
  const [open,setOpen]=useState(false)
  const [notice,setNotice]=useState(''), [busy,setBusy]=useState(false)
  const {value:activity,error}=usePoll(open?'activity':'',()=>api<Activity>('activity'),4000)
  async function pick(){
    setBusy(true);setNotice('')
    try{
      const launched=await invoke<boolean>('open_workspace')
      if(launched) setNotice('已在独立窗口启动工作区。')
    }catch(e){setNotice(String(e))}
    finally{setBusy(false)}
  }
  const counts=ws?.run_counts
  const isolated=run?.isolation&&!run.discarded?run.isolation:undefined
  const go=(view:'files'|'study')=>{dialog.current?.close();onDesk?.(view)}
  return <>
    <button type="button" className="ws-picker" aria-label="管理工作区" title={ws?.workspace}
      aria-haspopup="dialog" onClick={()=>{refresh();setOpen(true);setNotice('');dialog.current?.showModal()}}>
      <Folder/><span className="cut grow">{title}</span><ChevronDown/>
    </button>
    {createPortal(<dialog className="ws-sheet" ref={dialog} aria-label="工作区" onClose={()=>setOpen(false)}>
      <div className="row spread"><h3>工作区</h3><button aria-label="关闭工作区面板" onClick={()=>dialog.current?.close()}><X/></button></div>
      <div className="ws-current"><FolderOpen/><div><strong>{title}</strong><div>{ws?.workspace||'正在连接本机服务…'}</div></div></div>
      <p className="muted">{activity?`当前有 ${activity.runs.length} 个活动任务、${activity.local_jobs.length} 个本机作业和 ${activity.watches?.length||0} 个值守组。`:error||'正在读取活动任务…'}</p>
      {counts&&<div className="ws-counts">
        <span>待审批 <b>{counts.waiting||0}</b></span>
        <span>已暂停 <b>{counts.paused||0}</b></span>
        <span>回执待核对 <b>{counts.unknown||0}</b></span>
      </div>}
      {isolated&&<div className="ws-tree">
        <b>当前隔离副本</b> · {run?.published?'已回写':'未回写'} · {isolated.file_count} 个文件
        <div>{isolated.workspace}</div>
        <small>文件浏览使用这个副本，项目分析仍读取主工作区。</small>
      </div>}
      {onDesk&&<div className="ws-jump">
        <button disabled={!ws} onClick={()=>go('files')}><FolderTree/>{isolated?'浏览副本':'浏览文件'}<ChevronRight/></button>
        <button disabled={!ws} onClick={()=>go('study')}><Network/>项目分析<ChevronRight/></button>
      </div>}
      {open&&<WorkspaceHub ws={ws} run={run} models={models} profiles={profiles} visit={visit}
        onBranch={onBranch} refresh={refresh} close={()=>dialog.current?.close()}/>}
      <hr/>
      <button className="ws-open" onClick={pick} disabled={busy||!!ws?.demo_reason}><Folder/>{busy?'正在打开…':'在新窗口打开文件夹'}<ArrowUpRight/></button>
      <p className="muted">{ws?.demo_reason?'当前是离线演示。可在「模型与 API」中设置 API Base 和模型，保存为默认配置并重启后再打开其他项目。':'请选择可信项目。请在新窗口确认使用的模型。各窗口单独管理会话、任务和审批，当前任务会继续运行。'}</p>
      {notice&&<p role="status">{notice}</p>}
    </dialog>,document.body)}
  </>
}

export type Supervision={auto?:AutoMode;engineering?:boolean;limited?:boolean}
export function SupervisionControl({value,update,paths=[]}:{
  value:Supervision;update:(next:Supervision)=>void;paths?:string[]
}){
  const {auto,engineering,limited}=value
  return <div className="auto-option">
    <div className="row">
      {(['auto','smart'] as const).map(mode=>
        <button key={mode} type="button" role="switch" aria-checked={auto===mode}
          onClick={()=>update({auto:auto===mode?undefined:mode,limited:false})}>
          <span aria-hidden="true"/>{mode==='auto'?'受监督 Auto':'智能监督'}
        </button>)}
      <button type="button" role="switch" aria-checked={!!engineering}
        title="跟踪跨文件接口、调用方、编译与修复证据"
        onClick={()=>update({engineering:!engineering})}><span aria-hidden="true"/>自主工程</button>
    </div>
    {auto==='smart'&&<div className="scope-help">
      <small>本机 Qwen4 会复核本轮需求和改动。无法确定时交给你。</small>
      {!!paths.length&&paths.length<=3?<label><input type="checkbox" checked={!!limited}
        onChange={e=>update({limited:e.target.checked})}/>仅代批已引用文件</label>:
        <small>引用 1–3 个项目文件可指定代批范围。</small>}
    </div>}
    {auto&&<small>{limited?'清单内可批量修改。':'每次限单文件小改。'}本轮 15 分钟内最多代批 3 次。测试和回写仍需确认。</small>}
    {engineering&&<small>联合交付多文件修改，核对 Python、Go、TypeScript 接口与调用方，按诊断修复。</small>}
  </div>
}

export function EngineeringReview({data}:{data:Engineering}){
  const state={planning:'规划中',editing:'开发中',repair:'修复中',passed:'已通过',blocked:'已停止'}
  return <details className="engineering">
    <summary>自主工程 · {state[data.state]}<small>{data.files.length} 个文件 · 修复 {data.repairs} 次</small></summary>
    <p title="编译计数只包含 Python 文件。Go 和 TypeScript 接口由静态分析检查。">编译 {data.compiled.length} 个文件 · 全量回归{data.full_passed?'通过':'尚未通过'}</p>
    {!!data.files.length&&<p>修改范围　<code>{data.files.join('、')}</code></p>}
    {!!data.callers.length&&<p>关联调用方　<code>{data.callers.join('、')}</code></p>}
    {!!data.compiled.length&&<p>已编译　<code>{data.compiled.join('、')}</code></p>}
    {data.interfaces.map((entry,i)=><div className="diff" key={i}>
      <div className="row">{entry.path} · {entry.symbol}</div>
      <pre className="minus">− {entry.before}</pre><pre className="plus">+ {entry.after}</pre>
    </div>)}
    {data.findings.map((f,i)=><p key={i} className="notice">{f.source}{f.path&&' · '+f.path+':'+f.line}　{f.message}</p>)}
  </details>
}

const labels={active:'本轮生效',stopped:'已停用',expired:'已到期',exhausted:'额度用完',ended:'本轮结束'}

export function SupervisionStatus({run,busy,act,inspect}:{
  run:Run;busy:boolean;act:(path:string,body:object)=>Promise<void>;inspect?:()=>void
}){
  const dialog=useRef<HTMLDialogElement>(null)
  const auto=run.auto
  if(!auto)return null
  const active=auto.state==='active'
  const smart=auto.mode==='smart'
  const state=active&&auto.judging?'正在复核':labels[auto.state]
  const pending=pendingDecision(run)
  const stop=<button type="button" className="auto-stop" disabled={busy} title="已执行的编辑会保留"
    onClick={()=>{dialog.current?.close();void act('runs/'+run.id+'/auto/stop',{})}}>停用 Auto</button>
  return <div className="auto-state">
    <button className="auto-log" type="button" aria-label="查看 Auto 审批记录" aria-haspopup="dialog"
      onClick={()=>dialog.current?.showModal()}>
      <ShieldCheck/>{smart?'智能监督':'Auto'} · {state}　{auto.used}/{auto.limit}<ChevronDown/>
    </button>
    {pending&&<small className="cut" title={pending.reason}>请确认 · {pending.reason}</small>}
    <span className="grow"/>
    {inspect&&auto.used>0&&!run.discarded&&<button onClick={inspect}>核对改动</button>}
    {active&&stop}
    {createPortal(<dialog ref={dialog} className="ws-sheet" aria-label="Auto 审批记录">
      <div className="row spread"><h3>{smart?'智能监督':'受监督 Auto'}</h3><button aria-label="关闭审批记录" onClick={()=>dialog.current?.close()}><X/></button></div>
      <p>{labels[auto.state]} · 已自动批准 {auto.used} / {auto.limit} 次{active?' · '+time(auto.expires_at)+' 到期':''}</p>
      {!active&&auto.reason&&<small>{auto.reason}</small>}
      {smart&&<p>{auto.paths?.length?'本轮代批范围　'+auto.paths.join('、'):'每次限单个文件'} · 本机 Qwen4 复核</p>}
      {active&&auto.judging&&<p className="notice">正在核对　{auto.judging.paths.join('、')}</p>}
      <p className="muted">仅允许替换隔离副本中已读取的源码或文档，新旧片段合计不超过 4096 字节。执行项目代码和回写需人工确认。停用后保留已执行的操作。</p>
      {auto.history.length===0&&<p>暂无审批记录</p>}
      {auto.history.map(e=><div className="auto-entry" key={e.operation_id}>
        <div className="row"><b>{e.allowed?'自动批准':'交给你确认'}</b><span>{e.name}</span><small>{time(e.at)}</small></div>
        {e.paths.length>0&&<code>{e.paths.join('、')}</code>}
        <div>{e.reason}</div>
        {e.judge&&<JudgeEvidence judge={e.judge} reason={e.reason}/>}
        <small title={e.fingerprint}>操作 {e.operation_id.slice(0,12)} · 指纹 {e.fingerprint.slice(0,12)}</small>
      </div>)}
      {active&&<div className="row end">{stop}</div>}
    </dialog>,document.body)}
  </div>
}
