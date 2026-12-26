import {useEffect,useRef,useState} from 'react'
import {ArrowUp,BookOpenText,ChevronLeft,ChevronRight,GitBranch,MessageCircle,Paperclip,Search,Trash2,Upload,X} from 'lucide-react'
import {api,checkPublicInput,importAsset,usePoll} from './api'
import {Formatted} from './markdown'

type Conversation={id:string;source:string;title:string;snippet:string;branch:string;branches:number;attachments:number;count:number}
type Results={items:Conversation[];mode:string;total:number}
type Attachment={id:string;name:string;size?:number;preview:boolean}
type Excerpt={index:number;role:string;text:string;ref:string}
type Detail={id:string;title:string;branch:string;branches:{id:string;label:string;current:boolean}[];excerpts:Excerpt[];attachments:Attachment[];total:number}
type Pick={id:string;branch:string;index:number}
type Citation=Pick&{title:string}
type Turn={question:string;answer:string;model:string;citations:Citation[]}
const request=<T,>(action:string,fields:object)=>api<T>('library',{action,...fields})
const key=({id,branch,index}:Pick)=>[id,branch,index].join('/')
const roles:Record<string,string>={assistant:'助手',user:'用户',human:'用户'}
const pageSize=20

function Pages({offset,total,turn}:{offset:number;total:number;turn:(value:number)=>void}){
  return total>pageSize?<div className="row spread res-pages">
    <button disabled={!offset} aria-label="上一页" onClick={()=>turn(offset-pageSize)}><ChevronLeft/></button>
    <small>{offset+1}–{Math.min(offset+pageSize,total)} / {total}</small>
    <button disabled={offset+pageSize>=total} aria-label="下一页" onClick={()=>turn(offset+pageSize)}><ChevronRight/></button>
  </div>:null
}
function AttachmentPreview({item,id,branch}:{item:Attachment;id:string;branch:string}){
  const [open,show]=useState(false)
  const preview=usePoll(open?item.id:'',()=>request<{text:string;truncated:boolean}>('attachment',{id,branch,attachment:item.id}),0)
  return <div><button disabled={!item.preview} aria-expanded={open} onClick={()=>show(!open)}><Paperclip/>{item.name}
    <small>{item.preview?open?'收起':'查看附件':'仅文件名'}</small></button>
    {open&&<pre>{preview.value?preview.value.text+(preview.value.truncated?'\n… 内容已截断':''):preview.error?'无法读取附件':'读取中…'}</pre>}</div>
}

