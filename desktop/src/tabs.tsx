import {useEffect,useRef,useState} from 'react'
import {X} from 'lucide-react'
import {Session,status} from './api'

type Tab={session:string;rid:string;title:string}
export function TaskTabs({current,sessions,visible,visit}:{
  current:Tab;sessions?:Session[];visible:boolean;visit:(session:string,rid:string)=>void
}){
  const [tabs,setTabs]=useState<Tab[]>([])
  const selected=useRef<HTMLButtonElement>(null)
  const {session,rid,title}=current
  useEffect(()=>{
    if(!session||!rid||!title)return
    setTabs(prev=>prev.some(t=>t.session===session)?prev.map(t=>t.session===session?{session,rid,title}:t):
      [...prev,{session,rid,title}])
  },[session,rid,title])
  useEffect(()=>{
    if(visible)selected.current?.parentElement?.scrollIntoView({block:'nearest',inline:'nearest'})
  },[session,tabs,visible])
  if(!visible||!tabs.length||tabs.length===1&&session===tabs[0].session)return null
  function close(tab:Tab,index:number){
    const remaining=tabs.filter(t=>t.session!==tab.session)
    setTabs(remaining)
    if(tab.session===session){
      const next=remaining[index]||remaining.at(-1)
      visit(next?.session||'',next?.rid||'')
    }
  }
  return <div className="task-tabs" aria-label="任务标签" role="tablist" onKeyDown={e=>{
    if(!['ArrowLeft','ArrowRight'].includes(e.key))return
    e.preventDefault()
    const index=tabs.findIndex(t=>t.session===session)
    const next=tabs[(index+(e.key==='ArrowLeft'?-1:1)+tabs.length)%tabs.length]
    visit(next.session,next.rid)
    requestAnimationFrame(()=>selected.current?.focus())
  }}>
    {tabs.map((tab,i)=>{
      const row=sessions?.find(s=>s.session===tab.session&&s.run_id===tab.rid)
      const active=tab.session===session
      return <div key={tab.session} className={active?'chosen':''}>
        <button type="button" role="tab" title={tab.title+(row?' · '+status(row.state):'')} aria-selected={active}
          ref={active?selected:undefined} onClick={()=>visit(tab.session,tab.rid)}>
          {(row?.state==='waiting'||row?.state==='unknown')&&<i className="alertdot"/>}
          <span className="cut">{tab.title}</span>
        </button>
        <button type="button" className="close-tab" title="关闭标签，任务继续运行" aria-label={'关闭标签 '+(i+1)}
          onClick={()=>close(tab,i)}><X/></button>
      </div>
    })}
  </div>
}
