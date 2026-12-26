import {invoke} from '@tauri-apps/api/core'
import {useEffect, useRef, useState} from 'react'
import {ChevronRight, Database, FlaskConical, RefreshCw, Search} from 'lucide-react'
import {errorText} from './api'

const analysisStates={ready:'待执行',failed:'失败',blocked:'受阻',completed:'已完成'}
const codingStates={failed:'失败',pending:'待处理',passed:'通过'}
const states={...analysisStates,...codingStates}
const deliveries={running:'进行中',failed:'失败',merged:'已合并'}
type Entry={id:string;path:string;depends_on:string[];model:string}
type Task=Entry & {lines:number;leaves:number;status:keyof typeof analysisStates;reason:string}
type CodingTask=Entry & {status:keyof typeof codingStates;attempts:number;checks:number;diagnostic:string}
type Delivery={
  state:keyof typeof deliveries;revision:number;total:number;passed:number;attempts:number;repairs:number
  checks:number;differences:number;target:string;tasks:CodingTask[];commit:string
}
type Study={
  snapshot:string
  summary:{files:number;lines:number;tasks:number;leaves:number;ready:number;completed:number;failed:number;cycles:number;depth:number}
  tasks:Task[]
  delivery?:Delivery|null
  memory:{project:number;module:number;file:number;decision:number}
  semantic:null|{suite:string;total:number;passed:number;failed:number;properties:number;smallest:string}
}

function Verification({semantic:v,memory:m}:Pick<Study,'semantic'|'memory'>){
  return <div className="study-records">
    <div><b><FlaskConical/>最近语义验证</b>
      {!v?'暂无验证快照':<>
        {v.suite} · 通过 {v.passed}/{v.total} · <span className={v.failed?'study-error':''}>失败 {v.failed}</span> · 属性 {v.properties}
        {v.smallest&&<details><summary>最小失败样例</summary><pre>{v.smallest}</pre></details>}
      </>}
    </div>
    <div><b><Database/>分层记忆</b>项目 {m.project} · 模块 {m.module} · 文件 {m.file} · 决策 {m.decision}</div>
  </div>
}

function DeliverySummary({delivery:d}:{delivery:Delivery}){
  return <div className="delivery" data-state={d.state}>
    <div className="delivery-title">
      <strong>{deliveries[d.state]} · 第 {d.revision} 版</strong>
      <progress aria-label="编码通过进度" value={d.passed} max={d.total||1}/>
      <span>通过 {d.passed}/{d.total}</span>
    </div>
    <div className="delivery-counters">
      <span>尝试 {d.attempts} 次</span><span>修复 {d.repairs} 次</span>
      <span>检查 {d.checks} 项</span>
      <span className={d.differences?'study-error':''}>行为差异 {d.differences} 项</span>
    </div>
    <div className="delivery-merge">
      <span>目标 <code>{d.target}</code></span>
      <span>合并提交 <code>{d.commit||'尚无提交'}</code></span>
    </div>
  </div>
}

function CodingDetail({task:t}:{task:CodingTask}){
  return <>
    <div className="study-file">文件 <code>{t.path}</code></div>
    <div className="study-model"><b>执行模型</b> <code>{t.model}</code></div>
    <div>尝试 {t.attempts} 次 · 检查 {t.checks} 项
      {t.attempts>1&&t.status==='passed'&&<b className="delivery-retry">重试后通过</b>}</div>
    {t.diagnostic&&<div className="delivery-diagnostic">
      <b>{t.status==='failed'?'失败诊断':'诊断记录'}</b><pre>{t.diagnostic}</pre>
    </div>}
  </>
}

