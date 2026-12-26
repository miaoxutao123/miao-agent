import {useEffect,useRef,useState} from 'react'
import {invoke} from '@tauri-apps/api/core'
import {ArrowUp,Check,Plus,RefreshCw,ShieldCheck,Square,WandSparkles,X} from 'lucide-react'
import {api} from './api'
import type {Reading} from './Perception'

type Action='check'|'uncheck'|'expand'|'collapse'|'select'|'fill'|'preview'
export type Actionable={id:number;name:string;role:string;enabled:boolean;state?:string;action?:Action}
type Step={id:number;action:Action;value?:string}
type Result={id:number;action:Action;state:'verified'|'stale'|'uncertain';before?:string;after?:string}
type Receipt={status:'completed'|'cancelled'|'stopped'|'stale'|'uncertain';results:Result[];note?:string;refreshed?:Reading}
const verbs:Record<Action,string>={check:'勾选',uncheck:'取消勾选',select:'选中',expand:'展开',collapse:'折叠',fill:'填写',preview:'点击预览'}
const states:Record<string,string>={off:'未勾选',on:'已勾选',selected:'已选中',unselected:'未选中',expanded:'已展开',collapsed:'已折叠',empty:'空白',filled:'已填写',ready:'待预览',visible:'结果可见'}
const status={completed:'操作结束',cancelled:'已取消',stopped:'已停止',stale:'窗口或控件有变化',uncertain:'操作结果未确认'}
const resultLabel={verified:'已核验',stale:'目标有变化',uncertain:'未确认'}
export const canAct=(c:Actionable)=>!!(c.enabled&&c.name.trim()&&c.state&&c.action&&Object.hasOwn(verbs,c.action))

function SpokenReceipt({record,total}:{record:Receipt;total:number}){
  const [url,show]=useState(''),[waiting,wait]=useState(false),[note,tell]=useState('')
  const token=useRef(''),player=useRef<HTMLAudioElement>(null)
  useEffect(()=>{
    const audio=player.current
    return ()=>audio?.pause()
  },[url])
  useEffect(()=>()=>{if(token.current){
    void api('voice',{action:'interrupt',token:token.current}).catch(()=>{})
    token.current=''
  }},[])
  async function prepare(){
    const verified=record.results.filter(r=>r.state==='verified').length
    const id=token.current=crypto.randomUUID().replaceAll('-','')
    wait(true);tell('')
    try{
      // Deliberately omit control names, window titles, user input, goals and provider notes.
      const result=await api<{wav:string}>('voice',{action:'speak',token:id,language:'zh-CN',
        text:status[record.status]+'。计划'+total+'步，其中'+verified+'步已核验。'})
      if(token.current===id)show('data:audio/wav;base64,'+result.wav)
    }catch{if(token.current===id)tell('本机语音不可用。')}
    finally{if(token.current===id){wait(false);token.current=''}}
  }
  return <div className="row rc-speech-result">
    {url?<audio aria-label="本机回执摘要" ref={player} src={url} controls/>:
      <button className="outline" disabled={waiting} onClick={prepare}>{waiting?'合成中…':'合成本机回执语音'}</button>}
    <small>{note||'仅朗读状态与步数，手动播放。'}</small>
  </div>
}

function validText(text:string){
  return /^[A-Za-z0-9\u3400-\u9fff][A-Za-z0-9\u3400-\u9fff ._()-]{0,79}$/.test(text)
    &&text.trim()===text&&!/^(sk-|as_sk_|aiza|aq\.|ghp_|github_pat_|bearer |akia)/i.test(text)
}

