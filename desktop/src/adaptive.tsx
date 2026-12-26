import {ReactNode,useState} from 'react'
import {ArrowRight,GitBranchPlus,Plus,X} from 'lucide-react'
import {Models,status} from './api'
import {Flowchart,GraphNode} from './flowchart'
import {ModelChoice} from './mission'
import type {Group,InputTask,Member} from './parallel'

export type Repair={repair_id:string;task:string;run_id:string;revision:number;text:string;depends_on:string[];
  reason:string;planner_model:string;analysis?:Member['analysis']}
type Props={group:Group;busy:boolean;models?:Models;submit:(change:object)=>Promise<boolean>}

export function layers(tasks:InputTask[],live:Member[]){
  const done=new Set<string>(),columns:GraphNode[][]=[]
  while(done.size<tasks.length){
    const layer=tasks.filter(t=>!done.has(t.id)&&t.depends_on.every(id=>done.has(id)))
    if(!layer.length)return
    columns.push(layer.map(t=>{
      const state=live.find(m=>m.id===t.id)?.state
      done.add(t.id)
      return {id:t.id,title:t.id+' · '+(state?status(state):'新增'),caption:t.text||'待填写',state:state||'focus'}
    }))
  }
  return columns
}

export function GroupTools({group,busy,models,submit,children}:Props&{children:ReactNode}){
  const [open,set]=useState(false)
  const amendments=group.amendments||[]
  const repairs=group.repairs||[]
  const used=new Set(group.tasks.flatMap(t=>t.history?.map(h=>h.repair_id)||[]))
  return <>
    <div className="row spread group-tools">
      <div className="row">{children}{group.revision!=null&&<small>版本 {group.revision}</small>}</div>
      {group.can_revise&&<button disabled={busy} aria-expanded={open} onClick={()=>set(!open)}>
        <GitBranchPlus/>{open?'收起编排':'调整编排'}
      </button>}
    </div>
    {open&&<Amend group={group} busy={busy} models={models} submit={submit} close={()=>set(false)}/>}
    {!!(amendments.length||repairs.length)&&<details className="attempts changes-log">
      <summary>编排与修复记录　{amendments.length+repairs.length}</summary>
      {amendments.map((a,i)=><section key={i}>
        <b>编排版本 {a.revision}</b>
        {a.add?.map(t=><p key={t.id}>新增 <code>{t.id}</code>　{t.text}</p>)}
        {Object.entries(a.dependencies||{}).map(([task,list])=><p key={task}>
          前置关系　<code>{task} ← {list.join(' + ')||'独立'}</code>
          {a.before?.[task]&&<small>　原前置 {a.before[task].join(' + ')||'独立启动'}</small>}
        </p>)}
      </section>)}
      {repairs.map(r=><section key={r.repair_id}>
        <b>{r.task} · 修复建议</b>　<small>{r.planner_model} · {r.repair_id.slice(0,8)} · {used.has(r.repair_id)?'已用于重试':'仅预览'}</small>
        {r.analysis?.summary&&<p className="muted">{r.analysis.summary}</p>}
        <p>{r.reason}</p><p>{r.text}</p>
        <small>前置　{r.depends_on.join(' + ')||'独立'}</small>
      </section>)}
    </details>}
  </>
}

