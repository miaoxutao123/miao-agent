import {useEffect,useRef,useState} from 'react'
import {ArrowLeft, Bookmark, ChevronRight, History, Play, RotateCw, X} from 'lucide-react'
import {api,ApiError,errorText,Run,status,usePoll} from './api'

type Mark={seq:number;at:number;step_id?:string;title:string;completed:number;total:number;steps:number;files:number}
type Checkpoint=Mark & {run_id:string;session:string;state:string;reason:string;action:keyof typeof actions;task?:string;group_id?:string}
type Details={current:Checkpoint;history:(Mark&{kind:string})[]}
const actions={resume:'继续任务',restore:'核验并恢复',approval:'前往审批',reconcile:'前往核对',active:'查看进度',inspect:'查看运行'}
const kinds:Record<string,string>={plan:'生成计划',edit:'编辑完成',test:'测试回执',milestone:'阶段完成',review_vote:'复核意见',
  paused:'暂停',approval:'审批记录',restored:'断点恢复',interrupted:'执行中断',finished:'已结束'}
const timestamp=(at:number)=>new Date(at*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})
type Props={initial:string;dismiss:()=>void;visit:(session:string,id:string)=>void}
export function Checkpoints({initial,dismiss,visit}:Props){
  const dialog=useRef<HTMLDialogElement>(null)
  const [rid,open]=useState(initial)
  const [search,query]=useState('')
  const [filter,choose]=useState('')
  const [tick,refresh]=useState(0)
  const [consent,confirm]=useState<number>()
  const [busy,wait]=useState(false)
  const [failure,fail]=useState('')
  const path='runs/'+rid+'/checkpoints'
  const list=usePoll(rid?'':'checkpoints',()=>api<{items:Checkpoint[]}>('checkpoints'),3500,tick)
  const detail=usePoll(rid?path:'',()=>api<Details>(path),0,tick)
  const current=detail.value?.current
  const error=list.error||detail.error||failure
  useEffect(()=>{dialog.current?.showModal()},[])
  function select(id:string){open(id);fail('');confirm(undefined)}
  async function resume(item:Checkpoint){
    const verify=item.action==='restore'
    if(verify&&consent!==item.seq){confirm(item.seq);return}
    wait(true);fail('');confirm(undefined)
    try{
      const result=await api<Run>('runs/'+item.run_id+'/resume?async=1',{
        checkpoint_seq:item.seq,...(verify?{verify_receipt:true}:{})
      })
      visit(result.session,result.id)
    }catch(error){
      const message=error instanceof ApiError&&error.code===409?'断点已变化或回执未通过核验，请查看最新记录。':''
      fail(message+errorText(error));refresh(n=>n+1)
    }finally{wait(false)}
  }
  const rows=list.value?.items.filter(i=>(!filter||filter===i.action)&&
    [i.title,i.reason,i.session,i.run_id,i.task,i.group_id].join(' ').toLowerCase().includes(search.trim().toLowerCase()))
  return <dialog className="checkpoint" ref={dialog} aria-label="任务断点" onCancel={e=>{if(busy)e.preventDefault();else dismiss()}}>
    <div className="row spread">
      {rid?<button disabled={busy} onClick={()=>select('')}><ArrowLeft/>全部断点</button>:<h3><Bookmark/>任务断点</h3>}
      <div className="row">
        <button aria-label="刷新断点" disabled={busy} onClick={()=>{fail('');confirm(undefined);refresh(n=>n+1)}}><RotateCw/></button>
        <button aria-label="关闭断点" disabled={busy} onClick={dismiss}><X/></button>
      </div>
    </div>
    {error&&<p className="notice" role="alert">{error}</p>}
    {!rid?<div className="checkpoint-list">
      <div className="row query-checkpoints">
        <input className="grow" aria-label="查找断点" placeholder="搜索阶段、任务、会话或编号" value={search} onChange={e=>query(e.target.value)}/>
        <select aria-label="断点操作" value={filter} onChange={e=>choose(e.target.value)}>
          <option value="">全部操作</option>
          {Object.entries(actions).map(([key,label])=><option key={key} value={key}>{label}</option>)}
        </select>
      </div>
      <small>最近 50 个未结束的隔离任务 · {rows?.length??'—'} 条匹配</small>
      {rows?.map(i=><button key={i.run_id} onClick={()=>select(i.run_id)} className="snapshot">
        <div className="grow">
          <div className="row"><b className="cut">{i.task?i.task+' · ':''}{i.title||i.session}</b>
            <span className={'badge '+i.state}>{status(i.state)}</span></div>
          <small>{i.reason} · {i.completed}/{i.total} 阶段 · {timestamp(i.at)} · {i.run_id.slice(0,8)}</small>
        </div>
        {actions[i.action]}<ChevronRight/>
      </button>)}
      {!rows?.length&&!error&&<p className="muted">{rows?'没有匹配的任务断点。':'正在读取断点…'}</p>}
    </div>:current?<div className="checkpoint-detail">
      <div className="row spread">
        <h3>{current.task?current.task+' · ':''}{current.title||current.session}</h3>
        <span className={'badge '+current.state}>{status(current.state)}</span>
      </div>
      <small>{current.reason} · {current.run_id.slice(0,8)} · 断点 #{current.seq}</small>
      <div className="progress-strip">
        <b>{current.completed} / {current.total} 阶段完成</b>
        <span>{current.files} 个文件 · {current.steps} 次推理</span>
        <progress value={current.completed} max={Math.max(current.total,1)}/>
      </div>
      <div className="row spread actions">
        {['resume','restore'].includes(current.action)?
          <>
            <button disabled={busy} onClick={()=>visit(current.session,rid)}>打开原运行</button>
            {consent!==current.seq&&<button className="primary" disabled={busy||!!detail.error} onClick={()=>resume(current)}>
              <Play/>{busy?'正在处理…':actions[current.action]}
            </button>}
          </>:<button className="outline" onClick={()=>visit(current.session,rid)}>{actions[current.action]}<ChevronRight/></button>}
      </div>
      {consent===current.seq&&<div className="notice">
        核对本机工具的已完成回执及整个隔离工作树。通过后继续执行后续步骤。核验失败时保留现场，不会重放中断的操作。
        <div className="row end">
          <button onClick={()=>confirm(undefined)}>返回</button>
          <button className="primary" onClick={()=>resume(current)}>确认核验并恢复</button>
        </div>
      </div>}
      <h3><History/>断点历史</h3>
      <div className="checkpoint-log">
        {detail.value?.history.map(h=><div className="row" key={h.seq}>
          <small>{timestamp(h.at)}</small>
          <b>{kinds[h.kind]||h.kind}</b>
          <span className="grow">{h.title||h.step_id||'准备任务'}</span>
          <small>{h.completed}/{h.total}　#{h.seq}</small>
        </div>)}
      </div>
    </div>:!error&&<p className="muted">正在读取任务进度…</p>}
  </dialog>
}

export function StageControls({run,open,act,busy}:{run:Run;open:()=>void;act:(path:string,body:object)=>void;busy:boolean}){
  const stage=run.plan?.find(s=>s.state==='active')
  const canPause=['ready','inferring','waiting'].includes(run.state)&&stage?.id!=='review'&&!run.cancel_requested&&!run.pause_requested
  return <div className="stage-controls">
    <button onClick={open}><Bookmark/>查看任务断点</button>
    {canPause&&<label>
      <input type="checkbox" disabled={busy} checked={!!run.pause_after_step}
        onChange={e=>act('runs/'+run.id+'/pause',{after_step:e.target.checked})}/>
      本阶段通过后暂停
    </label>}
  </div>
}
