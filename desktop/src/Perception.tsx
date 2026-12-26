import {useEffect, useRef, useState} from 'react'
import {invoke} from '@tauri-apps/api/core'
import {AppWindow, Check, Crosshair, EyeOff, Image, Keyboard, Layers3, Scan, Search, ShieldCheck, Square, Trash2} from 'lucide-react'
import './perception.css'
import {api} from './api'
import {Actionable,canAct,DesktopActions} from './desktop-actions'

type Control = Actionable & {id:number; parent:number|null; role:string; name:string; enabled:boolean; rect:[number,number,number,number]}
export type Reading = {
  ticket?:string; width:number; height:number; dpi:number; controls:Control[]; note:string|null; preview:string|null
  truncated:boolean; protected:boolean; elapsed_ms:number
}
const label = (c:Control) => c.name || c.role
function ancestors(c:Control, items:Map<number,Control>){
  const names:string[]=[]
  let parent=c.parent
  while(parent!==null){
    const group=items.get(parent)
    if(!group || group.id>=c.id)break
    names.unshift(label(group))
    parent=group.parent
  }
  return names.join(' › ')
}
function place(c:Control, s:Reading){
  const [x,y,w,h]=c.rect
  return {left:(100*x/s.width)+'%',top:(100*y/s.height)+'%',width:(100*w/s.width)+'%',height:(100*h/s.height)+'%'}
}

function Instructions({waiting}:{waiting:boolean}){
  return <section className="sense-guide">
    <div className="sense-symbol"><AppWindow/><Crosshair/></div>
    <h2>{waiting?'请切换到目标应用':'在窗口里找到控件'}</h2>
    <p>查看按钮、菜单和标签页的位置、名称及状态。<br/>可由本机规划操作，先核对再授权执行。</p>
    <ol>
      <li><span>{waiting?<Check/>:1}</span>在左侧选择是否需要一帧画面，然后开始选窗。</li>
      <li className={waiting?'sense-current':''}><span>2</span><div>切换到目标窗口，在 30 秒内按下 <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>F8</kbd>。</div></li>
      <li><span>3</span>在 Windows 弹窗中核对窗口和范围，确认后回到此处。</li>
    </ol>
  </section>
}

type Point=[number,number]
function Ground({image,onPoint}:{image:string;onPoint:(point:Point|null)=>void}){
  const [question,ask]=useState(''),[review,confirm]=useState(false)
  const [waiting,wait]=useState(false),[message,report]=useState('')
  const live=useRef(true)
  useEffect(()=>{live.current=true;return ()=>{live.current=false;onPoint(null)}},[])
  async function locate(){
    if(!review||waiting||!question.trim())return
    confirm(false);wait(true);onPoint(null);report('')
    try{
      const {point,model}=await api<{point:Point|null;model:string}>('desktop/ground',
        {action:'locate',image,question:question.trim(),confirmed:true,protected:false})
      if(!live.current)return
      if(model==='qwen4'&&Array.isArray(point)&&point.length===2&&point.every(n=>Number.isInteger(n)&&n>=0&&n<=1000)){
        onPoint(point);report('参考位置 · 左起 '+point[0]/10+'% · 顶部向下 '+point[1]/10+'%')
      }else report('未能可靠定位，请换一种描述。')
    }catch{if(live.current)report('定位失败，请核对问题及本机 Qwen4 视觉服务。')}
    finally{if(live.current)wait(false)}
  }
  return <div className="res-card sense-ground">
    <h3><Crosshair/>单帧视觉定位</h3>
    <small>只在当前图上标点，位置可能有误。不会点击、生成操作或保存图片。</small>
    <div className="row">
      <input aria-label="定位问题" placeholder="描述要找的目标，例如右侧的导出按钮" maxLength={240} autoComplete="off"
        disabled={waiting} value={question} onChange={e=>{ask(e.target.value);confirm(false);onPoint(null);report('')}}/>
      {!review&&<button className="outline" disabled={!question.trim()||waiting} onClick={()=>confirm(true)}>{waiting?'定位中…':'核对本帧'}</button>}
    </div>
    {review&&<div className="sense-warning">仅本次将上方这一帧画面和定位问题发送给本机 Qwen4。请确认不含敏感内容。
      <div className="row end"><button onClick={()=>confirm(false)}>取消</button>
      <button className="primary" onClick={locate}>允许本次定位</button></div></div>}
    {message&&<small role="status">{message}</small>}
  </div>
}