function Amend({group,models,busy,submit,close}:Props&{close:()=>void}){
  const [base,snapshot]=useState(group)
  const [tasks,stage]=useState<InputTask[]>(base.tasks)
  const [message,id]=useState(()=>crypto.randomUUID())
  const [selected,select]=useState(base.tasks.find(t=>t.can_rewire)?.id)
  const added=tasks.slice(base.tasks.length)
  const changed=tasks.slice(0,base.tasks.length).filter((t,i)=>t.depends_on.join()!==base.tasks[i].depends_on.join())
  const stale=group.revision!==base.revision||!group.can_revise||
    changed.some(t=>!group.tasks.find(m=>m.id===t.id)?.can_rewire)
  const current=tasks.find(t=>t.id===selected)
  const columns=layers(tasks,group.tasks)
  function toggle(from:string,to:string){
    if(from===to||!tasks.some(t=>t.id===from)||!editable.some(t=>t.id===to))return
    select(to)
    change(tasks.map(t=>t.id!==to?t:{...t,depends_on:t.depends_on.includes(from)?
      t.depends_on.filter(p=>p!==from):[...t.depends_on,from]}))
  }
  const editable=tasks.filter(t=>added.includes(t)||group.tasks.find(m=>m.id===t.id)?.can_rewire)
  for(const node of columns?.flat()||[]){
    node.state=node.id===selected?'target':current?.depends_on.includes(node.id)?'parent':''
    node.open=()=>{if(current)toggle(node.id,current.id);else if(editable.some(t=>t.id===node.id))select(node.id)}
  }
  const edges=tasks.flatMap(t=>t.depends_on.map(from=>({from,to:t.id})))
  const valid=columns&&!stale&&(added.length||changed.length)&&added.every(t=>t.text.trim())
  function change(next:InputTask[]){stage(next);id(crypto.randomUUID())}
  function update(update:Partial<InputTask>){
    change(tasks.map(t=>t===current?{...t,...update}:t))
  }
  function add(){
    let n=1
    while(tasks.some(t=>t.id==='A'+n))n++
    select('A'+n)
    change([...tasks,{id:'A'+n,text:'',depends_on:[]}])
  }
  function remove(){
    change(tasks.filter(t=>t.id!==selected).map(t=>({...t,depends_on:t.depends_on.filter(x=>x!==selected)})))
    select(undefined)
  }
  async function apply(){
    const add=added.map(({id,text,depends_on,model})=>({id,text,depends_on,model}))
    const dependencies=Object.fromEntries(changed.map(t=>[t.id,t.depends_on]))
    if(await submit({message_id:message,revision:base.revision,add,dependencies}))close()
  }
  return <section className="reorder">
    <div className="row spread">
      <b>预览调整 · 版本 {base.revision}</b>
      <button aria-label="退出编排" onClick={close}><X/></button>
    </div>
    <small>只调整未启动任务的前置关系。确认后满足条件的任务会立即开始。</small>
    <div className="row switch-tasks">
      {editable.map(t=>
        <button key={t.id} aria-pressed={t===current} onClick={()=>select(t.id)}>{t.id}</button>)}
      {tasks.length<6&&<button className="outline" disabled={busy} onClick={add}><Plus/>追加任务</button>}
    </div>
    {current&&<div className="task-edit">
      {added.includes(current)?<>
        <div className="row spread">
          <div className="test-options">
            <ModelChoice coding models={models} label="追加任务模型" value={current.model} change={model=>update({model})}/>
          </div>
          <button onClick={remove}>移除 {current.id}</button>
        </div>
        <textarea aria-label="追加任务内容" placeholder="说明目标和验收条件" value={current.text}
          onChange={e=>update({text:e.target.value})}/>
      </>:<p>{current.text}</p>}
      <div className="row prereq"><small>{current.id} 依赖</small>
        {tasks.filter(t=>t!==current).map(t=>{
          const checked=current.depends_on.includes(t.id)
          return <button key={t.id} aria-label={current.id+' 前置 '+t.id} title={t.text} aria-pressed={checked}
            onClick={()=>toggle(t.id,current.id)}>
            {t.id}
          </button>
        })}
        {!current.depends_on.length&&<small>独立启动</small>}
      </div>
    </div>}
    {columns?<>{current&&<small>点击其他节点切换 {current.id} 的前置，或把前置节点拖到未启动的任务上。</small>}
      <Flowchart columns={columns} edges={edges} label="编排预览" connect={toggle}/></>:
      <p className="notice" role="alert">存在循环依赖，请修改前置关系。</p>}
    {stale&&<div className="notice row">
      任务已启动或编排已更新。
      <button onClick={()=>{snapshot(group);change(group.tasks);select(undefined)}}>载入最新版本</button>
    </div>}
    <div className="row spread">
      <small>新增 {added.length} 项 · 调整依赖 {changed.length} 项</small>
      <button className="primary" disabled={busy||!valid} onClick={apply}>确认调整<ArrowRight/></button>
    </div>
  </section>
}
