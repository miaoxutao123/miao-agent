import {useState} from 'react'
import {Check, Circle, CircleAlert, CircleDot, FileCode2, GitBranch, GitPullRequest, ListChecks,
        RotateCw, ShieldCheck, Trash2} from 'lucide-react'
import {active,api,Run,status,TreeDiff,usePoll} from './api'
import {Patch} from './studio'
import {ReviewHistory,ReviewRecord} from './reviewer'

const stepIcons={completed:Check,pending:Circle,active:CircleDot,failed:CircleAlert}

export function TaskDetails({run,inspect,search}:{run:Run;inspect:()=>void;search:()=>void}){
  const {plan,review,isolation:tree}=run
  return <>
    {tree&&<section className="task-box">
      <div className="row spread">
        <h3><GitBranch/>隔离工作树</h3>
        <small>{run.discarded?'已清理':run.published?'已回写':'未回写'}</small>
      </div>
      <code className="path">{tree.workspace}</code>
      <div className="row spread">
        <small>{tree.file_count} 个文件</small>
        {tree.head&&<code title={tree.head}>{tree.head.slice(0,8)}</code>}
      </div>
      {!run.discarded&&<button className="outline inspect" onClick={inspect}><GitPullRequest/>审查隔离改动</button>}
    </section>}
    {!!plan?.length&&<section className="task-box">
      <div className="row spread">
        <h3><ListChecks/>任务计划</h3>
        <small>{plan.filter(s=>s.state==='completed').length} / {plan.length}</small>
      </div>
      <ol className="step-list">
        {plan.map(step=>{
          const Icon=stepIcons[step.state]
          const heading=<span className="row"><Icon/><b className="grow">{step.id.startsWith('repair-')?'复核返工 '+step.id.slice(7):step.title}</b><small>{status(step.state)}</small></span>
          return <li key={step.id} className={step.state}>
            {step.summary?<details><summary>{heading}</summary><p>{step.summary}</p></details>:heading}
          </li>
        })}
      </ol>
      <button className="back" onClick={search}><FileCode2/>查看项目上下文</button>
    </section>}
    {review&&<section className={'task-box verdict '+review.verdict}>
      <h3><ShieldCheck/>{review.verdict==='pass'?'审查通过':'审查建议修改'}</h3>
      <p>{review.summary}</p>
      {!run.discarded&&!!review.round&&<button className="back" onClick={inspect}>
        查看 {review.round} 轮复核记录
      </button>}
    </section>}
  </>
}

export function PauseAction({run,busy,act}:{run:Run;busy:boolean;act:(path:string,body:object)=>void}){
  if(run.mode!=='isolated')return null
  if(!['ready','inferring'].includes(run.state)||run.cancel_requested)return null
  return <button className="pause" disabled={busy||run.pause_requested} title="等待当前步骤返回，在安全位置暂停"
    onClick={()=>act('runs/'+run.id+'/pause',{})}>{run.pause_requested?'暂停中':'暂停'}</button>
}

type ReviewProps={
  run:Run
  busy:boolean
  request:(path:string,body?:object)=>void
  discard:(id:string)=>void
  publication?:string
  rounds:ReviewHistory
  visit:(id:string)=>void
}

