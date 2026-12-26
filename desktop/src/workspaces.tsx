import {useEffect,useRef,useState} from 'react'
import {Blocks,BookOpenText,Check,Globe,Image,Link2,LockKeyhole,Plug,RefreshCw,ScrollText,Search,ShieldCheck,Trash2,X} from 'lucide-react'
import {api,usePoll} from './api'
import {Media} from './media'
import {Library} from './library'
import {Recall} from './recall'
import {ScanEye,Database,Mic,BookMarked,Workflow} from 'lucide-react'
import {Knowledge} from './knowledge'
import {Perception} from './Perception'
import {Voice} from './voice'
import {Flows} from './flows'
import './workspaces.css'
import './b7.css'

export const workspaces=[
  {id:'capabilities',title:'能力管理',Icon:Blocks},
  {id:'workflows',title:'跨应用任务',Icon:Workflow},
  {id:'media',title:'媒体工作台',Icon:Image},
  {id:'library',title:'会话知识库',Icon:BookOpenText},
  {id:'knowledge',title:'多模态知识库',Icon:Database},
  {id:'recall',title:'项目记忆',Icon:BookMarked},
  {id:'perception',title:'桌面感知',Icon:ScanEye},
  {id:'voice',title:'语音工作台',Icon:Mic}
] as const
export type Panel=typeof workspaces[number]['id']

export function Workspaces({initial,close}:{initial:Panel;close:()=>void}){
  const [panel,select]=useState(initial),[ticks,refresh]=useState<Partial<Record<Panel,number>>>({})
  const tick=ticks[panel]??0
  const [draft,setDraft]=useState('')
  function voiceDraft(target:'perception'|'workflows',text:string){
    setDraft(text);select(target)
  }
  const dialog=useRef<HTMLDialogElement>(null)
  const strip=useRef<HTMLDivElement>(null)
  const visited=useRef(new Set([initial]))
  useEffect(()=>{
    dialog.current?.showModal()
    strip.current?.querySelector<HTMLButtonElement>('[aria-pressed=true]')?.focus()
  },[])
  useEffect(()=>{strip.current?.querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'nearest'})},[panel])
  return <dialog className="resource" aria-label="工作台" ref={dialog} onCancel={close}>
    <div className="row resource-top">
      <div className="row grow" ref={strip} role="toolbar" aria-label="切换工作台" onKeyDown={e=>{
        const vertical=matchMedia('(max-width:760px)').matches&&['ArrowUp','ArrowDown'].includes(e.key)
        if(!vertical&&!['ArrowRight','ArrowLeft','Home','End'].includes(e.key))return
        e.preventDefault()
        const tabs=Array.from(e.currentTarget.querySelectorAll('button'))
        const at=tabs.indexOf(document.activeElement as HTMLButtonElement)
        const step=vertical?4:e.key==='ArrowRight'?1:-1
        const next=e.key==='Home'?0:e.key==='End'?tabs.length-1:(at+tabs.length+step)%tabs.length
        tabs[next]?.focus()
      }}>{workspaces.map(({id,title,Icon})=>
        <button key={id} tabIndex={panel===id?0:-1} aria-pressed={id===panel} onClick={()=>{visited.current.add(id);setDraft('');select(id)}}><Icon/>{title}</button>)}</div>
      <button aria-label="刷新工作台" onClick={()=>refresh(v=>({...v,[panel]:tick+1}))}><RefreshCw/></button>
      <button aria-label="关闭工作台" onClick={close}><X/></button>
    </div>
    {visited.current.has('capabilities')&&<div hidden={panel!=='capabilities'}><Capabilities tick={ticks.capabilities??0}/></div>}
    {visited.current.has('media')&&<div hidden={panel!=='media'}><Media tick={ticks.media??0} active={panel==='media'}/></div>}
    {visited.current.has('library')&&<div hidden={panel!=='library'}><Library tick={ticks.library??0}/></div>}
    {visited.current.has('knowledge')&&<div hidden={panel!=='knowledge'}><Knowledge tick={ticks.knowledge??0} active={panel==='knowledge'}/></div>}
    {panel==='recall'&&<Recall tick={tick}/>}
    {panel==='workflows'&&<Flows tick={tick} draft={draft}/>}
    {panel==='perception'&&<Perception draft={draft}/>}
    {panel==='voice'&&<Voice tick={tick} onDraft={voiceDraft}/>}
  </dialog>
}

