import {invoke} from '@tauri-apps/api/core'
import {useEffect, useRef, useState} from 'react'

export type Session = {session:string; title:string; run_id:string; state:string; updated_at:number; run_count:number}
export type ProjectDefaults={isolated:boolean;test_profile:string;max_reworks:number}
export type Workspace = {run_snapshot?:boolean;demo?:boolean;demo_reason?:string|null;project:string; workspace:string; preferences?:ProjectDefaults; run_counts?:Record<string,number>; tools:number; code_tools?:number; skills:number}
export type Job = {job_id:string; run_id:string; target:string; profile:string; receipt:string}
export type JobStatus = {state:string; stdout_tail:string; stderr_tail:string; stdout_bytes:number; stderr_bytes:number; exit_code:number|null; elapsed_ms?:number; cancel_requested?:boolean}
export type Log = {text:string; offset:number; next_offset:number; stream:string}
export type Event = {seq:number; at:number; kind:string; body:any}
export type Mode = 'single'|'team'|'code'|'isolated'
export const modeName = {single:'单 Agent', team:'多 Agent', code:'编码',isolated:'隔离开发'}
export const isCode=(mode:Mode)=>mode==='code'||mode==='isolated'
export type TestProfile={name:string;label:string;available:boolean;command:string;args:string[];timeout_ms:number}
export type Tree={id:string;workspace:string;source:string;head:string|null;file_count:number}
export type ReviewFile={path:string;status:string;eligible:boolean;reason?:string;before_sha256:string|null;sha256:string|null}
export type TreeDiff=Tree & {files:ReviewFile[];diff:string;truncated:boolean;skipped:{path:string;reason:string}[];published:boolean}
export type Step={id:string;title:string;state:'pending'|'active'|'completed'|'failed';summary?:string}
export type Finding={path:string;line:number;column?:number;severity:string;message:string;source?:string;code?:string}
export type Review={votes?:{model:string;verdict:string;summary:string;findings?:Finding[]}[];verdict:'pass'|'changes_requested';summary:string;round?:number;findings?:Finding[]
  model?:string;checked?:string[];unverified?:string[]}
export type Handoff={run_id:string;summary:string}
export type CheckScope={scope?:'targeted'|'full';targets?:string[]}
export type Models = Record<string,{tools:boolean;reliability?:{completed:number;failed:number;unknown:number}; via_proxy?:boolean;local_strata?:boolean; retry_at?:number; max_inflight:number; inflight:number; queued?:number;window_tokens?:number;
  price?:{input_micros_per_million:number;output_micros_per_million:number}|null}>
export type TeamModels={planner?:string;workers?:string[]}
export function modelLabel(alias:string,m:Models[string]){
  const window=m.window_tokens?' · 窗口 '+m.window_tokens.toLocaleString('en-US'):''
  const price=m.price?' · 每百万 Token 输入 '+m.price.input_micros_per_million/1e6+
    ' / 输出 '+m.price.output_micros_per_million/1e6:m.price===null?' · 未定价':''
  return alias+' · 排队 '+(m.queued||0)+window+price
}
export type Meter = {model:string;requests:number;completed:number;metered:number;unmetered:number;unknown:number;
  input_tokens:number;output_tokens:number;cost_micros:number|null;reserved_micros:number}
export type Usage = {project:string;budget_micros:number|null;spent_micros:number;reserved_micros:number;models:Meter[]}
export type Edit = {path:string;old:string;new:string;expected_sha256:string}
export type Change = {change_id:string;run_id:string;rolled_back:boolean;
  files:{path:string;sha256:string;before_sha256:string|null;bytes:number}[]}