const reasonLabels:Record<string,string>={
  unrecorded:'未登记',source_changed:'源文件已变化',version_changed:'隔离版本已变化',
  empty_original:'原文件为空',binary:'二进制文件',ignored:'已忽略',too_large:'文件过大',
  private:'私有文件',dependency_or_build:'依赖或构建产物',nested_repository:'嵌套仓库',
  unsafe_path:'路径不可用',link:'链接',missing_parent:'缺少上级目录'
}
const fileStatus:Record<string,string>={modified:'修改',added:'新增',deleted:'删除'}
export function WorktreeReview({run,busy,request,discard,publication,visit,rounds}:ReviewProps){
  const [tick,refresh]=useState(0)
  const [confirm,setConfirm]=useState(false)
  const url='runs/'+run.id
  const endpoint=url+'/isolation'
  const {value:tree,error}=usePoll(run.discarded?'':endpoint,()=>api<TreeDiff>(endpoint),0,tick)
  const prior=usePoll(publication&&!run.published&&!run.discarded?publication:'',()=>api<Run>('runs/'+publication),3000,tick)
  const pending=publication&&!run.published&&(!prior.value||active(prior.value.state))
  if(run.discarded)return <p className="notice">隔离工作树已清理，原有运行记录仍可查看。</p>
  const eligible=tree?.files.filter(f=>f.eligible).length||0
  const published=run.published||tree?.published
  const allowed=!error&&run.state==='completed'&&run.review?.verdict==='pass'&&eligible>0
  return <div className="tree-review">
    <div className="row spread">
      <h3><GitBranch/>隔离工作树</h3>
      <button disabled={busy} onClick={()=>refresh(tick+1)}><RotateCw/>刷新差异</button>
    </div>
    {error&&<p className="notice" role="alert">{error}</p>}
    {!tree&&!error&&<p className="muted">正在比较版本…</p>}
    {tree&&<>
      <div className="locations">
        <small>隔离目录</small><code>{tree.workspace}</code>
        <small>原工作区</small><code>{tree.source}</code>
      </div>
      {run.review&&<ReviewRecord rounds={rounds} current={run.review}/>}
      <h3>文件变更 <small>{eligible} / {tree.files.length} 可回写</small></h3>
      <div className="files">
        {tree.files.map(f=><details key={f.path}>
          <summary>
            <span className="row"><FileCode2/><span className="grow">{f.path}</span>
              <small>{fileStatus[f.status]||f.status}</small>
              <span className={'badge '+(f.eligible?'eligible':'unknown')}>
                {f.eligible?'可回写':f.reason?reasonLabels[f.reason]||f.reason:'跳过'}
              </span>
            </span>
          </summary>
          <pre>变更前　{f.before_sha256??'新建文件'}{'\n'}变更后　{f.sha256??'无'}</pre>
        </details>)}
        {tree.files.length===0&&<p className="muted">尚未发现文件变更。</p>}
      </div>
      {tree.diff&&<Patch text={tree.diff}/>}
      {tree.truncated&&<p className="notice">预览已截断。审批时请核对所有实际参数。</p>}
      {tree.skipped.length>0&&<details className="omitted">
        <summary>已跳过 {tree.skipped.length} 项</summary>
        <pre>{tree.skipped.map(s=>s.path+' · '+(reasonLabels[s.reason]||s.reason)).join('\n')}</pre>
      </details>}
      {run.parallel?.task?<p className="notice">此任务由并行任务组管理。请在任务组整合后，从整合运行申请回写。</p>:
        published?<p className="row online"><Check/>已回写原工作区</p>:
        pending&&publication?<button className="outline" disabled={busy} onClick={()=>visit(publication)}>查看待处理的回写申请</button>:<>
        <p className="muted">{allowed?'申请时将重新核对版本，未登记的文件不会回写。需独立审批。':
          '任务完成、审查通过并且有可回写的文件后，才能申请回写。'}</p>
        <button className="primary" disabled={busy||!allowed}
          onClick={()=>request(url+'/publish')}><GitPullRequest/>申请回写</button>
      </>}
      {!run.parallel&&!active(run.state)&&!pending&&<div className="discard">
        {confirm?<div className="notice">
          <p>清理会永久删除隔离目录，包括未回写的修改和测试产物。原工作区保留。</p>
          <div className="row end">
            <button className="outline" onClick={()=>setConfirm(false)}>保留工作树</button>
            <button className="stop outline" disabled={busy} onClick={()=>discard(run.id)}>确认清理</button>
          </div>
        </div>:<button className="stop" disabled={busy} onClick={()=>setConfirm(true)}><Trash2/>清理隔离工作树</button>}
      </div>}
    </>}
  </div>
}
