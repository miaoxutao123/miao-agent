import {useState} from 'react'
import {ArrowDownLeft, ArrowUpRight, ListFilter, RotateCw, Search} from 'lucide-react'
import {api,errorText,usePoll} from './api'
import {Locator,tokenPosition} from './language'
import {Flowchart,GraphNode} from './flowchart'

type Definition={
  name:string
  qualified:string
  kind:string
  path:string
  line:number
  end_line:number
  snippet:string
}
type Reference={path:string;line:number;snippet:string;caller:string;kind:string}
type Impact={
  path:string;line:number;call_line:number;is_test:boolean;depth:number
  chain:{path:string;line:number;qualified:string}[]
}
type Coverage={files:number;symbols:number;changed:number;removed:number;skipped:number}
type Symbols={
  query:string;definitions:Definition[];references:Reference[]
  callers:Definition[];callees:Definition[];impact:Impact[]
  imports:string[];imported_by:string[]
  ambiguous:boolean;truncated:boolean;stats:Coverage
}
export type ProjectContext={items:Definition[];truncated:boolean;stats:Coverage}
type ResultTab='definitions'|'references'|'calls'|'graph'|'impact'|'imports'

function Results({entries,query}:{entries:(Definition|Reference)[];query?:string}){
  if(!entries.length)return <p className="muted">此范围内没有匹配项。</p>
  return <div className="found-list">{entries.map((entry,i)=>
    <div className="found" key={i}>
      <div className="row spread">
        <b>{'name' in entry?entry.qualified||entry.name:entry.caller||'模块顶层'}</b>
        <small>{entry.kind}</small>
      </div>
      <div className="row source">
        <Locator point={tokenPosition(entry,'name' in entry?entry.name:query)}>
          {entry.path}:{entry.line}{'end_line' in entry&&entry.end_line>entry.line?'–'+entry.end_line:''}
        </Locator>
      </div>
      {entry.snippet&&<pre>{entry.snippet}</pre>}
    </div>
  )}</div>
}

function Links({paths}:{paths:string[]}){
  return paths.length?<pre>{paths.join('\n')}</pre>:<p className="muted">没有关联模块。</p>
}

function ImpactList({items}:{items:Impact[]}){
  if(!items.length)return <p className="muted">未发现上游调用。</p>
  return <div className="found-list impact">
    <small>按调用关系向上追踪三层，标注可能受影响的测试。位置指向调用语句。</small>
    {items.map(item=><div className="found" key={item.path+':'+item.line}>
      <div className="row spread">
        <b className="grow" title={item.chain.map(n=>n.path+':'+n.line).join(' ← ')}>
          {item.chain.map(n=>n.qualified).join(' ← ')}
        </b>
        {item.is_test&&<span className="badge eligible">测试</span>}
      </div>
      <div className="row source">
        <Locator point={{path:item.path,line:item.call_line,column:1}}>{item.path}:{item.call_line}</Locator>
        <small>{item.depth===1?'直接调用':'第 '+item.depth+' 层调用'}</small>
      </div>
    </div>)}
  </div>
}

function CallGraph({result,runId}:{result:Symbols;runId?:string}){
  const [trail,setTrail]=useState<Definition[]>([])
  const focus=trail.at(-1)
  const params=new URLSearchParams()
  if(focus){params.set('path',focus.path);params.set('q',focus.qualified||focus.name)}
  if(runId)params.set('run_id',runId)
  const url=focus?'project/symbols?'+params:''
  const query=usePoll(url,()=>api<Symbols>(url),0)
  const graph=focus?query.value:result
  const navigate=(item:Definition)=>setTrail([...trail,item])
  const root=graph?.definitions[0]
  const node=(d:Definition,id:string):GraphNode=>({id,title:d.qualified||d.name,caption:d.path+':'+d.line,open:()=>navigate(d)})
  const callers=graph?.callers.map((d,i)=>node(d,'from'+i))||[]
  const callees=graph?.callees.map((d,i)=>node(d,'to'+i))||[]
  const edges=[...callers.map(c=>({from:c.id,to:'root'})),...callees.map(c=>({from:'root',to:c.id}))]
  return <div className="call-graph">
    <div className="row spread">
      <small>调用方 → 当前符号 → 被调用方。选择节点可继续追踪。</small>
      {focus&&<button className="back" onClick={()=>setTrail(trail.slice(0,-1))}>上一个符号</button>}
    </div>
    {query.error?<p className="notice">{query.error}</p>:!graph?<p className="muted">正在查询…</p>:
      !root?<p className="muted">未找到定义。</p>:graph.ambiguous?<div className="symbol-choice">
        {graph.definitions.map((d,i)=><button key={i} onClick={()=>navigate(d)}>{d.path}:{d.line}　{d.qualified}</button>)}
      </div>:<>
        <Flowchart columns={[callers,[{...node(root,'root'),state:'focus',open:undefined}],callees].filter(c=>c.length)}
          edges={edges} label="项目调用图"/>
        {!edges.length&&<p className="muted">未发现可静态解析的上下游调用。</p>}
        {graph.truncated&&<p className="muted">仅显示部分关系。</p>}
        <Results entries={[root]}/>
      </>}
  </div>
}