export type RunRow = {id:string; session:string; message_id:string; text:string; state:string; selector:string; mode:Mode; steps:number; updated_at:number}
export type MergeFingerprints={base_sha256:string;variants_sha256:Record<string,string>}
export type Approval = {id:string; state:string; fingerprint:string; expires:number; body:{name:string;
  arguments:{path:string;old:string;new:string;content:string;target?:string;edits?:Edit[];profile?:string;change_id?:string;query?:unknown;ref?:string};
  binding?:{command?:string;args?:string[];timeout_ms?:number;identity?:string;cache?:string;files?:Change['files'];source_run?:string;targets?:string[];parallel_group?:string
    server?:string;version?:string;tool?:string;connection?:string;schema_sha256?:string;upstream_sha256?:string;transport?:string;origin?:string
    ref?:string;revision?:string;service?:string
    resolutions?:Record<string,string|(MergeFingerprints&{merged_sha256:string})>;agents?:Record<string,string[]>}}}
export type AutoMode='auto'|'smart'

// Only the owner's binding can select a destination. Never dump transport fields.
export function variableRequest({arguments:args,binding}:Approval['body']){
  const {ref,origin,revision}=binding||{}
  if(!ref||!/^\{\{secret:(project|agent|temporary):[A-Z][A-Z0-9_]{0,63}\}\}$/.test(ref)||ref!==args.ref||
    typeof args.query!=='string'||typeof origin!=='string'||
    !/^https:\/\/(?:[a-z\d.-]+|\[[a-f\d:]+\])(?::\d+)?(?:\/[^\s?#\\\u202a-\u202e\u2066-\u2069]*)?$/i.test(origin))return
  return {ref,origin,query:args.query,revision:revision&&/^[a-f\d]{16,64}$/i.test(revision)?revision:undefined}
}

// Keep transport configuration out of approval details and receipts. Arguments never select a host.
export function remoteMcp(binding?:Approval['body']['binding']){
  if(binding?.transport!=='streamable_http')return
  const {server,tool,version,connection,schema_sha256,upstream_sha256,transport,origin}=binding
  const target=typeof origin==='string'&&/^https?:\/\/(?:[a-z\d.-]+|\[[a-f\d:]+\])(?::\d+)?$/i.test(origin)
    ?origin:'网络目标未知'
  return {server,tool,version,connection,schema_sha256,upstream_sha256,transport,origin:target}
}
type Assertion={path:string;kind:string;count:number;passed:boolean;example?:{input:string;expected:string;actual:string}}
type ReviewVote={model:string;request_id:string;verdict:'allow'|'manual'|'unavailable';reason:string}
export type Judge=ReviewVote & {
  routing?:{policy:'risk'|'always'|'local';target:'manual'|'strong'|'local';factors:string[]}
  prediction?:{agrees:boolean;request_id:string;basis?:string}
  checks?:Assertion[];review?:ReviewVote;signals?:string[];model_reason?:string;intent?:'match'|'other'|'unclear';risk?:'low'|'high'|'unclear'}
export type Engineering={
  state:'planning'|'editing'|'repair'|'passed'|'blocked';files:string[];callers:string[]
  interfaces:{path:string;symbol:string;before:string;after:string}[]
  findings:{path:string;line:number;source:string;message:string}[]
  compiled:string[];repairs:number;full_passed:boolean
}
export type AutoGrant = {
  mode?:AutoMode;paths?:string[]
  judging?:{operation_id:string;model:string;request_id:string;paths:string[]}
  state:'active'|'stopped'|'expired'|'exhausted'|'ended'
  used:number;limit:number;expires_at:number;reason?:string|null
  history:{at:number;operation_id:string;fingerprint:string;name:string;paths:string[];allowed:boolean;reason:string;judge?:Judge}[]
}
export type Run = RunRow & {
  recall?:{reason?:string;sources:import('./recall').Evidence[]}
  auto?:AutoGrant|null;engineering?:Engineering|null
  answer?:string;pending?:Approval;failure?:{reason?:string};cancel_requested?:boolean;pause_requested?:boolean;pause_after_step?:boolean
  test_profile?:string;isolation?:Tree;plan?:Step[];review?:Review;published?:boolean;discarded?:boolean
  reviews?:Review[];depends_on?:string;handoff?:Handoff;max_reworks?:number
  parallel?:{id:string;task:string|null}
  team_models?:TeamModels
}
export type Agent = {agent:string;model?:string; task:string; state:string; answer?:string; error?:string; sources?:unknown[]}

export class ApiError extends Error {
  constructor(public code:number, message:string) { super(message) }
}

const localErrors:Record<string,string>={
  'predecessor must be complete':'前序任务尚未完成。',
  'predecessor review did not pass':'前序隔离任务尚未通过复核。',
  'predecessor changes must be published first':'前序修改尚未回写或已经回滚，请重新选择关联任务。',
  'position outside document':'行号或列号超出当前文件范围，请核对位置。',
  'no interrupted operation':'该操作已处理，请刷新查看。',
  'failed attempt unavailable, unverified or out of retries':'这次失败已处理、需核对，或已用完组重试次数，请刷新后确认。',
  'model unavailable or worker lacks tools':'所选模型不可用，编码成员需要支持工具的模型。',
  'unknown dependency or cycle':'请检查前置任务是否存在，以及依赖中是否有循环。',
  'planner returned an invalid task graph':'规划结果无法组成有效依赖图，可调整目标或改为手动分工。',
  'planning receipt unknown; no automatic resubmission':'未收到规划回执。请检查模型用量，服务不会自动重发。',
  'group not ready for integration':'任务组当前不能整合，请查看成员进度。',
  'group is not resumable':'该任务组现在无需恢复调度。',
  'resolve all pending runs before discarding':'存在尚未结束的运行，请先处理审批或核对回执。',
  'parallel worktrees discarded':'该任务组的隔离工作树已经清理。',
  'integration exceeds one edit_files batch':'整合内容超出单批编辑限制。请缩小改动范围。',
  'resolutions must match the current conflicts':'冲突列表已变化，请刷新候选并重新选择。',
  'isolation unavailable':'隔离工作树已不可用，请核对清理状态。'
}

// Panels sometimes ask for the same snapshot in one render. Only share outstanding GETs.
// Neither values nor rejected requests survive completion. POST never shares a promise.
type ResponseData={status:number;data:any}
const pendingReads=new Map<string,Promise<ResponseData>>()
export async function api<T>(path:string,body?:object):Promise<T>{
  const read=body==null
  if(!read)pendingReads.clear()
  const request=(read&&pendingReads.get(path))||invoke<ResponseData>('agent',{path,body:body??null})
  if(read)pendingReads.set(path,request)
  try{
    const {status,data}=await request
    if(status>=400) throw new ApiError(status,status===401?'身份验证失败，请检查启动令牌':localErrors[data.error]||data.error||'请求失败')
    return data as T
  }finally{
    if(!read)pendingReads.clear()
    else if(pendingReads.get(path)===request)pendingReads.delete(path)
  }
}

export function errorText(error:unknown) {
  return error instanceof Error?error.message:String(error)
}

export async function importAsset<T>(target:'library'|'media'){
  const result=await invoke<{status:number;data:T}|null>('import_asset',{target})
  if(!result)return null
  if(result.status>=400)throw new Error('导入失败')
  return result.data
}

// Separate tools have no secret choice form. Keep credential-like prompts in the local owner check.
export async function checkPublicInput(text:string){
  const data=await api<{matches:unknown[]}>('variables/inspect',{text})
  return Array.isArray(data.matches)&&!data.matches.length
}

// One request at a time. Discard replies for an old session, operation or page.
export function usePoll<T>(key:string, load:(previous?:T)=>Promise<T>, ms:number|((value:T)=>number), tick:string|number=0) {
  const current=useRef(load)
  current.current=load
  const rate=useRef(ms)
  rate.current=ms
  const interval=typeof ms==='number'?ms:'dynamic'
  const failed=useRef(false)
  const last=useRef<{key:string;value:T}|null>(null)
  const [state,set]=useState<{key:string;value?:T;error?:string}>({key})
  useEffect(()=>{
    let closed=false, timer:number|undefined, loading=false
    const visible=()=>{
      if(!document.hidden&&timer!==undefined&&!loading){
        window.clearTimeout(timer)
        void update()
      }
    }
    async function update(){
      timer=undefined
      loading=true
      let delay=interval===0?0:2500
      try {
        const previous=last.current?.key===key?last.current.value:undefined
        const value=await current.current(previous)
        if(!closed){
          // Avoid re-rendering the shell for unchanged, bounded navigation snapshots.
          const same=value===previous||(previous!==undefined&&/^(workspace|models|jobs|sessions\d+)$/.test(key)
            &&JSON.stringify(previous)===JSON.stringify(value))
          if(!same||last.current?.key!==key||failed.current){
            failed.current=false
            last.current={key,value}
            set(last.current)
          }
          delay=typeof rate.current==='number'?rate.current:rate.current(value)
        }
      }catch(error){
        if(!closed){
          failed.current=true
          const message=errorText(error)
          set(prev=>prev.key===key&&prev.error===message?prev:{key,value:prev.key===key?prev.value:undefined,error:message})
        }
      }finally{loading=false}
      // Keep active runs and approval notifications responsive in the background.
      if(!closed&&delay>0)timer=window.setTimeout(update,document.hidden&&delay>=2500?Math.max(15000,delay):delay)
    }
    if(key){
      void update()
      if(interval!==0)document.addEventListener('visibilitychange',visible)
    }
    return ()=>{closed=true;window.clearTimeout(timer);document.removeEventListener('visibilitychange',visible)}
  },[key,interval,tick])
  return state.key===key?state:{key}
}

type Snapshot={run:Run;events:Event[]}
const refreshRate=({run}:Snapshot)=>{
  if(['waiting','unknown','paused'].includes(run.state))return 1500
  if(active(run.state))return 250
  // A second client can publish or discard a finished worktree.
  return run.isolation&&!run.discarded?5000:0
}
export function useRun(id:string,tick:number,combined=false){
  return usePoll<Snapshot>(id,async(previous)=>{
    const prev=previous?.events??[]
    const after=prev.at(-1)?.seq||0
    const path='runs/'+id
    const eventsPath=path+'/events?after='+after
    // Older local servers still use two requests, in terminal snapshot order.
    const result=combined?await api<Snapshot>(eventsPath+'&snapshot=1'):undefined
    const run=result?.run??await api<Run>(path)
    const delta=result?.events??await api<Event[]>(eventsPath)
    if(!delta.length&&previous&&JSON.stringify(previous.run)===JSON.stringify(run))return previous
    const events=delta.length?prev.concat(delta):prev
    return {run,events}
  },refreshRate,tick)
}

export const active=(state:string)=>!['completed','cancelled','blocked'].includes(state)
export const status=(s:string)=>({
  waiting:'等待审批',ready:'准备中',inferring:'生成中',delegating:'子任务执行中',running:'执行中',queued:'排队中',completed:'已完成',
  paused:'已暂停',active:'进行中',pending:'待处理',changes_requested:'需修改',
  ready_to_merge:'待整合',integrating:'整合中',reviewed:'已复核',published:'已回写',discarded:'已清理',
  unknown:'回执待核对',blocked:'已停止',cancelled:'已取消',succeeded:'成功',failed:'失败',timed_out:'超时',
  interrupted:'执行中断',denied:'已拒绝',ok:'成功',approved:'已批准',dispatching:'派发中'
} as Record<string,string>)[s]||s
export const time=(at:number)=>new Date(at*1000).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})
export const json=(x:unknown)=>JSON.stringify(x,null,2)
