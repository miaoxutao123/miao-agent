import {useEffect,useRef,useState} from 'react'
import {createPortal} from 'react-dom'
import {Columns2,X} from 'lucide-react'
import {api,TreeDiff,usePoll} from './api'
import {cost,Patch} from './studio'

type Usage={model_calls:number;metered_calls:number;priced_calls:number;cost_micros:number|null;total_tokens:number|null}
type Candidate={usage?:Usage;id:string;rank:number;model:string;patch_sha256:string|null;duplicate_of:string|null;semantic_of?:string|null;
  reason:string;test:string;review:string;changed_lines:number|null}
export type Contest={selected:string|null;distinct:number;duplicates:number;ranked:Candidate[];
  decision?:{action:'append'|'stop';reason:string;remaining_calls:number|null;remaining_tokens:number|null};
  totals?:{calls:number;tokens:number|null}}
const reasons:Record<string,string>={verified:'已有合格补丁',limit:'候选数量已达上限',call_budget:'调用额度不足',
  token_budget:'Token 额度不足',unmetered:'用量未计量',retry:'尚缺合格补丁',incomplete:'证据不完整'}
const amount=(n?:number|null)=>n==null?'—':n.toLocaleString()
export function Budget({result:{decision:d,totals:t}}:{result:Contest}){
  if(!d)return null
  return <div className="decision">
    <b>{d.action==='append'?'建议再试一份':'建议停止'} · {reasons[d.reason]||d.reason}</b>
    {t&&<small>已用 {amount(t.calls)} 次调用 · {amount(t.tokens)} Token</small>}
    {(d.remaining_calls!=null||d.remaining_tokens!=null)&&<small>剩余 {amount(d.remaining_calls)} 次调用 · {amount(d.remaining_tokens)} Token</small>}
  </div>
}

function Pane({index,rows,choice,update}:{index:number;rows:Candidate[];choice:string[];update:(ids:string[])=>void}){
  const row=rows.find(r=>r.id===choice[index])!
  const path='runs/'+row.id+'/isolation'
  const {value,error}=usePoll(path,()=>api<TreeDiff>(path),0)
  return <article>
    <select aria-label={index?'右侧候选':'左侧候选'} value={row.id}
      onChange={e=>update(choice.map((id,i)=>i===index?e.target.value:id))}>
      {rows.map(r=><option key={r.id} disabled={choice[1-index]===r.id} value={r.id}>#{r.rank}　{r.model} · {r.id.slice(0,10)}</option>)}
    </select>
    <small>排名时　{row.changed_lines??'—'} 行改动 · 摘要 {row.patch_sha256?.slice(0,12)||'—'}</small>
    <small>测试 {row.test==='pass'?'通过':row.test==='fail'?'失败':'未知'} · 复核 {row.review==='pass'?'通过':row.review==='changes_requested'?'需修改':'未知'}</small>
    {row.usage&&<div className="pair-cost">
      <b>{row.usage.model_calls} 次调用</b>　{amount(row.usage.total_tokens)} Token　·　{row.usage.cost_micros==null?'未计价':'费用 '+cost(row.usage.cost_micros)}
      <small>有用量回执 {row.usage.metered_calls} 次 · 有费用回执 {row.usage.priced_calls} 次</small>
    </div>}
    {error&&<p className="notice" role="alert">{error}</p>}
    {!error&&!value&&<p>正在读取差异…</p>}
    {value&&<>
      {(value.published||value.files.some(f=>!f.eligible))&&<p className="notice">副本或源文件状态已变，请重新核对。</p>}
      {value.truncated&&<p className="notice">差异预览已截断</p>}
      {value.diff?<Patch text={value.diff}/>:<p>没有可展示的差异</p>}
    </>}
  </article>
}

function Comparison({result,close}:{result:Contest;close:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null)
  const rows=result.ranked
  const second=rows.slice(1).find(r=>!r.semantic_of&&!r.duplicate_of)||rows[1]
  const [choice,update]=useState([rows[0].id,second.id])
  const [a,b]=choice.map(id=>rows.find(r=>r.id===id)!)
  const identical=a.patch_sha256&&a.patch_sha256===b.patch_sha256
  const equivalent=(a.semantic_of||a.duplicate_of||a.id)===(b.semantic_of||b.duplicate_of||b.id)
  useEffect(()=>{dialog.current?.showModal()},[])
  return createPortal(<dialog ref={dialog} className="pair-view" aria-label="并排审查补丁" onCancel={close}>
    <div className="row spread"><h3><Columns2/>并排审查补丁</h3>
      <button onClick={close} aria-label="关闭并排审查"><X/></button></div>
    <p>{identical?'两份补丁字节相同':equivalent?'完整语法树一致，仍需结合测试判断行为':'未确认等价'}　·　当前差异相对原始基线，只读预览</p>
    <div className="patch-pair">{[0,1].map(i=><Pane key={i} index={i} rows={rows} choice={choice} update={update}/>)}</div>
    <Budget result={result}/>
  </dialog>,document.body)
}

export function ReviewPair({result}:{result:Contest}){
  const [open,toggle]=useState(false)
  return <>
    <button className="outline" onClick={()=>toggle(true)}><Columns2/>并排审查</button>
    {open&&<Comparison result={result} close={()=>toggle(false)}/>}
  </>
}