function SymbolResults({result,runId}:{result:Symbols;runId?:string}){
  const [tab,setTab]=useState<ResultTab>('definitions')
  return <>
    {result.ambiguous&&<p className="notice">存在多个同名定义，可按文件路径缩小范围。</p>}
    <div className="row tabs">
      <button aria-pressed={tab==='definitions'} onClick={()=>setTab('definitions')}>定义 {result.definitions.length}</button>
      <button aria-pressed={tab==='references'} onClick={()=>setTab('references')}>引用 {result.references.length}</button>
      <button aria-pressed={tab==='calls'} onClick={()=>setTab('calls')}>调用关系</button>
      <button aria-pressed={tab==='graph'} onClick={()=>setTab('graph')}>调用图</button>
      <button aria-pressed={tab==='impact'} onClick={()=>setTab('impact')}>影响范围</button>
      <button aria-pressed={tab==='imports'} onClick={()=>setTab('imports')}>模块依赖</button>
    </div>
    {tab==='definitions'&&<Results entries={result.definitions}/>}
    {tab==='references'&&<Results entries={result.references} query={result.query}/>}
    {tab==='calls'&&<>
      <h3><ArrowDownLeft/>调用它的函数</h3><Results entries={result.callers}/>
      <h3><ArrowUpRight/>它调用的函数</h3><Results entries={result.callees}/>
    </>}
    {tab==='impact'&&<ImpactList items={result.impact}/>}
    {tab==='graph'&&<CallGraph result={result} runId={runId}/>}
    {tab==='imports'&&<>
      <h3><ArrowDownLeft/>被这些文件引用</h3><Links paths={result.imported_by}/>
      <h3><ArrowUpRight/>导入的模块</h3><Links paths={result.imports}/>
    </>}
  </>
}

export function ProjectSearch({runId,context}:{runId?:string;context?:ProjectContext}){
  const [lookup,setLookup]=useState(true)
  const [query,setQuery]=useState('')
  const [path,setPath]=useState('')
  const [filter,setFilter]=useState(false)
  const [loading,setLoading]=useState(false)
  const [error,setError]=useState('')
  const [result,setResult]=useState<Symbols|ProjectContext>()
  const [version,reindex]=useState(0)
  const endpoint='project/index'+(runId?'?run_id='+runId:'')
  const index=usePoll(endpoint,()=>api<Coverage>(endpoint),0,version)
  const stats=result?.stats||index.value

  async function search(){
    if(!query.trim()||loading)return
    setLoading(true);setResult(undefined);setError('')
    const parameters=new URLSearchParams({q:query.trim()})
    if(lookup&&filter&&path.trim())parameters.set('path',path.trim())
    if(runId)parameters.set('run_id',runId)
    try{
      setResult(await api<Symbols|ProjectContext>((lookup?'project/symbols?':'project/context?')+parameters))
    }catch(e){setError(errorText(e))}
    finally{setLoading(false)}
  }

  return <section className="lookup">
    <div className="row spread">
      <h3>{runId?'隔离工作树':'当前工作区'}</h3>
      <div className="row">
        <Locator>语义定位</Locator>
        <button aria-label="刷新索引" disabled={loading} onClick={()=>{
          setResult(undefined);setError('');reindex(n=>n+1)
        }}><RotateCw/>刷新索引</button>
      </div>
    </div>
    {index.error?<p className="notice">{index.error}</p>:
      <div className="stats">{stats?
        <><b>{stats.files} 个文件</b><b>{stats.symbols} 个符号</b>
          <small>更新 {stats.changed}　移除 {stats.removed}　跳过 {stats.skipped}</small></>:
        <small>正在读取项目索引…</small>}</div>}
    <form onSubmit={e=>{e.preventDefault();search()}}>
      <div className="row">
        <div className="row search-box grow">
          <select disabled={loading} aria-label="查询类型" value={lookup?'symbols':'context'}
            onChange={e=>{setLookup(e.target.value==='symbols');setResult(undefined);setError('')}}>
            <option value="symbols">符号</option>
            <option value="context">任务</option>
          </select>
          <Search/><input className="grow" autoFocus aria-label={lookup?'符号名称':'任务描述'}
            placeholder={lookup?'输入函数、类或方法名':'描述任务，查找相关片段'}
            value={query} disabled={loading} onChange={e=>setQuery(e.target.value)}/>
        </div>
        {lookup&&<button type="button" aria-label="按文件筛选" title="按文件筛选" aria-pressed={filter}
          disabled={loading} onClick={()=>setFilter(!filter)}><ListFilter/></button>}
        <button className="primary" type="submit" disabled={loading||!query.trim()}>检索</button>
      </div>
      {lookup&&filter&&<input className="search-box path-filter" aria-label="限定文件路径"
        placeholder="相对文件路径，如 src/app.py" value={path} disabled={loading} onChange={e=>setPath(e.target.value)}/>}
    </form>
    {error&&<p className="notice" role="alert">{error}</p>}
    {loading&&<p className="muted">正在检索项目…</p>}
    {!loading&&!error&&!result&&<p className="muted">
      {lookup?'查看代码定义、引用、调用关系、影响范围和模块依赖。':'按任务关键词检索相关代码片段和上下游关系。'}
    </p>}
    {result&&<>
      <p>检索结果　<code>{'query' in result?result.query:result.items.length+' 个片段'}</code></p>
      {result.truncated&&<small>仅展示部分结果，可缩小范围后重试。</small>}
      {'items' in result?<Results entries={result.items}/>:<SymbolResults result={result} runId={runId}/>}
    </>}
    {context&&<details className="context" open={!result}>
      <summary>本轮模型参考的代码　{context.items.length} 项</summary>
      <small>生成前的片段快照，当前内容可能已经变化。</small>
      {context.truncated&&<small>仅展示部分结果。</small>}
      <Results entries={context.items}/>
    </details>}
  </section>
}