export function Library({tick}:{tick:number}){
  const [revision,reload]=useState(0)
  const [term,type]=useState(''),[semantic,toggle]=useState(false)
  const [search,find]=useState({q:'',semantic:false,offset:0})
  const [selected,choose]=useState<{id:string;branch:string}>()
  const [offset,page]=useState(0),[confirm,ask]=useState(false)
  const [picks,pick]=useState<Citation[]>([]),[question,edit]=useState(''),[turns,append]=useState<Turn[]>([])
  const [busy,work]=useState(''),[note,notify]=useState(''),[problem,fail]=useState('')
  const source=useRef<HTMLDivElement>(null),transcript=useRef<HTMLDivElement>(null)
  const list=usePoll(JSON.stringify(search),()=>request<Results>('search',{...search,limit:pageSize}),0,tick+revision)
  const first=list.value?.items[0]
  const id=selected?.id||first?.id||'',branch=selected?.branch||first?.branch||''
  const detail=usePoll(id?[id,branch,offset].join('/'):'',()=>request<Detail>('read',{id,branch,offset,limit:pageSize}),0,tick+revision)
  const doc=detail.value
  useEffect(()=>{if(source.current)source.current.scrollTop=0},[doc?.id,doc?.branch,offset])
  useEffect(()=>{if(transcript.current)transcript.current.scrollTop=transcript.current.scrollHeight},[turns])
  function select(next?:{id:string;branch:string}){choose(next);page(0);ask(false)}
  function browse(next:typeof search){select();find(next)}
  function togglePick(c:Citation){
    pick(prev=>prev.some(v=>key(v)===key(c))?prev.filter(v=>key(v)!==key(c)):prev.length<8?[...prev,c]:prev)
  }
  async function act(action:'import'|'forget'|'chat'|'search'){
    if(busy)return
    work(action);fail('');notify('')
    try{
      if(action==='search'){
        const q=term.trim()
        if(q&&!await checkPublicInput(q)){fail('搜索词可能含有敏感信息，请移除后再试。');return}
        browse({q,semantic:!!q&&semantic,offset:0})
      }else if(action==='import'){
        const data=await importAsset<{imported:number;skipped:number}>('library')
        if(!data)return
        notify('已导入 '+data.imported+' 条，跳过 '+data.skipped+' 条。')
        type('');toggle(false);browse({q:'',semantic:false,offset:0});reload(n=>n+1)
      }else if(action==='forget'){
        await request('forget',{id})
        pick(prev=>prev.filter(v=>v.id!==id));append([]);browse({...search,offset:0});reload(n=>n+1)
      }else{
        const text=question.trim()
        if(!text||!picks.length)return
        if(!await checkPublicInput(text)){fail('问题可能含有敏感信息，请移除后再试。');return}
        const reply=await request<{answer:string;model:string}>('chat',{
          picks:picks.map(({id,branch,index})=>({id,branch,index})),question:text,
          turns:turns.slice(-3).map(({question,answer})=>({question,answer:answer.slice(0,1200)}))
        })
        append(prev=>[...prev,{...reply,question:text,citations:picks}]);edit('')
      }
    }catch{fail(({import:'导入失败，请核对文件格式和大小。',forget:'未能移除会话，请刷新后重试。',
      chat:'未收到本机模型的回答。请检查服务及所选引用。',search:'无法检查搜索词，请确认服务在线。'})[action])}
    finally{work('')}
  }
  const ready=!!picks.length&&!!question.trim()&&!busy
  return <div className="resource-layout library-layout">
    <section className="res-pane tint library-index">
      <div className="row spread"><h2>历史会话</h2><button className="outline" disabled={!!busy} onClick={()=>act('import')}><Upload/>导入</button></div>
      <p className="res-help">ChatGPT 或 Claude 导出文件<br/>ZIP、JSON · 最大 32 MB</p>
      <form className="row res-search" onSubmit={e=>{e.preventDefault();act('search')}}>
        <input aria-label="检索历史会话" placeholder="查找会话和分支" value={term} onChange={e=>type(e.target.value)} spellCheck={false} autoComplete="off"/>
        <button disabled={!!busy} aria-label="搜索知识库"><Search/></button>
      </form>
      <label className="row"><input type="checkbox" checked={semantic} onChange={e=>toggle(e.target.checked)}/>本机语义检索</label>
      {note&&<p role="status" className="good">{note}</p>}
      <div className="row spread res-count"><small>{list.value?.total||0} 条会话</small>
        <small>{list.value?.mode==='local_qwen4'?'本机 Qwen4':search.q?'关键词检索':'最近导入'}</small></div>
      <div className="library-results">
        {list.value?.items.map(row=><button key={row.id} className="res-entry" aria-pressed={row.id===id} onClick={()=>select({id:row.id,branch:row.branch})}>
          <b className="cut">{row.title||'未命名会话'}</b>
          <span className="res-snippet">{row.snippet}</span>
          <small>{row.source==='claude'?'Claude':'ChatGPT'} · {row.branches} 个分支 · {row.count} 段</small>
        </button>)}
        {!first&&<div className="res-empty">{list.error?'读取失败，请刷新重试。':!list.value?'正在检索…':search.q?'未检索到相关会话':'选择导出文件，建立本机索引。'}</div>}
      </div>
      <Pages offset={search.offset} total={list.value?.total||0} turn={offset=>browse({...search,offset})}/>
    </section>
    <section className="res-pane library-doc">
      {doc?<><div className="row spread"><h2>{doc.title||'未命名会话'}</h2>
        <button aria-label="移除会话" disabled={!!busy} onClick={()=>ask(true)}><Trash2/></button></div>
        {confirm&&<div className="row res-warning">移除本机会话及分支？<button onClick={()=>ask(false)}>取消</button>
          <button className="risk" disabled={!!busy} onClick={()=>act('forget')}>确认移除</button></div>}
        <div className="row res-branch"><GitBranch/><select aria-label="历史分支" value={doc.branch} onChange={e=>select({id,branch:e.target.value})}>
          {doc.branches.map(b=><option key={b.id} value={b.id}>{b.label}{b.current?' · 当前':''}</option>)}</select>
          <small>{doc.total} 段</small></div>
        <div ref={source} className="library-excerpts">
          {doc.attachments?.map(item=><AttachmentPreview key={item.id} item={item} id={id} branch={doc.branch}/>)}
          {doc.excerpts.map(s=>{
            const c={id,branch:doc.branch,index:s.index,title:doc.title}
            const checked=picks.some(p=>key(p)===key(c))
            return <label key={s.ref} className="res-excerpt" data-selected={checked}>
              <span className="row"><b>{roles[s.role]||s.role}</b><small className="grow">#{s.index}</small>
                <input type="checkbox" aria-label={'引用片段 '+s.index} checked={checked}
                  disabled={!!busy||!checked&&picks.length>=8} onChange={()=>togglePick(c)}/>{checked?'已引用':'引用'}</span>
              <span>{s.text}</span>
            </label>
          })}
        </div>
        <Pages offset={offset} total={doc.total} turn={page}/>
      </>:<div className="res-empty"><BookOpenText/><p>{detail.error?'读取片段失败，请刷新。':id?'读取中…':'在左侧选择一条历史会话。'}</p></div>}
    </section>
    <section className="res-pane tint library-chat">
      <div className="row spread"><h2><MessageCircle/>引用续聊</h2>
        <button disabled={!!busy||!turns.length&&!picks.length&&!question} onClick={()=>{pick([]);append([]);edit('');fail('')}}>清空</button></div>
      <p className="res-help">跨会话、跨分支引用，已选 {picks.length} / 8 段。提问时将所选片段及最近三轮问答发给本机模型。本页关闭后问答不保留。</p>
      <div className="res-citations">{picks.map(c=><div className="row" key={key(c)}>
        <button className="cut grow" title={c.title+' · '+c.branch} onClick={()=>{select(c);page(Math.floor((c.index-1)/pageSize)*pageSize)}}>{c.title} · #{c.index}</button>
        <button aria-label={'移除片段 '+c.index} disabled={!!busy} onClick={()=>togglePick(c)}><X/></button>
      </div>)}</div>
      <div ref={transcript} className="res-turns">
        {turns.map((turn,i)=><div key={i}><div className="res-question">{turn.question}</div><small>{turn.model} · {turn.citations.length} 段引用</small>
          <Formatted text={turn.answer}/></div>)}
        {!turns.length&&<div className="res-empty">{picks.length?'输入问题，比较各段内容或继续之前的讨论。':'在会话原文旁勾选「引用」。'}</div>}
      </div>
      {problem&&<p role="alert" className="risk">{problem}</p>}
      <div className="res-compose">
        <textarea aria-label="引用问题" placeholder="结合所选片段提问…" maxLength={1200} disabled={!!busy} spellCheck={false} autoComplete="off"
          value={question} onChange={e=>edit(e.target.value)} onKeyDown={e=>{if(e.ctrlKey&&e.key==='Enter'&&ready)act('chat')}}/>
        <div className="row spread"><small>{busy==='chat'?'本机模型回答中…':'Ctrl + Enter'}</small>
          <button className="primary" disabled={!ready} aria-label="发送引用问题" onClick={()=>act('chat')}><ArrowUp/></button></div>
      </div>
    </section>
  </div>
}
