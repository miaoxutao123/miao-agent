import {useEffect,useRef,useState} from 'react'
import {Check,CircleAlert,FolderLock,KeyRound,LockKeyhole,Monitor,ShieldCheck,Timer,Trash2,X} from 'lucide-react'
import {api} from './api'
import './variables.css'

const locations={
  project:['项目级','仅当前项目可用',FolderLock],
  agent:['Agent 级','本机此安装下的所有项目可用',Monitor],
  temporary:['临时','仅本会话可用，服务停止后失效',Timer],
  direct:['直接发送','向模型发送原文',CircleAlert]
} as const
type Scope=keyof typeof locations
type Variable={name:string;scope:Exclude<Scope,'direct'>;ref:string}
type Match={index:number;kind:string;name:string;existing?:Scope[]}
type Choice={index:number;name:string;scope:Scope;replace?:boolean}
type Decision={secret_choices?:Array<Choice|{index:number;scope:'direct'}>;direct_confirmed?:true}
type Review={matches:Match[];items:Variable[];finish:(result:Decision|null)=>void}
const valid=(name:string)=>/^[A-Z][A-Z0-9_]{0,63}$/.test(name)
const stored=(scope:unknown)=>scope==='project'||scope==='agent'||scope==='temporary'
async function variables(session:string){
  const {items}=await api<{items:Variable[]}>('variables'+(session?'?session='+encodeURIComponent(session):''))
  if(!Array.isArray(items)||items.some(v=>!v||!stored(v.scope)||typeof v.name!=='string'||!valid(v.name)||
      v.ref!=='{{secret:'+v.scope+':'+v.name+'}}'))throw new Error('无法读取变量名')
  return items
}

export function useSecretReview(){
  const [pending,setPending]=useState<Review>()
  async function inspect(text:string,session:string):Promise<Decision|null>{
    const {matches}=await api<{matches:Match[]}>('variables/inspect?session='+encodeURIComponent(session),{text})
    if(!Array.isArray(matches)||matches.some((m,i)=>!m||m.index!==i||typeof m.name!=='string'||!valid(m.name)||
      typeof m.kind!=='string'||m.existing!==undefined&&(!Array.isArray(m.existing)||!m.existing.every(stored))))
      throw new Error('无法检查消息')
    if(!matches.length)return {}
    const items=await variables(session)
    return new Promise(resolve=>setPending({matches,items,finish:result=>{setPending(undefined);resolve(result)}}))
  }
  return {inspect,dialog:pending&&<SecretReview {...pending}/>}
}

function useDialog(){
  const ref=useRef<HTMLDialogElement>(null)
  useEffect(()=>{const dialog=ref.current!;dialog.showModal();return()=>dialog.close()},[])
  return ref
}

