import {useEffect,useState} from 'react'
import {BookMarked,Check,History,Plus,Search,Trash2,X} from 'lucide-react'
import {api,usePoll} from './api'
import './recall.css'
import {AliasEditor,Provenance,Transfer} from './transfer'
import type {ImportGroup,LinkInfo} from './transfer'

type Fact=LinkInfo&{key:string;text:string;sha256:string;origin:string;session?:string;updated_at:number;revision?:number;versions?:number;
  helpful?:number;wrong?:number;pinned?:boolean;uses?:number;confidence?:number;restored_from?:number|null}
type Pending=Fact&{id:string;conflict:boolean;previous_sha256:string|null;previous_text?:string;previous_revision?:number|null;overlap?:{key:string;text:string;revision:number}}
type Settings={enabled:boolean;knowledge:boolean;suggest:boolean}
type Snapshot=Settings&{imports?:ImportGroup[];items:Fact[];pending:Pending[];total:number;pending_total:number}
export type Evidence={label?:string;revision?:number;confidence?:number;kind:'memory'|'knowledge';key:string;sha256:string;session?:string;page?:number;index?:number;method?:string;source_id?:string;version?:string}
type Preview={sources:(Evidence&{text:string})[];reason?:string}
const origins:Record<string,string>={owner:'手动添加',plugin:'插件建议',merge:'合并',success:'成功经验',correction:'更正',
  transfer:'迁入建议',workflow_recovery:'跨应用修复',workflow_verified:'跨应用核验',plugin_success:'插件经验',plugin_correction:'插件更正',verified:'测试通过',recovery:'修复后通过'}
const origin=(v:Fact)=>v.restored_from?'恢复自版本 '+v.restored_from:v.origin==='chat'?'会话 '+v.session:origins[v.origin]||v.origin
type Submit=(body:Record<string,unknown>,message?:string,second?:string)=>Promise<void>
function Versions({fact,send,busy}:{fact:Fact;send:Submit;busy:boolean}){
  const [open,toggle]=useState(false),[target,restore]=useState<number>()
  const {value,error}=usePoll(open?'history:'+fact.key:'',()=>api<{versions:(Fact&{current:boolean})[]}>('recall',{action:'history',key:fact.key}),0)
  return <>
    <div className="lr-meta">
      <small>版本 {fact.revision} · 引用 {fact.uses} 次 · 有用 {fact.helpful} · 有误 {fact.wrong}</small>
      <button disabled={busy} onClick={()=>send({action:'pin',key:fact.key,revision:fact.revision,pinned:!fact.pinned})}>{fact.pinned?'取消固定':'固定记忆'}</button>
      <button disabled={busy} onClick={()=>{toggle(!open);restore(undefined)}}>{open?'收起版本':'历史版本 · '+fact.versions}</button>
    </div>
    {!!fact.wrong&&<p className="lr-warning">此版本收到错误反馈，已停止自动引用。可在原回答撤销反馈或核对新建议。</p>}
    {open&&<div className="lr-history">{error&&<p>未能读取，请刷新。</p>}
      {value?.versions.map(row=><section key={row.revision}>
        <div className="row spread"><small>版本 {row.revision} · {origin(row)} · {row.current?'生效中':'已归档'}{row.wrong?' · 有误':''}</small>
          {!row.current&&<button className="outline" disabled={busy} onClick={()=>{
            if(target!==row.revision){restore(row.revision);return}
            restore(undefined)
            void send({action:'restore',key:fact.key,revision:row.revision,current_revision:fact.revision},'已按所选内容创建新版本。')
          }}>{target===row.revision?'确认恢复为新版本':'恢复此版'}</button>}</div>
        <p>{row.text}</p>
      </section>)}</div>}
  </>
}

