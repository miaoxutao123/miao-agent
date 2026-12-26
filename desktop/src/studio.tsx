import {invoke} from '@tauri-apps/api/core'
import {useEffect, useRef, useState} from 'react'
import {Bell, BellOff, ChartColumn, Download, FileDiff, History,
        RotateCcw, RotateCw, X} from 'lucide-react'
import {active,api,Change,errorText,Models,Run,Session,Usage,usePoll} from './api'
import {Patch} from './patch'
export {Patch}

export function Notifications({sessions,run,enabled,setEnabled}:{
  sessions?:Session[];run?:Run;enabled:boolean;setEnabled:(next:boolean)=>void
}){
  const previous=useRef(new Map<string,string>())
  useEffect(()=>{
    if(!sessions)return
    const next=new Map(sessions.map(s=>[s.run_id,s.state]))
    if(run)next.set(run.id,run.state)
    for(const [id,state] of next){
      const before=previous.current.get(id)
      if(before&&!active(before)){next.set(id,before);continue}
      if(enabled&&before&&before!==state&&['waiting','completed','blocked','cancelled','unknown','paused'].includes(state)){
        void invoke('attention',{state})
      }
    }
    previous.current=next
  },[run,sessions,enabled])
  const label=enabled?'关闭后台通知':'开启后台通知'
  return <button aria-label={label} title={label} onClick={()=>setEnabled(!enabled)}>
    {enabled?<Bell/>:<BellOff/>}
  </button>
}

export function Export({session}:{session:string}){
  const dialog=useRef<HTMLDialogElement>(null)
  const [content,setContent]=useState('')
  const [notice,setNotice]=useState('')
  const [loading,setLoading]=useState(false)
  const [jsonl,setJsonl]=useState(false)
  const label=jsonl?'JSONL':'Markdown'
  async function prepare(asJsonl=false){
    setLoading(true);setNotice('');setContent('')
    setJsonl(asJsonl)
    if(!dialog.current?.open)dialog.current?.showModal()
    try{
      const format=asJsonl?'jsonl':'markdown'
      const data=await api<Record<string,string>>('sessions/'+session+'/export?format='+format)
      setContent(data[format])
    }catch(error){setNotice(errorText(error))}
    finally{setLoading(false)}
  }
  async function save(){
    setLoading(true)
    try{
      const saved=await invoke<boolean>('save_report',{content,jsonl})
      setNotice(saved?label+' 已保存':'已取消保存')
    }catch(error){setNotice(errorText(error))}
    finally{setLoading(false)}
  }
  return <>
    <button aria-label="导出会话" title="导出会话" disabled={loading} onClick={()=>prepare()}><Download/></button>
    <dialog ref={dialog} aria-labelledby="export-title">
      <div className="row spread">
        <h3 id="export-title">导出会话</h3>
        <button aria-label="关闭导出" onClick={()=>dialog.current?.close()}><X/></button>
      </div>
      <p className="muted">保存前请检查是否包含项目数据或敏感信息。</p>
      <div className="row">
        <button disabled={loading} aria-pressed={!jsonl} onClick={()=>prepare()}>Markdown</button>
        <button disabled={loading} aria-pressed={jsonl} onClick={()=>prepare(true)}>JSONL 事件</button>
      </div>
      <pre>{content||(loading?'正在生成 '+label+'…':'暂无内容')}</pre>
      <div className="row spread">
        <small role="status">{notice}</small>
        <button disabled={loading||!content} className="primary" onClick={save}><Download/>另存为 {label}</button>
      </div>
    </dialog>
  </>
}

export const cost=(v:number|null)=>v==null?'未计价':(v/1e6).toLocaleString('zh-CN',{maximumFractionDigits:6})

export function BudgetBar({usage}:{usage:Usage}){
  const limit=usage.budget_micros
  if(limit==null)return null
  const committed=usage.spent_micros+usage.reserved_micros
  const used=limit?Math.min(100,100*usage.spent_micros/limit):0
  const held=limit?Math.min(100-used,100*usage.reserved_micros/limit):0
  return <div className="budget-plot">
    <div className="budget-track" aria-hidden="true">
      <i style={{width:used+'%'}}/><i style={{width:held+'%'}}/>
    </div>
    <small>{limit?Math.round(100*committed/limit)+'% 已占用（含预留）':'可用预算为零'}</small>
  </div>
}

