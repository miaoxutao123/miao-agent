import {useState} from 'react'
import {ArrowRight,GitFork,Plus,X} from 'lucide-react'
import {Models,modelLabel} from './api'
import {layers} from './adaptive'
import {Flowchart} from './flowchart'
import type {Group,InputTask,Member} from './parallel'

type SplitRecord={decomposition_id:string;revision:number;tasks:InputTask[];planner_model:string;reason:string;downstream:string[]}
export type Split=SplitRecord & {task:string;run_id:string;max_tasks:number;previous_edits?:{path:string;line:number;baseline:string|null;failed:string}[];analysis?:Member['analysis']}
export type Replacement=SplitRecord & {original:Member;leaves:string[];at:number}

function Evidence({plan}:{plan?:Split}){
  if(!plan?.previous_edits?.length)return null
  return <details className="split-proof">
    <summary>失败编辑对照 · {plan.previous_edits.length} 个文件</summary>
    <small>以下为失败工作树的局部片段。子任务会从干净的基线及已有前置成果开始。</small>
    {plan.previous_edits.map(file=><div key={file.path}>
      <code>{file.path}:{file.line}</code>
      <div className="split-version">
        <div><small>原始片段</small><pre>{file.baseline??'（新增文件）'}</pre></div>
        <div><small>失败版本</small><pre>{file.failed}</pre></div>
      </div>
    </div>)}
  </details>
}

export function SplitLog({group,visit}:{group:Group;visit:(rid:string)=>void}){
  const confirmed=group.decompositions||[]
  const pending=group.decomposition_previews?.filter(p=>!confirmed.some(d=>d.decomposition_id===p.decomposition_id))||[]
  if(!confirmed.length&&!pending.length)return null
  return <details className="attempts changes-log split-log">
    <summary>拆解记录　已确认 {confirmed.length} · 仅预览 {pending.length}</summary>
    {[...confirmed,...pending].map(item=>{
      const applied='original' in item
      const rid=applied?item.original.run_id:item.run_id
      const analysis=applied?item.original.analysis:item.analysis
      return <section key={item.decomposition_id}>
        <div className="row spread">
          <b>{applied?item.original.id:item.task} · {applied?'已拆解':'仅预览'} · 版本 {item.revision}</b>
          {rid&&<button onClick={()=>visit(rid)}>查看原运行 {rid.slice(0,8)} ›</button>}
        </div>
        <small>{item.planner_model} · {item.decomposition_id.slice(0,8)}</small>
        {analysis?.summary&&<p className="muted">{analysis.summary}</p>}
        <p>{item.reason}</p>
        <Evidence plan={applied?group.decomposition_previews?.find(p=>p.decomposition_id===item.decomposition_id):item}/>
        {item.tasks.map(t=><p key={t.id}><code>{t.id}{t.depends_on.length?' ← '+t.depends_on.join(' + '):''}</code>
          {t.model&&<small> · {t.model}</small>}　{t.text}</p>)}
        {!!item.downstream.length&&<small>后续任务　{item.downstream.join('、')}{applied?' 等待 '+item.leaves.join(' + '):''}</small>}
      </section>
    })}
  </details>
}

type Props={plan:Split;group:Group;task:Member;models?:Models;busy:boolean;retry:(body:object)=>void;close:()=>void}
export function SplitEditor({plan,group,task,models,busy,retry,close}:Props){
  const [draft,edit]=useState<InputTask[]>(plan.tasks)
  const [index,select]=useState(0)
  const current=draft[index]
  const reserved=new Set([...group.tasks.map(t=>t.id),...group.decompositions?.map(d=>d.original.id)||[]])
  const duplicate=draft.some(t=>reserved.has(t.id)||!/^[-a-zA-Z0-9_]{1,32}$/.test(t.id))||
    new Set(draft.map(t=>t.id)).size!==draft.length
  const stale=group.revision!==plan.revision||!task.can_decompose
  const columns=!duplicate&&layers(draft,[])
  const edges=draft.flatMap(t=>t.depends_on.map(from=>({from,to:t.id})))
  const leaves=draft.filter(t=>!edges.some(edge=>edge.from===t.id)).map(t=>t.id)
  const valid=columns&&draft.every(t=>t.text.trim())&&!stale
  function update(change:Partial<InputTask>){
    edit(draft.map(t=>t===current?{...t,...change}:t))
  }
  function remove(){
    edit(draft.filter(t=>t!==current).map(t=>({...t,depends_on:t.depends_on.filter(id=>id!==current.id)})))
    select(0)
  }
  function add(){
    let n=1
    while(reserved.has('S'+n)||draft.some(t=>t.id==='S'+n))n++
    select(draft.length)
    edit([...draft,{id:'S'+n,text:'',depends_on:[]}])
  }
  return <section className="reorder split-edit">
    <div className="row spread">
      <h3><GitFork/>拆解 {task.id}　<small>{plan.planner_model} · 仅预览</small></h3>
      <button disabled={busy} onClick={close}>返回重试</button>
    </div>
    <p>{plan.reason}</p>
    <Evidence plan={plan}/>
    <small>首批子任务{task.depends_on.length?'继承 '+task.depends_on.join(' + '):'独立启动'}。
      {plan.downstream.length?'后续 '+plan.downstream.join('、')+' 将等待 '+(leaves.join(' + ')||'全部末端任务')+'。':''}
    </small>
    <div className="row switch-tasks">
      {draft.map((t,i)=><button key={t.id} aria-pressed={i===index} onClick={()=>select(i)}>{t.id}</button>)}
      {draft.length<plan.max_tasks&&<button disabled={busy} onClick={add}><Plus/>增加子任务</button>}
    </div>
    <div className="task-edit">
      <div className="row spread">
        <b>{current.id}</b>
        <div className="test-options">
          <label>子任务模型<select aria-label="子任务模型" value={current.model??':'}
            onChange={e=>update({model:e.target.value===':'?undefined:e.target.value})}>
            <option value=":">沿用原分配</option><option value="">自动路由</option>
            {Object.entries(models||{}).filter(([,m])=>m.tools).map(([name,m])=>
              <option key={name} value={name}>{modelLabel(name,m)}</option>)}
          </select></label>
        </div>
        {draft.length>2&&<button disabled={busy} aria-label={'移除子任务 '+current.id} onClick={remove}><X/></button>}
      </div>
      <textarea aria-label="子任务目标" value={current.text} onChange={e=>update({text:e.target.value})}/>
      <div className="row prereq"><small>子任务前置</small>
        {draft.filter(t=>t!==current).map(t=>{
          const checked=current.depends_on.includes(t.id)
          return <button key={t.id} aria-label={current.id+' 等待 '+t.id} aria-pressed={checked}
            onClick={()=>update({depends_on:checked?current.depends_on.filter(id=>id!==t.id):[...current.depends_on,t.id]})}>{t.id}</button>
        })}
      </div>
    </div>
    {columns?<Flowchart columns={columns} edges={edges} label="子任务依赖图"/>:
      <p className="notice" role="alert">{duplicate?'子任务 ID 已使用，请重新拆解。':'子任务存在循环依赖。'}</p>}
    {stale&&<p className="notice">任务组已变化，请返回重试并重新预览。</p>}
    <div className="row spread">
      <small>替换失败任务，占用 1 次重试。编辑与测试仍需审批。</small>
      <button className="primary" disabled={!valid||busy} onClick={()=>retry({
        decomposition_id:plan.decomposition_id,task:task.id,run_id:task.run_id,tasks:draft
      })}>确认拆解并启动<ArrowRight/></button>
    </div>
  </section>
}