export function Perception({active=true,draft=''}:{active?:boolean;draft?:string}){
  const [point,onPoint]=useState<Point|null>(null)
  const [initial,stage]=useState(draft)
  const [data,setData]=useState<Reading|null>(null)
  const [at,setAt]=useState('')
  const [pixels,setPixels]=useState(false)
  const [show,setShow]=useState(false)
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState('')
  const [query,setQuery]=useState('')
  const [choice,choose]=useState<number|null>(null)
  const [running,setRunning]=useState(false)
  const [progress,update]=useState({verified:0,unknown:0,batches:0})
  const bound=useRef(false)
  const version=useRef(0)
  const inFlight=useRef(false)
  const abort=()=>{
    ++version.current
    if(inFlight.current||bound.current)void invoke('stop_perception').catch(()=>{})
    bound.current=false
    inFlight.current=false
  }
  const clear=()=>{
    stage('')
    abort();setRunning(false);update({verified:0,unknown:0,batches:0})
    setData(null); setQuery(''); choose(null); setBusy(false); setShow(false); setPixels(false); setNotice('')
  }
  useEffect(()=>{
    if(!active)clear()
    return abort
  },[active])

  async function read(){
    if(inFlight.current || !active)return
    const id=++version.current
    inFlight.current=true
    if(data)stage('')
    setBusy(true); setData(null); setNotice(''); choose(null); setQuery('')
    try{
      if(bound.current){await invoke('stop_perception');bound.current=false}
      if(id!==version.current)return
      const result=await invoke<Reading|null>('perceive_window',{pixels})
      if(id!==version.current)return
      if(result){
        bound.current=!!result.ticket;setData(result); setShow(!!result.preview); setAt(new Date().toLocaleTimeString('zh-CN'))
      }else setNotice('本次读取已取消。')
    }catch(err){
      if(id===version.current)setNotice(typeof err==='string'?err:'当前环境无法启动原生窗口感知。')
    }finally{
      if(id===version.current){inFlight.current=false; setBusy(false); setPixels(false)}
    }
  }
  function adopt(next:Reading){
    stage('')
    // A fresh snapshot replaces the previous ticket, IDs and image. No old text is copied.
    bound.current=!!next.ticket
    setData(next);setShow(false);setPixels(false);setQuery('');choose(null);setNotice('')
    setAt(new Date().toLocaleTimeString('zh-CN'))
  }
  const controls=data?.controls||[]
  const items=new Map(controls.map(c=>[c.id,c]))
  const q=query.trim().toLowerCase()
  const matches=controls.filter(c=>!q || (c.name+' '+c.role).toLowerCase().includes(q))
  const selected=matches.find(c=>c.id===choice) || (q && matches.length===1 ? matches[0] : undefined)
  const path=selected&&ancestors(selected,items)

  return <div className="sense-layout">
    <section className="res-pane tint sense-side">
      <h2><Scan/>桌面操作</h2>
      <p className="res-help">每次读取一个窗口。切换应用要重新授权，仅保留本次流程的进度。</p>
      {initial&&!data&&<div className="d9-progress">
        <small>语音目标草稿 · 选窗后可编辑</small>
        <p>{initial}</p>
        <button onClick={()=>stage('')}>移除草稿</button>
      </div>}
      {progress.batches>0&&<div className="d9-progress">
        <b>本次进度 · {progress.batches} 批</b>
        <small>已核验 {progress.verified} 步　待核对 {progress.unknown} 步</small>
        {progress.unknown>0&&<small className="risk">请先在原窗口检查结果，勿重复操作。</small>}
        {!data&&<button disabled={running} onClick={clear}>结束流程</button>}
      </div>}
      <label className="row"><input type="checkbox" checked={pixels} disabled={busy} onChange={e=>setPixels(e.target.checked)}/>同时查看一帧窗口画面</label>
      {pixels&&<small className="sense-warning">画面可能包含敏感内容。请先收起隐私信息。</small>}
      {busy?<button className="outline" onClick={clear}><Square/>停止读取</button>:
        <button className="primary" disabled={running} onClick={()=>void read()}><Crosshair/>{progress.batches?'继续到下一窗口':data?'重新选择窗口':'选择窗口'}</button>}
      <div role="status">{notice&&<p className="sense-warning">{notice}</p>}
        {busy&&<p className="sense-wait"><Keyboard/>等待选窗、授权或读取完成…</p>}</div>
      {data?<div className="sense-results">
        <div className="row res-search"><Search/><input placeholder="查找名称或控件类型" aria-label="查找控件" autoComplete="off"
          value={query} onChange={e=>{setQuery(e.target.value); choose(null)}}/></div>
        <small aria-live="polite">{matches.length} / {controls.length} 项{q && matches.length>1 && !selected?' · 请选择一项核对位置':''}</small>
        {matches.map(c=><button key={c.id} className="res-entry" aria-pressed={selected===c} onClick={()=>choose(c.id)}>
          <span className="grow"><b className="cut">{label(c)}</b><small className="cut">{c.role} · {c.rect[0]}, {c.rect[1]}</small></span>
          {!c.enabled?<small>已禁用</small>:canAct(c)?<small className="good">可操作</small>:null}
        </button>)}
        {!matches.length&&<p className="res-empty">{!controls.length?'窗口未提供可定位的控件。':'未找到匹配项。'}</p>}
      </div>:<p className="sense-private"><ShieldCheck/>仅在本机临时显示。不会上传、写入知识库或操纵鼠标键盘。</p>}
    </section>
    <section className="res-pane sense-output">
      {!data?<Instructions waiting={busy}/>:<>
        <div className="row spread sense-toolbar">
          <h2><AppWindow/>窗口快照</h2>
          <div className="row">
            {data.preview&&<button className="outline" onClick={()=>setShow(!show)}>{show?<Layers3/>:<Image/>}{show?'只看结构':'显示画面'}</button>}
            <button className="outline" onClick={clear}><Trash2/>清除</button>
          </div>
        </div>
        <small>{at} · {data.width} × {data.height} px · {data.dpi} DPI · 用时 {data.elapsed_ms} ms</small>
        {data.note&&<p className="sense-warning">{data.note}</p>}
        {data.truncated&&<p className="sense-warning">读取达到限制或控件不可用，仅显示已取得的部分。</p>}
        {data.protected&&<p className="sense-wait"><EyeOff/>已跳过受保护的控件。</p>}
        {!data.ticket&&<p className="res-help">没有可操作的控件，可重新选择窗口。</p>}
        {data.ticket&&<DesktopActions key={data.ticket} ticket={data.ticket} controls={controls} draft={initial}
          selected={selected} onRunning={setRunning} focus={id=>{setQuery('');choose(id)}}
          adopt={adopt} onProgress={(verified,unknown)=>update(old=>({
            batches:old.batches+1,verified:old.verified+verified,unknown:old.unknown+unknown
          }))}/>}
        <div className="sense-canvas"><div className="sense-frame"
            style={{aspectRatio:data.width+'/'+data.height,width:'min(100%, '+(data.width/data.height*48)+'vh)'}}>
          {show && data.preview&&<img src={data.preview} draggable={false} alt="已授权窗口的单帧预览"/>}
          {matches.filter(c=>c!==selected).map(c=><i key={c.id} style={place(c,data)} data-on={c.enabled}/>)}
          {selected&&<i className="sense-mark" style={place(selected,data)}/>}
          {show&&point&&<span role="img" aria-label="本机视觉参考点" className="sense-point" style={{left:point[0]/10+'%',top:point[1]/10+'%'}}/>}
        </div></div>
        {show&&data.preview&&data.protected===false&&!running&&<Ground image={data.preview} onPoint={onPoint}/>}
        {selected?<div className="res-card sense-detail">
          {path&&<small>{path} › </small>}<b>{label(selected)}</b>
          <p>{selected.role} · {selected.enabled?'已启用':'已禁用'} · 左上角 ({selected.rect[0]}, {selected.rect[1]}) · {selected.rect[2]} × {selected.rect[3]} px</p>
        </div>:<p className="res-help">从列表选择一项查看位置。虚线框代表已禁用的控件。</p>}
        <small>坐标相对于快照左上角。移动或滚动后需重新选择。切换面板即清除快照。</small>
      </>}
    </section>
  </div>
}
