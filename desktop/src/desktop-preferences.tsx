import {useEffect,useRef,useState} from 'react'
import {createPortal} from 'react-dom'
import {ChevronRight,Puzzle,Settings2,SlidersHorizontal,X} from 'lucide-react'

const defaults={theme:'system',size:'regular',wrap:false,enter:false,notify:true,tabs:true}
type Preferences=typeof defaults
type Update=(next:Partial<Preferences>)=>void
const key='miao.appearance.v1'

// Keep workspace paths, conversation data, model choices and permissions out of browser storage.
export function usePreferences(){
  const [value,set]=useState<Preferences>(()=>{
    try{return {...defaults,...JSON.parse(localStorage.getItem(key)||'{}')}}
    catch{return defaults}
  })
  useEffect(()=>{
    const mode=matchMedia('(prefers-color-scheme:dark)')
    const apply=()=>{
      const root=document.documentElement.dataset
      root.theme=value.theme==='system'?(mode.matches?'dark':'light'):value.theme
      root.font=value.size
      root.wrap=String(value.wrap)
    }
    apply()
    mode.addEventListener('change',apply)
    return ()=>mode.removeEventListener('change',apply)
  },[value])
  const [temporary,warn]=useState(false)
  const update:Update=next=>{
    const merged={...value,...next}
    set(merged)
    try{localStorage.setItem(key,JSON.stringify(merged));warn(false)}
    catch{warn(true)}
  }
  return {value,update,temporary}
}

export function PreferencesPanel({value,update,temporary,onHelp,onModels,onExtensions}:ReturnType<typeof usePreferences>&{onHelp?:(page:'guide'|'about')=>void;onModels:()=>void;onExtensions:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null)
  function toggle(id:'wrap'|'enter'|'notify'|'tabs',label:string){
    return <label className="row spread switch">{label}
      <input type="checkbox" role="switch" checked={value[id]} onChange={e=>update({[id]:e.target.checked})}/>
    </label>
  }
  return <>
    <button type="button" title="设置" aria-label="设置" onClick={()=>dialog.current?.showModal()}><Settings2/></button>
    {createPortal(<dialog ref={dialog} className="ws-sheet preferences" aria-label="设置">
      <div className="row spread"><h3>设置</h3><button aria-label="关闭设置" onClick={()=>dialog.current?.close()}><X/></button></div>
      <button type="button" className="row pref-models" onClick={()=>{dialog.current?.close();onModels()}}>
        <SlidersHorizontal/>模型与 API<ChevronRight/>
      </button>
      <button type="button" className="row pref-models" onClick={()=>{dialog.current?.close();onExtensions()}}>
        <Puzzle/>扩展<ChevronRight/>
      </button>
      <h4>外观</h4>
      <label>主题<select aria-label="主题" value={value.theme} onChange={e=>update({theme:e.target.value})}>
        <option value="system">跟随系统</option><option value="light">浅色</option><option value="dark">深色</option>
      </select></label>
      <label>对话字号<select aria-label="对话字号" value={value.size} onChange={e=>update({size:e.target.value})}>
        <option value="small">紧凑</option><option value="regular">标准</option><option value="large">大号</option>
      </select></label>
      {toggle('wrap','代码块自动换行')}
      <h4>对话</h4>
      {toggle('tabs','显示任务标签栏')}
      {toggle('enter','按 Enter 发送，Shift + Enter 换行')}
      {toggle('notify','后台通知')}
      <hr/>
      <p className="muted">{temporary?'本机存储不可用，设置仅对本窗口生效。':'外观和对话偏好保存在本机。'}项目默认值在工作区面板设置，自动审批仅对单轮有效。</p>
      <div className="row spread pref-tray">
        <div className="row">{onHelp&&<><button onClick={()=>{dialog.current?.close();onHelp('guide')}}>快速上手</button>
          <button onClick={()=>{dialog.current?.close();onHelp('about')}}>关于 Miao</button></>}</div>
        <button onClick={()=>update(defaults)}>恢复默认</button>
      </div>
    </dialog>,document.body)}
  </>
}