export function UsagePanel({models}:{models?:Models}){
  const [open,setOpen]=useState(false)
  const {value,error}=usePoll(open?'usage':'',()=>api<Usage>('usage'),6000)
  return <details className="usage" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary><ChartColumn/>项目用量</summary>
    {error&&<p className="muted">{error}</p>}
    {value&&<>
      <div className="row spread"><small>已计费</small><b>{cost(value.spent_micros)}</b></div>
      <div className="row spread"><small>预留</small>{cost(value.reserved_micros)}</div>
      <div className="row spread"><small>预算</small>{value.budget_micros==null?'未设上限':cost(value.budget_micros)}</div>
      {value.budget_micros!=null&&<div className="row spread"><small>可用余额</small><b>{cost(value.budget_micros-value.spent_micros-value.reserved_micros)}</b></div>}
      <BudgetBar usage={value}/>
      <small>按项目配置币种显示，余额已扣除预留。</small>
      {value.models.map(m=><div key={m.model} className="metering">
        <div className="row spread"><b>{m.model}</b>{cost(m.cost_micros)}</div>
        {models?.[m.model]&&<div>{models[m.model].local_strata?'本机 Strata':models[m.model].via_proxy?'经代理':'直连'} · 并发 {models[m.model].inflight} / {models[m.model].max_inflight} · 排队 {models[m.model].queued??0}</div>}
        <div>完成 {m.completed} / {m.requests}　未知 {m.unknown}</div>
        <div>有计量 {m.metered}　无计量 {m.unmetered}</div>
        <div>输入 {m.input_tokens.toLocaleString()}　输出 {m.output_tokens.toLocaleString()}</div>
      </div>)}
      {!value.models.length&&<p className="muted">暂无模型请求</p>}
    </>}
  </details>
}

type Status={status:string;truncated:boolean}
type Diff={staged:string;unstaged:string;truncated:boolean}

function gitError(message:string){
  return ({
    not_git_repository:'工作区根目录下未找到 Git 仓库。',
    git_unavailable:'本机未找到可用的 Git。',
    git_failed:'无法读取 Git 信息，请检查仓库权限和配置。',
    git_timeout:'Git 读取超时。'
  } as Record<string,string>)[message]||message
}


export function WorkingChanges({busy,request,visit}:{
  busy:boolean;request:(path:string,body?:object)=>void;visit:(id:string)=>void
}){
  const [refresh,setRefresh]=useState(0)
  const git=usePoll('git/status',()=>api<Status>('git/status'),0,refresh)
  const diff=usePoll('git/diff',()=>api<Diff>('git/diff'),0,refresh)
  const changes=usePoll('changes',()=>api<Change[]>('changes'),0,refresh)
  const [tab,setTab]=useState<'unstaged'|'staged'>('unstaged')
  const code=diff.value?.[tab]
  return <>
    <div className="row spread">
      <h3>Git 状态</h3>
      <button className="row" onClick={()=>setRefresh(n=>n+1)}><RotateCw/>刷新状态</button>
    </div>
    {git.error?<p className="notice">{gitError(git.error)}</p>:
      <pre>{git.value?git.value.status||'工作区干净':'读取中…'}</pre>}
    {git.value?.truncated&&<small>文件列表已截断</small>}
    <div className="row tabs">
      <button aria-pressed={tab==='unstaged'} onClick={()=>setTab('unstaged')}>未暂存</button>
      <button aria-pressed={tab==='staged'} onClick={()=>setTab('staged')}>已暂存</button>
    </div>
    {diff.error?(diff.error!==git.error&&<p className="notice">{gitError(diff.error)}</p>):code?<Patch text={code}/>:
      <p className="muted">{diff.value?'暂无差异':'读取中…'}</p>}
    {diff.value?.truncated&&<small>差异已截断</small>}
    <section>
      <h3><History/>编辑记录</h3>
      {changes.error&&<p className="notice">{changes.error}</p>}
      {changes.value?.length===0&&<p className="muted">尚无编辑记录。</p>}
      {changes.value?.map(c=><div className="change" key={c.change_id}>
        <div className="row spread">
          <button className="back" title={c.run_id} onClick={()=>visit(c.run_id)}>查看原始运行</button>
          {c.rolled_back?<small>已回滚</small>:
            <button disabled={busy} className="outline" onClick={()=>request('changes/'+c.change_id+'/rollback')}>
              <RotateCcw/>申请回滚
            </button>}
        </div>
        <small>变更编号　{c.change_id}</small>
        {c.files.map(f=><details key={f.path}>
          <summary><FileDiff/>{f.path}　{f.bytes} B</summary>
          <pre>变更前　{f.before_sha256??'新建文件'}{'\n'}变更后　{f.sha256}</pre>
        </details>)}
      </div>)}
    </section>
  </>
}
