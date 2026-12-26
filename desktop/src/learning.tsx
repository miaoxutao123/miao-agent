import {useState} from 'react'
import {BookPlus,ThumbsDown,ThumbsUp} from 'lucide-react'
import {api,Run} from './api'

export function MemoryVote({id,label}:{id:string;label:string}){
  const [busy,lock]=useState(false),[editor,open]=useState(false),[text,edit]=useState(''),[note,tell]=useState('')
  async function vote(value:'helpful'|'wrong'|'neutral'){
    lock(true);tell('')
    const correction=value==='wrong'&&text.trim()?text.trim():undefined
    try{
      await api('recall',{action:'feedback',run_id:id,label,vote:value,...(correction?{correction}:{})})
      tell(value==='helpful'?'已记录有用反馈。':value==='neutral'?'已撤销本轮反馈。待核对建议需单独处理。':
        correction?'本版已暂停引用，更正内容等待核对。':'本版已暂停引用。')
      edit('');open(false)
    }catch{tell('记忆已变化或服务不可用，请重新核对来源。')}
    finally{lock(false)}
  }
  return <div className="lr-vote">
    <div className="row"><button disabled={busy} onClick={()=>vote('helpful')}><ThumbsUp/>有用</button>
      <button disabled={busy} onClick={()=>open(!editor)}><ThumbsDown/>有误</button>
      <button disabled={busy} onClick={()=>vote('neutral')}>撤销反馈</button></div>
    {editor&&<>
      <textarea rows={2} aria-label="更正记忆" placeholder="可填写新的完整内容，核对后才生效" value={text} onChange={e=>edit(e.target.value)}/>
      <button className="outline" disabled={busy} onClick={()=>vote('wrong')}>{text.trim()?'暂停此版并提交更正':'暂停引用此版'}</button>
    </>}
    <small role="status">{note}</small>
  </div>
}

export function Lesson({run,remember,local}:{run:Run;remember?:()=>void;local?:boolean}){
  const [key,name]=useState(''),[text,edit]=useState(''),[kind,choose]=useState('success')
  const [busy,lock]=useState(false),[notice,tell]=useState('')
  if(run.mode!=='single'||run.state!=='completed'||(!local&&!['role:main','model:qwen4'].includes(run.selector)))return null
  async function submit(){
    lock(true);tell('')
    try{
      await api('recall',{action:'lesson',run_id:run.id,key:key.trim(),text:text.trim(),outcome:kind})
      name('');edit('');tell('请在项目记忆中核对建议。')
    }catch{tell('只支持已完成的本机模型 运行。请检查内容与来源。')}
    finally{lock(false)}
  }
  return <details className="r-evidence lr-lesson">
    <summary><BookPlus/>从本轮记录经验</summary>
    <p>只把你填写的结论提交为建议。来源会绑定到本轮运行。</p>
    <div className="row">
      <select aria-label="经验分类" value={kind} onChange={e=>choose(e.target.value)}>
        <option value="success">成功经验</option><option value="correction">错误纠正</option></select>
      <input value={key} onChange={e=>name(e.target.value)} maxLength={100} aria-label="经验主题" placeholder="适用场景或主题"/>
    </div>
    <textarea value={text} onChange={e=>edit(e.target.value)} rows={3} aria-label="经验正文" placeholder="哪些做法值得复用，适用条件是什么？"/>
    <div className="row"><button disabled={busy||!key.trim()||!text.trim()} className="outline" onClick={submit}>提交经验建议</button>
      <button onClick={remember}>打开项目记忆</button></div>
    <small role="status">{notice}</small>
  </details>
}