export function ProjectStudy(){
  const [data,setData]=useState<Study>()
  const [refresh,setRefresh]=useState(0)
  const [loading,setLoading]=useState(true)
  const [error,setError]=useState('')
  const [coding,setCoding]=useState(false)

  // This tab is mounted only on demand. Never poll an expensive project study.
  useEffect(()=>{
    let closed=false
    setLoading(true); setError('')
    invoke<{status:number;data:Study&{error?:string}}>('project_study',{}).then(reply=>{
      if(reply.status>=400)throw new Error(reply.data.error||'无法读取项目分析')
      if(!closed){
        setData(reply.data)
        if(!reply.data.delivery)setCoding(false)
      }
    }).catch(e=>{if(!closed)setError(errorText(e))}).finally(()=>{if(!closed)setLoading(false)})
    return ()=>{closed=true}
  },[refresh])

  const summary=data?.summary
  const delivery=coding?data?.delivery:null
  return <section className="study" aria-label="项目分析" aria-busy={loading}>
    <div className="study-head">
      <div><strong>递归任务</strong>{data&&<code title={data.snapshot}>{data.snapshot.slice(0,12)}</code>}</div>
      <button className="outline" disabled={loading} onClick={()=>setRefresh(refresh+1)}>
        <RefreshCw/>{loading?'分析中…':'重新分析'}</button>
    </div>
    <div className="study-note">原工作区 · 只读快照，不派发任务或执行合并。{loading&&'正在复查项目…'}</div>
    {error&&<p role="alert" className="study-error">{error}{data&&' · 仍显示上次快照'}</p>}
    {data&&summary&&<>
      {data.delivery&&<div className="study-switch">
        <button aria-pressed={!coding} onClick={()=>setCoding(false)}>项目拆解</button>
        <button aria-label="递归编码" aria-pressed={coding} onClick={()=>setCoding(true)}>
          递归编码 · {deliveries[data.delivery.state]} {data.delivery.passed}/{data.delivery.total}
        </button>
      </div>}
      {delivery?<DeliverySummary delivery={delivery}/>:<>
      <div className="study-overview">
        <span>{summary.files.toLocaleString()} 文件 · {summary.lines.toLocaleString()} 行</span>
        <span>{summary.tasks} 任务 · {summary.leaves} 叶节点 · 深度 {summary.depth}</span>
        <span>已完成 {summary.completed} · 待执行 {summary.ready} · 失败 {summary.failed}</span>
        <span className={summary.cycles?'study-error':''}>依赖环 {summary.cycles}</span>
      </div>
      <Verification semantic={data.semantic} memory={data.memory}/>
      </>}
      <TaskBrowser key={delivery?'coding':'analysis'} coding={!!delivery} tasks={delivery?.tasks??data.tasks}/>
    </>}
  </section>
}

function TaskBrowser({tasks,coding}:{tasks:(Task|CodingTask)[];coding:boolean}){
  const [filter,setFilter]=useState('')
  const [query,setQuery]=useState('')
  const [id,setId]=useState('')
  const chosen=useRef<HTMLButtonElement>(null)
  const needle=query.trim().toLowerCase()
  const matches=(t:Task|CodingTask)=>filter==='retry'?'attempts' in t&&t.attempts>1:!filter||filter===t.status
  const visible=tasks.filter(t=>matches(t)&&[t.id,t.path,t.model].some(s=>s.toLowerCase().includes(needle)))
  const priority=coding&&(visible.find(t=>t.status==='failed')||visible.find(t=>'attempts' in t&&t.attempts>1))
  const selected=visible.find(t=>t.id===id)||priority||visible[0]
  const taskMap=new Map(tasks.map(t=>[t.id,t]))
  useEffect(()=>{
    const row=chosen.current, list=row?.parentElement
    if(!row||!list)return
    if(row.offsetTop<list.scrollTop||row.offsetTop+row.offsetHeight>list.scrollTop+list.clientHeight){
      list.scrollTop=row.offsetTop
    }
  },[selected?.id,filter,query])
  function jump(next:string){
    setFilter(''); setQuery(''); setId(next)
  }
  function links(title:string,ids:string[]){
    return <div className="study-links"><b>{title}</b>{!ids.length?'无':ids.map(key=>
      <button key={key} title={taskMap.get(key)?.path} disabled={!taskMap.has(key)}
        onClick={()=>jump(key)}>{key}<ChevronRight/></button>)}</div>
  }
  return <>
      <div className="study-controls">
        <label><Search/><input type="search" value={query} onChange={e=>setQuery(e.target.value)}
          placeholder="路径、编号或模型" aria-label="搜索分析任务"/></label>
        <select aria-label="筛选任务状态" value={filter} onChange={e=>setFilter(e.target.value)}>
          <option value="">全部状态</option>{Object.entries(coding?{...codingStates,retry:'有重试'}:analysisStates).map(([key,label])=>
            <option key={key} value={key}>{label}</option>)}
        </select>
        <small>{visible.length}/{tasks.length} 项</small>
      </div>
      {!selected?<p>{tasks.length?'没有匹配的任务。':'项目中暂无可分析的任务。'}</p>:
        <div className="study-browser">
          <div className="study-tasks" aria-label="按依赖顺序排列">
            {visible.map(t=><button key={t.id} type="button" aria-pressed={selected.id===t.id}
              ref={selected.id===t.id?chosen:null} title={t.path} onClick={()=>setId(t.id)}>
              <span><code>{t.id}</code><span data-state={t.status}>{states[t.status]}</span></span>
              <span className="cut" dir="auto">{t.path}</span>
            </button>)}
          </div>
          <div className="study-detail">
            <strong>{selected.id} · {states[selected.status]}</strong>
            {'attempts' in selected?<CodingDetail task={selected}/>:<>
            <div className="study-file">首个文件 <code>{selected.path}</code></div>
            <small>{selected.lines.toLocaleString()} 行 · {selected.leaves} 叶节点</small>
            <div className="study-model"><b>建议模型</b> <code>{selected.model}</code></div>
            <div>{selected.reason}</div>
            </>}
            {links('前置任务',selected.depends_on)}
            {links('直接下游',tasks.filter(t=>t.depends_on.includes(selected.id)).map(t=>t.id))}
          </div>
        </div>}
  </>
}
