import {useState} from 'react'
import {api} from './api'
import './transfer.css'

type Workflow={id:string;sha256:string;tool:string;code?:string;fix:string;verify:string}
export type LinkInfo={aliases?:string[];transfer_sha256?:string;transfer_source?:string;evidence?:Workflow}
type Topic={key:string;revision?:number;wrong?:number;text:string}&LinkInfo
export type ImportGroup={sha256:string;source:string;pending:number;active:number;archived:number}
type Bundle={source:string;sha256:string;items:{key:string;text:string;revision:number}[]}
type Review={sha256:string;source:string;items:(Bundle['items'][number]&{conflict:boolean;previous_text?:string})[]}
type Send=(body:Record<string,unknown>,message?:string,second?:string)=>Promise<void>

export function Provenance({item}:{item:LinkInfo}){
  const proof=item.evidence
  if(item.transfer_sha256)return <small>来源项目 {item.transfer_source?.slice(0,8)} · 迁移包 {item.transfer_sha256.slice(0,12)}</small>
  if(!proof)return null
  return <details className="rc-proof">
    <summary>核对工作流依据</summary>
    <p>记录 {proof.id} · {proof.tool}{proof.code?' 出现 '+proof.code+'，更正后重新写入':' 已写入'} · {proof.verify} 复验</p>
    <small>回执摘要 {proof.sha256}</small>
  </details>
}

export function AliasEditor({item,send,busy}:{item:Topic;send:Send;busy:boolean}){
  const [open,toggle]=useState(false),[value,edit]=useState('')
  const current=item.aliases||[]
  const next=value.split(/[,，\n]/).map(k=>k.trim()).filter(Boolean)
  return <div className="rc-alias">
    {current.length>0&&<small>同义名称 · {current.join('、')}</small>}
    <button disabled={busy} onClick={()=>{edit(current.join('，'));toggle(!open)}}>{open?'收起别名':'编辑别名'}</button>
    {open&&<>
      <label>别名<input value={value} onChange={e=>edit(e.target.value)} placeholder="多个名称用逗号隔开"/></label>
      <small>此版本最多 8 个名称，每个 2–60 字。留空保存可移除。</small>
      <button className="outline" disabled={busy||next.length>8||next.some(k=>k.length<2||k.length>60)}
        onClick={()=>void send({action:'aliases',key:item.key,revision:item.revision,aliases:next},'已更新本版别名。')}>保存别名</button>
    </>}
  </div>
}

function select(choices:string[],key:string){
  return choices.includes(key)?choices.filter(k=>k!==key):[...choices,key]
}

export function Transfer({items,groups,busy,send,confirm}:{
  items:Topic[];groups:ImportGroup[];busy:boolean;send:Send;confirm:string
}){
  const [outbound,pick]=useState<string[]>([]),[raw,edit]=useState(''),[incoming,choose]=useState<string[]>([])
  const [prepared,stage]=useState<{view:Review;bundle:Bundle}>(),[open,expand]=useState(false)
  const [note,notify]=useState(''),[loading,lock]=useState(false),[exported,write]=useState('')
  const disabled=busy||loading
  const keys=items.filter(k=>!k.wrong&&k.revision)
  async function exportSelection(){
    lock(true);notify('');write('')
    try{
      const picks=keys.filter(k=>outbound.includes(k.key)).map(({key,revision})=>({key,revision}))
      const value=await api<{bundle:Bundle}>('recall',{action:'export_selected',picks})
      write(JSON.stringify(value.bundle))
    }catch{notify('导出失败。请核对所选条目和版本。')}
    finally{lock(false)}
  }
  async function check(){
    lock(true);stage(undefined);choose([]);notify('')
    try{
      const bundle=JSON.parse(raw) as Bundle
      const view=await api<Review>('recall',{action:'preview_import',bundle})
      if(view.sha256!==bundle.sha256)throw Error()
      stage({bundle,view})
    }catch{notify('请核对迁移包格式、来源、正文和摘要。')}
    finally{lock(false)}
  }
  return <div className="rc-transfer">
    <h3>跨项目迁移</h3>
    <p className="res-help">迁移包为明文。请只选择有权转移的内容，接收方需逐项核对。</p>
    <details onToggle={event=>{expand(event.currentTarget.open);if(!event.currentTarget.open){pick([]);write('')}}}>
      <summary>导出已确认记忆</summary>
      {open&&keys.map(k=><label key={k.key} className="rc-choice"><input type="checkbox"
        disabled={disabled||outbound.length>=12&&!outbound.includes(k.key)}
        checked={outbound.includes(k.key)} onChange={()=>{pick(select(outbound,k.key));write('')}}/>
        <span>{k.key} · v{k.revision}<small>{k.text}</small></span></label>)}
      {!keys.length&&<p>暂无可导出的生效条目。</p>}
      <button className="outline" onClick={exportSelection} disabled={disabled||!outbound.length}>生成迁移包 · {outbound.length}/12</button>
      {exported&&<label>复制到目标项目<textarea rows={4} readOnly aria-label="导出内容" value={exported} onFocus={e=>e.target.select()}/></label>}
    </details>
    <details>
      <summary>预览并导入</summary>
      <textarea aria-label="迁移包 JSON" placeholder="粘贴来自其他项目的 JSON" rows={3} disabled={disabled}
        value={raw} onChange={e=>{edit(e.target.value);stage(undefined);choose([]);notify('')}}/>
      <button className="outline" onClick={check} disabled={disabled||!raw.trim()}>核对迁移包</button>
      {prepared&&<>
        <small>来源 {prepared.view.source.slice(0,8)} · 摘要 {prepared.view.sha256}</small>
        {prepared.view.items.map(k=><label key={k.key} className="rc-choice">
          <input type="checkbox" checked={incoming.includes(k.key)} disabled={disabled} onChange={()=>choose(select(incoming,k.key))}/>
          <span>{k.key} · v{k.revision}
           {k.conflict&&<small className="lr-warning">同名冲突，当前内容为 {k.previous_text}</small>}
           <small>{k.text}</small></span></label>)}
        <button className="primary" disabled={disabled||!incoming.length}
          onClick={()=>void send({action:'import_selected',bundle:prepared.bundle,sha256:prepared.view.sha256,keys:incoming},
            '已核对所选内容。新建议仍需采用，相同正文会跳过。')}>所选加入待核对 · {incoming.length}</button>
      </>}
    </details>
    {groups.map(g=><details key={g.sha256}>
      <summary>迁入 · {g.sha256.slice(0,12)}</summary>
      <small>项目 {g.source.slice(0,8)} · 候选 {g.pending} · 生效 {g.active} · 归档 {g.archived}</small>
      <p>撤回会移除本包的候选和版本。曾覆盖的本机内容会恢复，后续独立编辑保留。</p>
      <button className="risk" disabled={disabled}
        onClick={()=>void send({action:'revoke_import',sha256:g.sha256},'已撤回该迁移包。','revoke:'+g.sha256)}>
        {confirm==='revoke:'+g.sha256?'确认撤回该包':'撤回迁移包'}</button>
    </details>)}
    {note&&<p className="risk" role="status">{note}</p>}
  </div>
}
