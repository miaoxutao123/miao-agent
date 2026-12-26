import {ArrowUpRight, GitBranch, Link2, X} from 'lucide-react'
import {Event,Run} from './api'

export function LinkedDraft({source,remove}:{source:{id:string;text:string};remove:()=>void}){
  return <div className="linked-draft row" title={source.id+' · '+source.text}>
    <Link2/><small>接续</small><span className="cut grow">{source.text}</span>
    <button onClick={remove} aria-label="取消关联"><X/></button>
  </div>
}

export function RelatedTasks({run,events,busy,start,visit}:{
  run:Run;events:Event[];busy:boolean;start:(run:Run)=>void;visit:(id:string)=>void
}){
  const origin=run.depends_on||run.handoff?.run_id
  const source=run.pending?.body.binding?.source_run
  const publication=events.findLast(e=>e.kind==='publication')?.body
  const canStart=run.state==='completed'&&(run.mode!=='isolated'||(
    run.review?.verdict==='pass'&&(run.published||!events.some(e=>e.kind==='isolated_change'))))
  if(!origin&&!source&&!publication&&!canStart)return null
  const link=(id:string,title:string)=><button disabled={busy} title={id} onClick={()=>visit(id)}>
    <ArrowUpRight/>{title}<code>{id.slice(0,8)}</code>
  </button>
  return <section className="related">
    {(origin||source||publication)&&<h3><Link2/>关联任务</h3>}
    {origin&&link(origin,'前序任务')}
    {source&&link(source,'隔离来源')}
    {publication&&link(publication,'回写申请')}
    {run.handoff?.summary&&<details>
      <summary>接续摘要</summary><p>{run.handoff.summary}</p>
    </details>}
    {canStart&&<button disabled={busy} onClick={()=>start(run)}><GitBranch/>基于此任务新建</button>}
  </section>
}