export function DesktopActions({ticket,controls,selected,focus,onRunning,onProgress,adopt,draft=''}:{
  draft?:string
  ticket:string;controls:Actionable[];selected?:Actionable;focus:(id:number)=>void;onRunning:(v:boolean)=>void
  onProgress:(checked:number,unknown:number)=>void;adopt:(data:Reading)=>void
}){
  const [goal,edit]=useState(draft),[steps,plan]=useState<Step[]>([]),[loading,pending]=useState(false)
  const [running,run]=useState(false),[spent,consume]=useState(false),[note,tell]=useState(''),[receipt,save]=useState<Receipt>()
  const counter=useRef(0),locked=useRef(false)
  useEffect(()=>()=>{counter.current++},[])
  const eligible=controls.filter(canAct)
  const items=new Map(eligible.map(c=>[c.id,c]))
  const addable=selected&&items.has(selected.id)&&!steps.some(s=>s.id===selected.id)
  const fill=steps.some(s=>s.action==='fill')
  const preview=steps.findIndex(s=>s.action==='preview')
  const orderOk=preview<0||preview===steps.length-1&&steps[preview-1]?.action==='fill'
  const valid=steps.length>0&&orderOk&&steps.every(s=>s.action!=='fill'||validText(s.value||''))
  async function propose(){
    if(!goal.trim()||loading||spent)return
    pending(true);plan([]);tell('')
    const active=++counter.current
    try{
      const result=await api<{steps:Step[];reason:string}>('desktop/plan',{action:'plan',goal:goal.trim(),
        controls:eligible.map(({id,role,name,state,action})=>({id,role,name,state,action}))})
      if(counter.current!==active)return
      // Field values never come from a plan or survive replanning.
      const suggestions=result.steps.map(({id,action})=>{
        if(!items.has(id)||items.get(id)?.action!==action)throw Error()
        return {id,action}
      })
      if(suggestions.length>5||new Set(suggestions.map(s=>s.id)).size!==suggestions.length)throw Error()
      plan(suggestions)
      if(suggestions.length)focus(suggestions[0].id)
      else tell(result.reason==='ambiguous'?'有同名控件，请按位置手动添加。':result.reason==='requires_fill'?
        '选择一个空白字段，紧接着添加预览操作。':'未找到完整可执行的方案，请核对当前状态。')
    }catch{if(active===counter.current)tell('未生成计划。请检查本机 Strata 服务、控件名称和输入内容。')}
    finally{if(active===counter.current)pending(false)}
  }
  async function execute(){
    if(!valid||spent||locked.current)return
    locked.current=true
    const active=++counter.current
    onRunning(true);consume(true);run(true);tell('');edit('')
    plan(steps.map(({id,action})=>({id,action})))
    try{
      const record=await invoke<Receipt>('execute_desktop',{ticket,steps})
      if(active===counter.current){
        save(record)
        onProgress(record.results.filter(r=>r.state==='verified').length,
          record.results.filter(r=>r.state==='uncertain').length)
      }
    }catch{
      if(active===counter.current){
        onProgress(0,steps.length)
        tell('无法核实最终状态，请在目标窗口检查。不会自动重试。')
      }
    }finally{if(active===counter.current){onRunning(false);run(false)}}
  }
  async function stop(){
    tell('正在请求停止，已完成的操作会保留。')
    try{await invoke('stop_perception')}catch{tell('停止未确认，请检查目标窗口。')}
  }
  if(!eligible.length)return <p className="res-help">当前快照没有可操作的控件，仍可查看位置。</p>
  return <section className="res-card d8">
    <div className="row spread"><h3>操作计划 · {eligible.length} 个候选</h3><small>一次授权，最多 5 步</small></div>
    {!spent&&<>
      <div className="row d8-goal">
        <input aria-label="操作目标" placeholder="只描述步骤，例如填写零件编号后预览" autoComplete="off" spellCheck={false}
          value={goal} disabled={loading} maxLength={320} onChange={e=>{edit(e.target.value);plan([]);tell('')}}/>
        <button className="outline" onClick={propose} disabled={!goal.trim()||loading||eligible.length>100}><WandSparkles/>{loading?'规划中…':'本机规划'}</button>
      </div>
      <small>{eligible.length>100?'超过 100 个候选，请按位置手动添加。':'Qwen4 仅接收目标和可操作控件的名称、类型、状态与编号。'}也可从左侧直接选取。</small>
      {addable&&selected?.action&&<button className="outline d8-add" disabled={loading||steps.length>=5||preview>=0||
        selected.action==='preview'&&steps.at(-1)?.action!=='fill'}
        onClick={()=>{plan([...steps,{id:selected.id,action:selected.action!}]);tell('')}}><Plus/>{verbs[selected.action]}「{selected.name}」</button>}
      {selected?.action==='preview'&&preview<0&&<small className="d9-hint">预览须紧跟填写，且为最后一步。请先选择空白输入框。</small>}
    </>}
    {steps.map((s,i)=>{
      const item=items.get(s.id)!,result=receipt?.results.find(r=>r.id===s.id)
      return <div className="d8-step" key={s.id}>
        <div className="row"><button className="grow" onClick={()=>focus(s.id)}>{i+1}. {verbs[s.action]}「{item.name}」</button>
          <small>{states[item.state!]||item.state}</small>
          {spent?<small className={result?.state==='verified'?'good':'risk'}>
            {result?resultLabel[result.state]+(result.after?' · '+(states[result.after]||result.after):''):running?'等待':'无回执'}</small>:
            <><button aria-label={'上移第 '+(i+1)+' 步'} disabled={!i} onClick={()=>{
              const copy=[...steps];copy.splice(i,1);copy.splice(i-1,0,s);plan(copy)}}><ArrowUp/></button>
            <button aria-label={'移除第 '+(i+1)+' 步'} onClick={()=>plan(steps.filter(v=>v!==s))}><X/></button></>}
        </div>
        {!spent&&s.action==='fill'&&<>
          <input className="d9-text" aria-label={'填写内容 '+item.name} autoComplete="off" spellCheck={false} maxLength={80}
            placeholder="输入普通编号或标题，不要填写隐私信息" value={s.value||''}
            onChange={e=>plan(steps.map(v=>v===s?{...v,value:e.target.value}:v))}/>
          {s.value&&!validText(s.value)&&<small className="risk d9-hint">限 80 字以内的普通编号或标题，首字符为汉字或英数，不接受凭据。</small>}
        </>}
      </div>
    })}
    {fill&&!spent&&<small className="d9-hint">填写内容只交给本机宿主，Windows 确认框会显示原文。目标应用可能自行联网。</small>}
    {!spent&&preview>=0&&<small className={'d9-hint '+(orderOk?'':'risk')}>{orderOk?
      '核对预览中是否新出现“Preview: 编号”或“预览：编号”。未确认时不会重试。':'请把预览移到最后一步，紧跟填写。'}</small>}
    {steps.length>0&&!spent&&<div className="row spread d8-finish">
      <small>核对顺序后在 Windows 弹窗确认。Ctrl + Alt + F9 停止后续步骤。</small>
      <button className="primary" disabled={loading||!valid} onClick={execute}><ShieldCheck/>核对并执行</button></div>}
    {running&&<button className="outline d8-add" onClick={stop}><Square/>停止操作 · Ctrl + Alt + F9</button>}
    {receipt&&<>
      <p role="status" className={receipt.status==='completed'?'good':'sense-warning'}>
        {receipt.status==='completed'&&<Check/>}{status[receipt.status]} · {receipt.results.filter(r=>r.state==='verified').length}/{steps.length} 步已核验。{receipt.note}</p>
      <SpokenReceipt record={receipt} total={steps.length}/>
      {receipt.refreshed?<div className="row d8-finish">
        <button className="outline" onClick={()=>adopt(receipt.refreshed!)}><RefreshCw/>采用最新快照</button>
        <small>仅更新本窗口结构。旧步骤不会延续。</small></div>:<small>请重新选窗核对最新状态。</small>}
    </>}
    {note&&!receipt&&<p role="status" className="sense-warning">{note}</p>}
  </section>
}