function Related({item,busy,send}:{item:Pending;busy:boolean;send:Submit}){
  const [text,edit]=useState<string>()
  const match=item.overlap||(item.previous_revision?{key:item.key,text:item.previous_text||'',revision:item.previous_revision}:undefined)
  if(!match)return null
  return <div className="lr-related">
    {item.overlap&&<><small>可能相关 · {match.key}</small><p>{match.text}</p></>}
    {text===undefined?<button className="outline" disabled={busy} onClick={()=>edit([match.text,item.text].join('\n'))}>编辑合并内容</button>:<>
      <label>合并至「{match.key}」<textarea value={text} onChange={e=>edit(e.target.value)} rows={4}/></label>
      <div className="row"><button disabled={busy||!text.trim()} onClick={()=>send({action:'merge',id:item.id,
        key:match.key,revision:match.revision,text:text.trim()},'已合并为新版本。')}>确认合并</button>
        <button disabled={busy} onClick={()=>edit(undefined)}>取消合并</button></div></>}
  </div>
}
const options:[keyof Settings,string,string][]=[
  ['enabled','跨会话记忆','只在本项目的本机单人问答中检索。关闭后保留已存资料。'],
  ['suggest','收集记忆建议','从你主动表达的偏好或“请记住”中提取，确认前不采用。'],
  ['knowledge','引用知识库','同时检索本机索引，嵌入模型离线时使用关键词。']]
export const sourceLabel=(e:Evidence)=>[e.kind==='memory'?'记忆':'资料',e.key,e.revision?'版本 '+e.revision:'',e.page?'第 '+e.page+' 页':'',e.index?'第 '+e.index+' 段':'',
  e.session?'会话 '+e.session:'',e.method==='lexical'?'关键词':e.method==='hybrid'?'混合检索':''].filter(Boolean).join(' · ')

