import {useState} from 'react'
import {invoke} from '@tauri-apps/api/core'
import {ArrowUpRight,ChevronRight,Folder,GitBranch,Inbox,RefreshCw,Settings2,Star,X} from 'lucide-react'
import {api,errorText,Models,Run,status,TestProfile,time,usePoll,Workspace} from './api'
import './hub.css'

type Preferences={isolated:boolean;test_profile:string;max_reworks:number}
type Entry={id:string;session:string;state:string;title:string;updated_at:number}
type Recent={path:string;favorite:boolean;current:boolean;id:string;pending?:number|null;observed_at?:number|null}
type Git={branch:string;head:string;branches:string[];dirty:boolean
  worktrees?:{path:string;branch:string;current:boolean;head:string}[]}
type Hub={inbox:Entry[];recent:Recent[];dependency?:{id:string;head:string}|null;preferences:Preferences;git?:Git|null;instructions?:string
  dependency_status?:{state:'ready'|'changed'|'dirty'|'unavailable';head:string}|null
  environment?:{name:string;available:boolean}[]}
type Props={ws?:Workspace;run?:Run;models?:Models;profiles?:TestProfile[];visit:(s:string,id:string)=>void;close:()=>void;refresh:()=>void;onBranch:()=>void}

function BranchControl({git,busy,submit}:{git:Git;busy:boolean;submit:(body:object,message:string)=>void}){
  const [mode,select]=useState('switch')
  const separate=mode==='worktree',create=mode!=='switch'
  const [name,setName]=useState('')
  const [confirm,ask]=useState(false)
  const branch=name.trim()
  const action=separate?'创建独立工作树':create?'新建并切换':'切换分支'
  const committed=!!git.head&&git.head!=='(initial)'
  const valid=committed&&branch&&branch!==git.branch&&git.branches.includes(branch)!==create&&(separate||!git.dirty)
  return <div className="hub-settings">
    <div className="row"><GitBranch/><b>{git.branch||'分离 HEAD'}</b><code>{git.head.slice(0,10)}</code>
      <small>{!committed?'请先完成首次提交':git.dirty?'有未提交改动':'工作区干净'}</small></div>
    <div className="row">
      <select aria-label="分支操作" disabled={busy||confirm} value={mode}
        onChange={e=>{select(e.target.value);setName('')}}>
        <option value="switch">切换分支</option><option value="create">新建并切换</option>
        {git.worktrees&&<option value="worktree">创建独立工作树</option>}
      </select>
      {create?<input className="grow" disabled={busy||confirm} aria-label="新分支名称" placeholder="例如 feature/pricing"
        value={name} onChange={e=>setName(e.target.value)}/>:
        <select className="grow" aria-label="目标分支" disabled={busy||confirm} value={name} onChange={e=>setName(e.target.value)}>
          <option value="">选择本地分支</option>
          {git.branches.map(b=><option key={b} disabled={b===git.branch}>{b}</option>)}
        </select>}
    </div>
    {confirm?<div className="hub-confirm">
      <strong>{git.branch||git.head.slice(0,10)} → {branch}</strong>
      <p>{separate?'将从当前提交创建新分支并写入同级新目录。不会复制未提交改动或切换当前分支。新目录会保留。':'主工作区的文件将切换至目标分支。请先核实工作区和未完成的任务。'}</p>
      <div className="row end"><button disabled={busy} onClick={()=>ask(false)}>返回</button>
        <button className="primary" disabled={!valid||busy} onClick={()=>{
          ask(false)
          if(separate)submit({action:'worktree',branch,head:git.head},'已创建独立工作树 '+branch+'，请核对下方目录。')
          else submit({action:'branch',branch,create,head:git.head},'已切换到 '+branch)
        }}>确认{action}</button></div>
    </div>:<div className="row spread"><small>{separate?'仅复制当前提交，保留原工作区和运行中的任务。':'仅在工作区干净且没有进行中任务时可切换。'}</small>
      <button className="outline" disabled={!valid||busy} onClick={()=>ask(true)}>核对分支</button></div>}
    {!!git.worktrees?.length&&<div className="hub-trees">
      <small>工作树 · {git.worktrees.length}</small>
      {git.worktrees.map(tree=><div key={tree.path}>
        <div className="row"><b>{tree.branch||'分离 HEAD'}</b><small>{tree.head?.slice(0,10)}</small>
          {tree.current&&<small>当前</small>}</div>
        <code>{tree.path}</code>
      </div>)}
    </div>}
  </div>
}