function SecretReview({matches,items,finish}:Review){
  const dialog=useDialog()
  const [choices,setChoices]=useState<Choice[]>(()=>matches.map(({index,name})=>({index,name,scope:'project'})))
  const [confirm,setConfirm]=useState(false)
  const back=useRef<HTMLButtonElement>(null)
  useEffect(()=>{if(confirm)back.current?.focus()},[confirm])
  const direct=choices.filter(c=>c.scope==='direct').length
  const problems=choices.map(({index,name,scope,replace})=>{
    if(scope==='direct')return ''
    if(!valid(name))return '用大写字母开头，只填大写字母、数字和下划线，最多 64 个字符。'
    if(choices.some(c=>c.index!==index&&c.name===name&&c.scope===scope))return '同一范围内的变量名不能重复。'
    const match=matches[index]
    if((name===match.name&&match.existing?.includes(scope))||items.some(v=>v.scope===scope&&v.name===name))
      return replace?'replaced':'exists'
    return ''
  })
  function update(i:number,patch:Partial<Choice>){
    setChoices(prev=>prev.map(c=>c.index===i?{index:i,name:c.name,scope:c.scope,...patch}:c))
  }
  function submit(){
    if(direct&&!confirm){setConfirm(true);return}
    finish({secret_choices:choices.map(c=>c.scope==='direct'?{index:c.index,scope:c.scope}:c),
      ...(direct?{direct_confirmed:true}:{})})
  }
  return <dialog ref={dialog} className="secret-sheet" aria-labelledby="secret-title" onCancel={()=>finish(null)}>
    <div className="row">
      <span className={'secret-mark'+(confirm?' risk':'')}>{confirm?<CircleAlert/>:<ShieldCheck/>}</span>
      <div className="grow">
        <h2 id="secret-title">{confirm?'确认发送敏感原文？':'检测到敏感信息'}</h2>
        <small>{confirm?'最后确认 · 仅本次消息':'本机检查 · 尚未发送给模型'}</small>
      </div>
      <button aria-label="取消发送" onClick={()=>finish(null)}><X/></button>
    </div>
    {confirm?<div className="secret-warning" role="alert">
      你将直接发送第 {choices.filter(c=>c.scope==='direct').map(c=>c.index+1).join('、')} 项。
      模型会收到这些原文，聊天历史和导出文件也会保留原文。请确认你接受这一风险。
    </div>:<>
      <p>保存为变量后，模型和会话历史只会看到变量引用。请为每项选择使用范围。</p>
      <div className="secret-list">{choices.map(({index:i,name,scope,replace})=>{
        const problem=problems[i]
        return <section key={i} className="secret-item">
          <div className="row"><KeyRound/><strong>{i+1} / {matches.length}　{matches[i].kind}</strong></div>
          {scope!=='direct'&&<label className="secret-name">变量名
            <input aria-label={'变量名 '+(i+1)} value={name} spellCheck={false} autoComplete="off"
              onChange={e=>update(i,{name:e.target.value.toUpperCase()})}/>
          </label>}
          <div className="secret-options" role="group" aria-label={'使用范围 '+(i+1)}>
            {(Object.keys(locations) as Scope[]).map(key=>{
              const [title,desc,Icon]=locations[key]
              return <button key={key} aria-pressed={scope===key} aria-label={title} className={key==='direct'?'risk':''}
                onClick={()=>{if(scope!==key)update(i,{scope:key})}}>
                <Icon/><span className="grow"><b>{title}</b><small>{desc}</small></span>{scope===key&&<Check/>}
              </button>
            })}
          </div>
          {problem==='exists'||problem==='replaced'?<label className="secret-warning row">
            <input type="checkbox" checked={!!replace} onChange={e=>update(i,e.target.checked?{replace:true}:{})}/>
            此范围已有同名变量，我确认覆盖原值
          </label>:problem?<p className="risk" role="alert">{problem}</p>:scope==='direct'?
            <div className="secret-warning">模型、聊天历史和导出文件都会看到原文。</div>:
            <div className="secret-ref"><LockKeyhole/>发送为 <code>{'{{secret:'+scope+':'+name+'}}'}</code></div>}
        </section>
      })}</div>
    </>}
    <div className="row end secret-actions">
      <button ref={back} onClick={()=>confirm?setConfirm(false):finish(null)}>{confirm?'返回修改':'取消，保留草稿'}</button>
      <button key={confirm?'confirm':'review'} className={'primary'+(confirm?' danger':'')} disabled={problems.some(p=>p&&p!=='replaced')} onClick={submit}>
        {confirm?'确认发送原文':direct?'继续确认':'保存并发送'}
      </button>
    </div>
  </dialog>
}

export function VariableManager({session,close}:{session:string;close:()=>void}){
  const dialog=useDialog()
  const [items,setItems]=useState<Variable[]>()
  const [target,select]=useState<Variable>()
  const [error,setError]=useState(false),[busy,setBusy]=useState(false)
  useEffect(()=>{variables(session).then(setItems).catch(()=>setError(true))},[session])
  async function forget(item:Variable){
    setBusy(true);setError(false)
    try{
      await api('variables/forget',{name:item.name,scope:item.scope,session})
      setItems(prev=>prev?.filter(v=>v!==item));select(undefined)
    }catch{setError(true)}
    finally{setBusy(false)}
  }
  return <dialog ref={dialog} className="secret-sheet" aria-label="变量管理" onCancel={close}>
    <div className="row"><span className="secret-mark"><KeyRound/></span><h2 className="grow">变量管理</h2>
      <button aria-label="关闭" onClick={close}><X/></button></div>
    <p>这里只显示引用。移除变量后，依赖该变量的操作可能无法继续。</p>
    {error&&<p role="alert" className="risk">变量操作失败，请关闭后重试。</p>}
    <div className="secret-list">
      {items?.map(item=><div key={item.ref} className="secret-item">
        <div className="row"><b>{locations[item.scope][0]}</b><code className="grow">{item.ref}</code>
          <button aria-label={'移除 '+item.name} disabled={busy} onClick={()=>select(item)}><Trash2/></button></div>
        {item===target&&<div className="row end"><button disabled={busy} onClick={()=>select(undefined)}>取消</button>
          <button className="risk" disabled={busy} onClick={()=>forget(item)}>确认移除</button></div>}
      </div>)}
      {!error&&!items?.length&&<p>{items?'暂无可用变量':'正在读取变量名…'}</p>}
    </div>
  </dialog>
}