type Item={id:string;name:string;kind:string;trusted:boolean;enabled:boolean;description:string;tools?:string[];origin?:string}
type Service={name:string;origin:string;builtin:boolean;scope:string}
type Capabilities={items:Item[];services:Service[]}
const kinds:Record<string,string>={mcp:'MCP 服务',skill:'Skill',plugin:'插件'}
function validOrigin(value:string){
  try{
    const u=new URL(value)
    return u.protocol==='https:'&&!u.username&&!u.password&&!u.search&&!u.hash&&!/[?#\\\s]/.test(value)
  }catch{return false}
}
function Capabilities({tick}:{tick:number}){
  const [revision,reload]=useState(0)
  const [term,search]=useState(''),[kind,filter]=useState('')
  const [name,choose]=useState(''),[origin,setOrigin]=useState('')
  const [busy,setBusy]=useState(false),[error,fail]=useState(''),[confirm,ask]=useState('')
  const [replace,overwrite]=useState(false)
  const snapshot=usePoll('capabilities',()=>api<Capabilities>('capabilities'),0,tick+revision)
  const variables=usePoll('variables',()=>api<{items:{scope:string;name:string}[]}>('variables'),0,tick+revision)
  const services=snapshot.value?.services||[],items=snapshot.value?.items||[]
  const names=variables.value?.items.filter(v=>v.scope==='project'&&v.name!=='ANYSEARCH_API_KEY'&&!services.some(s=>s.builtin&&s.name===v.name))||[]
  const selected=names.find(v=>v.name===name)?.name||names[0]?.name||''
  const current=services.find(s=>s.name===selected)
  const filtered=items.filter(i=>(!kind||kind===i.kind)&&[i.name,i.description,i.id,...(i.tools||[])].join(' ').toLowerCase().includes(term.toLowerCase()))
  async function update(body:object){
    if(busy)return
    setBusy(true);fail('')
    try{
      await api('capabilities',body)
      ask('');setOrigin('');overwrite(false);reload(x=>x+1)
    }catch{fail('未能保存。请核对信任状态、变量名和服务地址，刷新后重试。')}
    finally{setBusy(false)}
  }
  return <div className="resource-layout capability-layout">
    <section className="res-pane">
      <div className="row spread"><h2>自动发现能力</h2><span className="res-tag"><ShieldCheck/>已允许 {items.filter(i=>i.enabled).length} / {items.length}</span></div>
      <p className="res-help">本机普通会话可按需发现已允许的能力。只可选择受信项目，实际调用仍遵循审批规则。关闭开关不会卸载已加载的工具。</p>
      {(snapshot.error||error)&&<p role="alert" className="risk">{error||'无法读取能力清单，请刷新重试。'}</p>}
      <div className="row res-filters"><label className="row res-search grow"><Search/><input aria-label="筛选能力" placeholder="搜索名称、说明或工具" value={term} onChange={e=>search(e.target.value)}/></label>
        <select aria-label="能力类型" value={kind} onChange={e=>filter(e.target.value)}><option value="">全部类型</option>
          {Object.entries(kinds).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></div>
      {filtered.map(item=>{
        const Icon=item.kind==='skill'?ScrollText:item.kind==='mcp'?Globe:Plug
        return <div className="res-card cap-row" key={item.id}>
          <div className="row"><span className="res-icon"><Icon/></span>
            <div className="grow"><b>{item.name}</b><div className="row"><small>{kinds[item.kind]||item.kind}</small>
              <small className={item.trusted?'good':'risk'}>{item.trusted?'已受信':'尚未受信'}</small></div></div>
            <button role="switch" aria-label={'允许自动发现 '+item.name} aria-checked={item.enabled} disabled={!item.trusted||busy}
              onClick={()=>update({action:item.enabled?'disable':'enable',id:item.id})}><span/></button>
          </div>
          {item.description&&<p>{item.description}</p>}
          {item.origin&&<small>{item.origin}</small>}
          {!!item.tools?.length&&<details><summary>{item.tools.length} 个工具</summary><code>{item.tools.join(' · ')}</code></details>}
        </div>
      })}
      {!filtered.length&&<div className="res-empty">{snapshot.value?items.length?'没有匹配的能力':'暂无可发现的能力，请先配置受信服务或 Skill。':'正在读取能力清单…'}</div>}
    </section>
    <section className="res-pane tint">
      <h2><Link2/>变量与服务</h2>
      <p className="res-help">为已保存的项目变量指定固定 HTTPS GET 地址。每次使用引用都需单独审批，宿主负责认证。请只绑定你信任的服务。</p>
      {services.map(s=><div className="res-card" key={s.name}>
        <div className="row"><LockKeyhole/><b className="grow">{s.name}</b>
          {s.builtin?<small>内置</small>:<button disabled={busy} aria-label={'解除绑定 '+s.name} onClick={()=>ask(s.name)}><Trash2/></button>}</div>
        <code>{s.origin}</code>
        {confirm===s.name&&<div className="row end"><button onClick={()=>ask('')}>取消</button><button className="risk" disabled={busy} onClick={()=>update({action:'unbind',name:s.name})}>确认解绑</button></div>}
      </div>)}
      <h3>绑定项目变量</h3>
      {!names.length?<p className="res-help">{variables.error?'读取变量失败，请刷新。':'请先通过聊天保存一个项目级变量。内置服务和 Agent 级变量不能在这里修改。'}</p>:<>
        <select aria-label="项目变量" value={selected} onChange={e=>{choose(e.target.value);overwrite(false);setOrigin('')}}>{names.map(v=><option key={v.name}>{v.name}</option>)}</select>
        <input aria-label="固定服务地址" type="url" placeholder="https://api.example.com/search" spellCheck={false} autoComplete="off" value={origin} onChange={e=>{setOrigin(e.target.value);overwrite(false)}}/>
        <small>只填固定地址，不含账号、查询参数、密钥或片段。</small>
        {current&&<label className="row risk"><input type="checkbox" checked={replace} onChange={e=>overwrite(e.target.checked)}/>确认替换现有绑定</label>}
        <button className="primary" disabled={busy||!validOrigin(origin)||!!current&&!replace} onClick={()=>update({action:'bind',name:selected,origin,...(current?{replace:true}:{})})}><Check/>保存绑定</button>
      </>}
    </section>
  </div>
}