function Dependency({data,busy,submit}:{data:Hub;busy:boolean;submit:(body:object,message:string)=>void}){
  const pinned=data.dependency, latest=data.dependency_status
  const others=data.recent.filter(p=>!p.current)
  const [id,pick]=useState('')
  if(!pinned&&!others.length)return null
  return <div className="hub-settings">
    <div className="row spread">
      <b>上游项目</b>
      {pinned&&<button className="outline" disabled={busy} onClick={()=>submit({action:'unpin'},'已解除上游关联。')}>解除关联</button>}
    </div>
    {pinned&&<div className="hub-trees">
      <div>{others.find(p=>p.id===pinned.id)?.path||'上游已移出最近项目'}</div>
      <code title={pinned.head}>{pinned.head.slice(0,12)}</code>
      {latest&&<div className={latest.state==='ready'?'':'notice'}>
        {{ready:'上游与固定版本一致',changed:'上游提交已变化',dirty:'上游有未提交改动',unavailable:'上游暂不可用'}[latest.state]}
        {latest.head&&latest.head!==pinned.head&&<code title={latest.head}> · {latest.head.slice(0,12)}</code>}
      </div>}
    </div>}
    {!!others.length&&<div className="row">
      <select className="grow" aria-label="上游项目" disabled={busy} value={id} onChange={e=>pick(e.target.value)}>
        <option value="">选择最近的 Git 项目</option>
        {others.map(r=><option key={r.id} value={r.id}>{r.path}</option>)}
      </select>
      <button className="outline" disabled={busy||!others.some(p=>p.id===id)}
        onClick={()=>submit({action:'pin',id},'已固定上游提交。')}>固定上游提交</button>
    </div>}
    <small>开始新的编码任务前会检查上游是否干净且仍在固定提交。不会共享源码或会话。</small>
  </div>
}

