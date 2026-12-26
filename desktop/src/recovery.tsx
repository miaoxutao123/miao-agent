import {useState} from 'react'
import {AlertCircle, FileCheck2, Search} from 'lucide-react'
import {api,json,Run,usePoll} from './api'

type RecoveryProps={
  run:Run;preview:string;busy:boolean
  act:(path:string,body:object)=>void
}

const explanations:Record<string,string>={
  gateway_receipt_lost:'推理请求已发送，网关结果尚未确认。',
  runner_receipt_lost:'工具已派发，回执缺失。请先确认实际结果。',
  job_target_changed:'作业的目标或执行配置已变化，请核对原始记录。',
  team_interrupted:'分工执行中断，请核对已完成的子任务。',
  operation_changed:'操作内容已变化，请核对原始参数。',
  compensation_failed:'恢复原文件时遇到错误，请逐个核对改动。'
}

type Images={
  operation_id:string;change_id:string;name:string;applied:boolean;rolled_back:boolean
  state:string;reason?:string
  files:{path:string;state:string;before_sha256:string|null;sha256:string;actual_sha256:string|null}[]
}
const comparison:Record<string,string>={
  after:'匹配修改后版本',before:'匹配修改前版本',mixed:'部分文件已变化',
  diverged:'与两个版本均不一致',unavailable:'无法核对'
}
const failures:Record<string,string>={
  manifest_missing:'未找到变更记录',invalid_manifest:'变更记录不可读',manifest_mismatch:'变更记录与审批操作不符',
  wrong_workspace:'变更属于其他工作区',file_unavailable:'部分文件不可读',unsupported_operation:'不支持这项操作'
}
function CompareFiles({path}:{path:string}){
  const [attempt,refresh]=useState(0)
  const {value,error}=usePoll(attempt?path:'',()=>api<Images>(path),0,attempt)
  return <div className="compare">
    <button className="outline" onClick={()=>refresh(n=>n+1)}>
      <Search/>{attempt?'重新核对文件':'核对文件状态'}
    </button>
    {error&&<p className="bad">{error}</p>}
    {attempt>0&&!value&&!error&&<p className="muted">正在读取文件状态…</p>}
    {value&&!error&&<>
      <div className="row spread">
        <b>{comparison[value.state]}</b>
        <small>只读核对</small>
      </div>
      <p className="muted">与原始编辑的前后版本比较。文件状态不能替代执行回执。</p>
      {value.reason&&<p className="bad">{failures[value.reason]||value.reason}</p>}
      {value.files.map(file=><details key={file.path}>
        <summary><code>{file.path}</code>　{comparison[file.state]}</summary>
        <pre>修改前　{file.before_sha256||'无'}{'\n'}修改后　{file.sha256}{'\n'}当前　　{file.actual_sha256||(file.state==='unavailable'?'不可读':'无')}</pre>
      </details>)}
      <small>写入标记　{value.applied?'有':'未检测到'}　回滚标记　{value.rolled_back?'有':'未检测到'}</small>
      <br/><small>变更　{value.change_id}</small>
    </>}
  </div>
}

export function Recovery({run,preview,busy,act}:RecoveryProps){
  const [note,setNote]=useState('')
  const operation=run.pending
  const reason=run.failure?.reason||''
  const path='runs/'+run.id
  const remote=operation&&['ssh_job_start','ssh_job_kill'].includes(operation.body.name)
  return <section className="review recovery" aria-label="中断核对">
    <h3><AlertCircle/>执行中断，等待核对</h3>
    <p>{explanations[reason]||'执行结果尚未确认。请核对原操作，避免重复提交。'}</p>
    {operation&&<div className="row spread">
      <code>{operation.body.name}</code><small title={operation.id}>操作 {operation.id.slice(0,8)}</small>
    </div>}
    <details><summary>查看原始请求和中断信息</summary>
      <pre>{json({failure:run.failure,operation})}</pre>
    </details>
    {preview&&<details><summary>查看未完成的输出</summary><pre>{preview}</pre></details>}
    {operation&&['edit_files','write_file','apply_patch','rollback_changes'].includes(operation.body.name)&&
      <CompareFiles path={path+'/recovery'}/>}
    {(!operation||remote)&&<button className="outline" disabled={busy} onClick={()=>act(path+'/resume?async=1',{})}>
      <Search/>{remote?'核对原作业':'查询原请求'}
    </button>}
    <details><summary>已人工核验并关闭此轮</summary>
      <p className="muted">保存核验记录后结束本轮。不会重新执行操作。</p>
      <textarea placeholder="记录核验依据" maxLength={1024} value={note} onChange={e=>setNote(e.target.value)}/>
      <button disabled={!note.trim()||busy} className="outline" onClick={()=>act(path+'/close',{note})}>
        <FileCheck2/>记录并关闭
      </button>
    </details>
  </section>
}
