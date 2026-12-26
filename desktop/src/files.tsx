import {useEffect,useMemo,useRef,useState} from 'react'
import {ChevronLeft,ChevronRight,FileCode2,Folder,RotateCw,Search} from 'lucide-react'
import {api,usePoll} from './api'
import {Locator} from './language'
import {SourceCode} from './markdown'

type Source={path:string;language:string;lines:number}
export type Listing={files:Source[];truncated:boolean}
type SourceSlice={path:string;language:string;start_line:number;lines:string[];total_lines:number}
type Branch={dirs:Map<string,Branch>;leaves:Source[]}
const empty=():Branch=>({dirs:new Map(),leaves:[]})
function organize(files:Source[]){
  const root=empty()
  for(const file of files){
    let node=root
    for(const part of file.path.split('/').slice(0,-1)){
      if(!node.dirs.has(part))node.dirs.set(part,empty())
      node=node.dirs.get(part)!
    }
    node.leaves.push(file)
  }
  return root
}

type BranchProps={tree:Branch;chosen:string;filter:boolean;open:(path:string)=>void}
function Folders({tree,chosen,filter,open}:BranchProps){
  return <>
    {[...tree.dirs].map(([name,branch])=><details key={name} open={filter}>
      <summary><Folder/>{name}</summary>
      <Folders tree={branch} chosen={chosen} filter={filter} open={open}/>
    </details>)}
    {tree.leaves.map(f=><button key={f.path} title={f.path+' · '+f.lines+' 行'} aria-pressed={chosen===f.path}
      onClick={()=>open(f.path)}><FileCode2/>{f.path.split('/').at(-1)}</button>)}
  </>
}

function CodeSlice({runId,path,tick}:{runId?:string;path:string;tick:number}){
  const [point,jump]=useState({line:1,column:1})
  const [entry,set]=useState('')
  const [invalid,warn]=useState(false)
  const [anchor,read]=useState(1)
  const pane=useRef<HTMLDivElement>(null)
  const [top,scroll]=useState(0)
  // Keep the same viewport while requesting a new range. Discard obsolete reads.
  const {value,error}=usePoll(path,()=>{
    const params=new URLSearchParams({path,line:String(anchor)})
    if(runId)params.set('run_id',runId)
    return api<SourceSlice>('project/file?'+params)
  },0,tick+':'+anchor)
  useEffect(()=>{
    if(!value||!pane.current)return
    const first=Math.floor(top/22)+1
    const last=first+Math.ceil(pane.current.clientHeight/22)
    const end=value.start_line+value.lines.length-1
    const nearTop=value.start_line>1&&first<value.start_line+5
    const nearBottom=end<value.total_lines&&last>end-8
    if(!nearTop&&!nearBottom)return
    const timer=window.setTimeout(()=>read(Math.min(first,value.total_lines)),55)
    return ()=>window.clearTimeout(timer)
  },[top,value])
  function go(line:number,column=1){
    jump({line,column});set('');warn(false)
    if(pane.current)pane.current.scrollTop=(line-1)*22-pane.current.clientHeight/3
  }
  return <section className="source-reader">
    <div className="row spread">
      <code title={path}>{path}</code>
      {value&&<small>{value.language} · {value.total_lines} 行</small>}
    </div>
    <form className="row" onSubmit={e=>{
      e.preventDefault()
      const [line,column]=entry.trim().split(':').map(Number)
      if(value&&line>value.total_lines)warn(true);else go(line,column||1)
    }}>
      <input aria-label="跳至行列" placeholder="行号或行:列" pattern="[1-9][0-9]*(:[1-9][0-9]*)?"
        required value={entry} onChange={e=>set(e.target.value)}/>
      <button className="outline">跳转</button>
      <Locator point={{path,...point}}>{'语义定位 '+point.line+':'+point.column}</Locator>
    </form>
    {invalid&&<p className="notice" role="alert">该行超出当前文件的行数。</p>}
    {error?<p className="notice">{error}</p>:!value?<p className="muted">正在读取代码…</p>:<>
      <div className="source-lines" tabIndex={0} aria-label="源码" ref={pane} onScroll={e=>scroll(e.currentTarget.scrollTop)}>
        <div style={{height:value.total_lines*22}}><div style={{top:(value.start_line-1)*22}}>
        {value.lines.map((text,i)=>{
          const n=value.start_line+i
          return <button key={n} tabIndex={n===point.line?0:-1}
            aria-pressed={n===point.line} title="单击选中此行，使用上方语义定位查看定义和引用"
            onClick={()=>go(n,Math.max(1,text.search(/\S/)+1))}>
            <small>{n}</small><SourceCode text={text} lang={value.language}/>
          </button>
        })}
        </div></div>
      </div>
      <div className="row spread">
        <button disabled={value.start_line<=1} onClick={()=>go(Math.max(1,value.start_line-80))}>
          <ChevronLeft/>向前
        </button>
        <small>第 {value.start_line}–{value.start_line+value.lines.length-1} 行</small>
        <button disabled={value.start_line+value.lines.length>value.total_lines}
          onClick={()=>go(value.start_line+value.lines.length)}>向后<ChevronRight/></button>
      </div>
    </>}
  </section>
}

export function Files({runId}:{runId?:string}){
  const [query,filter]=useState('')
  const [tick,bump]=useState(0)
  const [path,open]=useState('')
  const url='project/tree'+(runId?'?run_id='+runId:'')
  const {value,error}=usePoll(url,()=>api<Listing>(url),0,tick)
  const entries=useMemo(()=>organize((value?.files||[]).filter(f=>
    f.path.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))),[value,query])
  return <section className="source-tree">
    <div className="row spread">
      <h3>{runId?'隔离工作树':'当前工作区'}{value&&<small>已索引 {value.files.length} 个文件</small>}</h3>
      <button onClick={()=>bump(n=>n+1)}><RotateCw/>刷新文件</button>
    </div>
    {value?.truncated&&<small>列表已截断，仅显示部分源码。</small>}
    {error&&<p className="notice">{error}</p>}
    <div className="file-browser">
      <div className="file-list">
        <label className="row"><Search/><input aria-label="筛选文件" placeholder="文件或路径" value={query} onChange={e=>filter(e.target.value)}/></label>
        <Folders tree={entries} chosen={path} filter={!!query} open={open}/>
        {value&&!entries.leaves.length&&!entries.dirs.size&&<p className="muted">无匹配文件</p>}
      </div>
      {path?<CodeSlice path={path} runId={runId} key={(runId||'')+':'+path} tick={tick}/>:
        <p className="muted">选择项目文件，按行列跳转并查看符号定义。此处只读，文件范围由项目索引确定。</p>}
    </div>
  </section>
}