export function WorkspaceHub({ws,profiles,visit,close,refresh,onBranch}:Props){
  const [tab,setTab]=useState('inbox')
  const [form,setForm]=useState<Preferences>()
  const [notice,show]=useState('')
  const [problem,fail]=useState('')
  const [instructions,edit]=useState<string>()
  const [busy,setBusy]=useState(false)
  const [tick,change]=useState(0)
  const {value:data,error}=usePoll(ws?.workspace||'',()=>api<Hub>('workspace/hub'),0,tick)
  const defaults=form||data?.preferences
  const note=instructions??data?.instructions??''
  async function save(body:object,message=''){
    setBusy(true);show('');fail('')
    try{
      await api('workspace/hub',body)
      if('action' in body&&body.action==='branch')onBranch()
      refresh();show(message)
    }catch(e){
      fail(errorText(e)+('action' in body&&body.action==='branch'?'。请核对分支名称、未提交改动和正在运行的任务，刷新后重试。':''))
    }finally{change(n=>n+1);setBusy(false)}
  }
  async function open(id:string){
    setBusy(true);show('')
    try{
      if(await invoke<boolean>('open_workspace',{recent:id}))show('已在新窗口打开。')
    }catch(e){show(errorText(e))}finally{setBusy(false)}
  }
  return <div className="workspace-hub">
    <div className="hub-tabs">
      <button aria-pressed={tab==='inbox'} onClick={()=>{setTab('inbox');show('')}}><Inbox/>任务收件箱{data?.inbox.length?' · '+data.inbox.length:''}</button>
      <button aria-pressed={tab==='recent'} onClick={()=>{setTab('recent');show('')}}><Folder/>最近项目</button>
      <button aria-pressed={tab==='git'} onClick={()=>{setTab('git');show('')}}><GitBranch/>分支</button>
      <button aria-pressed={tab==='settings'} onClick={()=>{setTab('settings');show('')}}><Settings2/>项目设置</button>
      <button disabled={busy} aria-label="刷新项目概览" title="刷新项目概览" onClick={()=>change(n=>n+1)}><RefreshCw/></button>
    </div>
    {error&&<small role="alert">{error}</small>}
    {data&&tab==='inbox'&&<div className="hub-items">
      {!data.inbox.length&&<small>当前项目没有需要处理的任务</small>}
      {data.inbox.map(r=><button key={r.id} title={r.title} onClick={()=>{close();visit(r.session,r.id)}}>
        <small>{status(r.state)}</small><span className="grow cut">{r.title}</span><small>{time(r.updated_at)}</small><ChevronRight/>
      </button>)}
    </div>}
    {data&&tab==='recent'&&<div className="hub-items">
      {!data.recent.length&&<small>通过默认本机配置打开项目后，可在这里收藏或重新打开。</small>}
      {data.recent.map(r=><div className="row" key={r.id}>
        <button disabled={busy} aria-pressed={r.favorite} aria-label={(r.favorite?'取消收藏 ':'收藏 ')+r.path}
          onClick={()=>save({action:'favorite',id:r.id,favorite:!r.favorite})}><Star fill={r.favorite?'currentColor':'none'}/></button>
        <button title={r.path} disabled={busy||r.current} className="grow" onClick={()=>open(r.id)}>
          <span className="grow cut">{r.path}</span>
          {r.pending!=null&&<small title={r.observed_at?'记录于 '+new Date(r.observed_at*1000).toLocaleString('zh-CN'):'上次记录'}>待处理 {r.pending}</small>}
          {r.current?<small>当前</small>:<ArrowUpRight/>}
        </button>
        {!r.current&&<button disabled={busy} aria-label={'移出列表 '+r.path} title="只移出最近项目，保留项目和历史"
          onClick={()=>save({action:'forget',id:r.id},'已从列表移除，历史保留。')}><X/></button>}
      </div>)}
    </div>}
    {data&&tab==='recent'&&data.dependency!==undefined&&
      <Dependency data={data} busy={busy} submit={save}/>}
    {tab==='git'&&data&&(data.git?
      <BranchControl key={data.git.branch+':'+data.git.head} git={data.git} busy={busy} submit={save}/>:
      <p className="muted">此项目没有可用的 Git 分支信息。</p>)}
    {tab==='settings'&&defaults&&<div className="hub-settings">
      {!!data?.environment?.length&&<div className="hub-env" aria-label="本机环境">
        {data.environment.map(t=><span key={t.name} className={t.available?'ok':''}>{t.name} {t.available?'✓':'未找到'}</span>)}
      </div>}
      <label>新会话默认模式<select value={defaults.isolated?'isolated':'single'}
        onChange={e=>setForm({...defaults,isolated:e.target.value==='isolated'})}>
        <option value="single">单 Agent</option><option value="isolated">隔离编码</option>
      </select></label>
      <label>默认测试预设<select value={defaults.test_profile} onChange={e=>setForm({...defaults,test_profile:e.target.value})}>
        {profiles?.map(p=><option key={p.name} value={p.name} disabled={!p.available}>{p.label}</option>)}
      </select></label>
      <label>复核返工上限<select value={defaults.max_reworks} onChange={e=>setForm({...defaults,max_reworks:Number(e.target.value)})}>
        {[0,1,2].map(n=><option key={n} value={n}>{n} 次</option>)}
      </select></label>
      <div className="row spread"><small>仅影响新会话，审批每轮单独选择。</small>
        <button className="primary" disabled={busy} onClick={()=>save({action:'preferences',preferences:defaults},'已保存项目设置。')}>保存设置</button></div>
      {data?.instructions!=null&&<>
        <label htmlFor="project-instructions">项目指令 <small>{Array.from(note).length} / 2000</small></label>
        <textarea id="project-instructions" placeholder="例如，保留对旧版 API 的兼容性。" rows={3}
          value={note} onChange={e=>edit(e.target.value)}/>
        <div className="row spread"><small>仅用于此项目后续的本机独立任务。清空后保存可移除。</small>
          <button className="outline" disabled={busy||note===data.instructions||Array.from(note).length>2000}
            onClick={()=>save({action:'instructions',instructions:note},'已保存项目指令。')}>保存指令</button></div>
      </>}
    </div>}
    {problem&&<p className="notice" role="alert">{problem}</p>}
    {notice&&<p role="status">{notice}</p>}
  </div>
}