export function Recall({tick}:{tick:number}){
  const [rev,refresh]=useState(0),[busy,lock]=useState(false),[note,tell]=useState('')
  const [title,name]=useState(''),[text,edit]=useState(''),[query,ask]=useState('')
  const [result,preview]=useState<Preview>(),[confirm,verify]=useState(''),[add,form]=useState(false)
  const info=usePoll('recall',()=>api<Snapshot>('recall',{action:'status'}),0,tick+rev)
  const data=info.value
  useEffect(()=>{verify('');preview(undefined)},[tick])
  async function send(body:Record<string,unknown>,message='',second=''){
    if(busy)return
    if(second&&confirm!==second){verify(second);return}
    verify('');lock(true);tell('');preview(undefined)
    try{
      if(body.action==='preview')preview(await api<Preview>('recall',body))
      else {
        await api<Snapshot>('recall',body)
        if(body.action==='propose'){form(false);edit('');name('')}
        tell(message);refresh(v=>v+1)
      }
    }catch{tell('未保存。请检查敏感内容、模型和数据版本，刷新后再核对。');refresh(v=>v+1)}
    finally{lock(false)}
  }
  if(!data)return <div className="res-pane res-empty">{info.error?'无法读取本项目记忆。':'正在读取项目记忆…'}</div>
  return <div className="recall-grid">
    <section className="res-pane tint">
      <h2><BookMarked/>项目记忆</h2>
      {options.map(([field,title,tip])=><div key={field} className="r-option"><div className="row spread">
        <b>{title}</b><button role="switch" aria-label={title} aria-checked={data[field]} disabled={busy}
          onClick={()=>send({action:'configure',enabled:data.enabled,suggest:data.suggest,knowledge:data.knowledge,[field]:!data[field]})}><span/></button>
      </div><small>{tip}</small></div>)}
      <p className="res-help">命中后仅发送至本机 Qwen4，本轮不调用工具。保存的条目与历史对话分别管理。</p>
      <button disabled={busy||(!data.items.length&&!data.pending.length)} className="risk" onClick={()=>send({action:'clear',confirm:true},'已清除本项目记忆和待确认项。','all')}>
        <Trash2/>{confirm==='all'?'确认清除所有记忆及建议':'清除项目记忆'}</button>
    </section>
    <section className="res-pane">
      <div className="row spread"><h2>待确认 <small>{data.pending_total}</small></h2>
        <button className="outline" onClick={()=>form(!add)}>{add?<X/>:<Plus/>}{add?'收起':'新增建议'}</button></div>
      {add&&<form className="res-card" onSubmit={e=>{e.preventDefault();void send({action:'propose',key:title.trim(),text:text.trim()},'请在待确认列表核对内容。')}}>
        <label>主题<input value={title} maxLength={100} placeholder="例如，项目部署区域" onChange={e=>name(e.target.value)}/></label>
        <label>记忆内容<textarea rows={3} value={text} maxLength={2048} onChange={e=>edit(e.target.value)}/></label>
        <button className="primary" disabled={busy||!title.trim()||!text.trim()}>提交建议</button>
      </form>}
      {note&&<p role="status">{note}</p>}
      {!data.pending.length&&!add&&<p className="res-help">暂无建议。可以手动添加，或在启用记忆建议后向本机模型说「请记住，项目主色是青蓝色」。</p>}
      {data.pending.map(item=><div className="res-card" key={item.id}>
        <div className="row spread"><b>{item.key}</b><small>{origin(item)}</small></div>
        {item.conflict&&<div className="r-old"><small>将替换已存内容</small><p>{item.previous_text}</p></div>}
        <p>{item.text}</p><Provenance item={item}/>
        <Related key={String(item.previous_revision)+':'+item.overlap?.revision} item={item} busy={busy} send={send}/>
        <div className="row">
          <button className="primary" disabled={busy} onClick={()=>send({action:'accept',id:item.id,previous_sha256:item.previous_sha256,...(item.previous_revision!==undefined?{previous_revision:item.previous_revision}:{})},'已记住。',item.conflict?item.id:'')}>
            <Check/>{!item.conflict?'确认记住':confirm===item.id?'确认替换':'替换旧记忆'}</button>
          <button disabled={busy} onClick={()=>send({action:'dismiss',id:item.id},'已忽略建议。')}>忽略</button>
        </div>
      </div>)}
      <h2 className="r-heading"><History/>已记住 <small>{data.total}</small></h2>
      {data.items.map(item=><div key={item.key+':'+item.revision+':'+tick} className="r-fact">
        <div className="row spread"><b>{item.key}</b><button className="risk" disabled={busy}
          onClick={()=>send({action:'forget',key:item.key,sha256:item.sha256,...(item.revision!==undefined?{revision:item.revision}:{})},'已忘记该主题及其待确认建议。','forget:'+item.key+':'+item.sha256)}>
          {confirm==='forget:'+item.key+':'+item.sha256?'确认忘记':'忘记'}</button></div><p>{item.text}</p>
        <small>{origin(item)} · {new Date(item.updated_at*1000).toLocaleString()} · {item.sha256.slice(0,8)}</small>
        <Provenance item={item}/>
        {item.revision!=null&&<AliasEditor key={String(item.aliases)} item={item} send={send} busy={busy}/>}
        {item.revision!=null&&<Versions fact={item} send={send} busy={busy}/>}
      </div>)}
    </section>
    <section className="res-pane tint">
      <h2><Search/>试查记忆</h2><p className="res-help">预览这个问题可能用到的依据，不创建对话。</p>
      <form onSubmit={e=>{e.preventDefault();void send({action:'preview',query:query.trim()})}}>
        <textarea aria-label="试查问题" disabled={busy} value={query} maxLength={4096} rows={3} onChange={e=>{ask(e.target.value);preview(undefined)}}/>
        <button disabled={busy||!query.trim()} className="outline">预览依据</button>
      </form>
      {result&&!result.sources.length&&<p className="res-help">暂无匹配内容。</p>}
      {result?.sources.map((r,i)=><div className="res-card" key={i}><small>{sourceLabel(r)}</small><p>{r.text}</p></div>)}
      <Transfer key={rev+':'+tick} items={data.items} groups={data.imports||[]} busy={busy} send={send} confirm={confirm}/>
    </section>
  </div>
}
