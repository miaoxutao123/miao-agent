import {createContext,ReactNode,useContext,useEffect,useRef,useState} from 'react'
import {ArrowLeft, Braces, FileCode2, Search, X} from 'lucide-react'
import {api,usePoll} from './api'

type Point={path:string;line:number;column:number}
type Location=Point & {end_line:number;end_column:number;snippet:string}
type Diagnostic=Point & {severity:string;message:string;source:string;code:string}
type Semantic=Point & {
  language:string;server:string;available:boolean;reason:string|null;hover:string
  definitions:Location[];references:Location[];diagnostics:Diagnostic[]
  diagnostics_ready:boolean;truncated:boolean
}
type Tab='definitions'|'references'|'diagnostics'
const start:Point={path:'',line:1,column:1}

export function tokenPosition(item:{path:string;line:number;snippet:string},query?:string):Point{
  const name=query?.split(/\.|::/).at(-1)
  const line=item.snippet?.split('\n',1)[0]||''
  const index=name?line.indexOf(name):-1
  return {path:item.path,line:item.line,column:index<0?1:Array.from(line.slice(0,index)).length+1}
}

const OpenLocation=createContext<((p:Point)=>void)|null>(null)

export function Locator({point,children}:{point?:Point;children:ReactNode}){
  const open=useContext(OpenLocation)
  if(!open)return <code>{children}</code>
  return <button type="button" className="locate" title="通过语言服务查看定义、引用和诊断"
    onClick={()=>open(point||start)}>
    {point?<><FileCode2/><code>{children}</code></>:<><Braces/>{children}</>}
  </button>
}

export function LocationProvider({runId,disabled,children}:{runId?:string;disabled?:boolean;children:ReactNode}){
  const [initial,set]=useState<Point>()
  return <OpenLocation.Provider value={disabled?null:set}>
    {children}
    {initial&&<LanguageDialog initial={initial} runId={runId} close={()=>set(undefined)}/>}
  </OpenLocation.Provider>
}

function LanguageDialog({initial,runId,close}:{initial:Point;runId?:string;close:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null)
  const [point,set]=useState(initial)
  const [history,setHistory]=useState<Point[]>(initial.path?[initial]:[])
  const [tab,select]=useState<Tab>('definitions')
  const current=history.at(-1)
  const params=new URLSearchParams()
  if(current){
    params.set('path',current.path)
    params.set('line',String(current.line))
    params.set('column',String(current.column))
    if(runId)params.set('run_id',runId)
  }
  const url=current?'project/lsp?'+params:''
  const {value,error}=usePoll(url,()=>api<Semantic>(url),0,history.length)
  useEffect(()=>{dialog.current?.showModal()},[])

  function visit({path,line,column}:Point,back=false){
    const next={path:path.trim(),line,column}
    set(next)
    setHistory(back?history.slice(0,-1):[...history,next])
    select('definitions')
  }

  return <dialog ref={dialog} onClose={close} aria-label="语义定位" className="language">
    <div className="row spread">
      <h3><Braces/>语义定位 <small>{runId?'隔离工作树 · 当前版本':'当前工作区'}</small></h3>
      <button aria-label="关闭定位" onClick={()=>dialog.current?.close()}><X/></button>
    </div>
    <form onSubmit={e=>{e.preventDefault();visit(point)}}>
      {history.length>1&&<button type="button" aria-label="上一处" title="上一处" onClick={()=>visit(history.at(-2)!,true)}><ArrowLeft/></button>}
      <input type="text" aria-label="定位文件" autoFocus placeholder="相对路径，如 src/main.ts"
        required value={point.path} onChange={e=>set({...point,path:e.target.value})}/>
      <label>行<input type="number" min={1} required value={point.line||''} onChange={e=>set({...point,line:Number(e.target.value)})}/></label>
      <label>列<input type="number" min={1} required value={point.column||''} onChange={e=>set({...point,column:Number(e.target.value)})}/></label>
      <button className="primary" aria-label="定位符号" disabled={!point.path.trim()}><Search/>定位</button>
    </form>
    <small>行列从 1 开始，列按 Unicode 字符计数。将位置放在目标符号上。</small>
    {error&&<p className="notice">{error}</p>}
    {current&&!value&&!error&&<p className="muted">正在查询语言服务…</p>}
    {value&&current&&<>
      <div className="row provider">
        <span className={'badge '+(value.available?'ok':'unknown')}>{value.available?'LSP':'静态索引'}</span>
        <b>{value.server||value.language}</b>
        {value.truncated&&<small>结果已截断</small>}
      </div>
      {!value.available&&<p className="muted">{value.reason||'语言服务不可用'}，以下为静态索引匹配，未执行语义诊断。</p>}
      <SemanticResults item={value} tab={tab} select={select} visit={visit}/>
    </>}
  </dialog>
}

function SemanticResults({item,tab,select,visit}:{
  item:Semantic;tab:Tab;select:(tab:Tab)=>void;visit:(p:Point)=>void
}){
  return <>
    {item.hover&&<pre className="hover">{item.hover.replace(/^```[\w-]*\s*\n([\s\S]*?)\n```$/,'$1')}</pre>}
    <div className="row tabs">
      <button aria-pressed={tab==='definitions'} onClick={()=>select('definitions')}>定义 {item.definitions.length}</button>
      <button aria-pressed={tab==='references'} onClick={()=>select('references')}>引用 {item.references.length}</button>
      {item.available&&<button aria-pressed={tab==='diagnostics'} onClick={()=>select('diagnostics')}>诊断 {item.diagnostics_ready?item.diagnostics.length:'…'}</button>}
    </div>
    {tab==='diagnostics'?<>
      {!item.diagnostics_ready?<p className="muted">本次未收到诊断结果，可稍后重新定位。</p>:
        !item.diagnostics.length&&<p className="muted">语言服务未报告问题。</p>}
      {item.diagnostics.map((d,i)=><section className="location" key={i}>
        <div className="row"><span className={d.severity==='error'?'bad':'muted'}>{d.severity}</span>
          <button onClick={()=>visit(d)}><code>{d.path}:{d.line}:{d.column}</code></button>
          <small>{d.source} {d.code}</small></div>
        <p>{d.message}</p>
      </section>)}
    </>:<>
      {!item[tab].length&&<p className="muted">此位置没有匹配项。</p>}
      {item[tab].map((p,i)=><section className="location" key={i}>
        <button onClick={()=>visit(p)}><FileCode2/><code>{p.path}:{p.line}:{p.column}</code></button>
        {p.snippet&&<pre>{p.snippet}</pre>}
      </section>)}
    </>}
  </>
}

