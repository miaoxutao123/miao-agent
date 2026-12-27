import {useEffect,useRef,useState} from 'react'
import {invoke} from '@tauri-apps/api/core'
import {ArrowRight,ChevronLeft,ClipboardCheck,Command,ExternalLink,FolderOpen,LifeBuoy,MessageSquareText,ShieldCheck,X} from 'lucide-react'
import type {Workspace} from './api'
import {Mark} from './timeline'

type Props={ws?:Workspace;onModels:()=>void;offline:boolean;hasDraft:boolean;sample:()=>void;enter:boolean}
export type HelpPage='guide'|'about'
const key='miao.start.v1'
export const isDemo=(ws?:Workspace)=>ws?.demo??(ws?.project==='demo')
export function useGuide(){
  const [page,setPage]=useState<HelpPage>()
  const [fresh,first]=useState(()=>{try{return localStorage.getItem(key)!=='done'}catch{return true}})
  function dismiss(){
    first(false)
    try{localStorage.setItem(key,'done')}catch{/* Only the current window retains this choice. */}
  }
  return {page,setPage,fresh,dismiss}
}

export function Guide({ws,offline,hasDraft,sample,enter,end,onModels}:{end:()=>void}&Props){
  const [step,move]=useState(0)
  const demo=isDemo(ws)
  const status=offline?'本机服务未连接':!ws?'正在连接工作区…':demo?'离线演示':'已连接'
  const keys=enter?'Enter':'Ctrl + Enter'
  const steps=[
    {title:'核对工作区',Icon:FolderOpen,
      body:demo?'这里显示演示所用的文件夹。可先试用，也可以配置本机或云端模型，重启后打开自己的项目。':'下方是本窗口可用的项目目录。需要切换时，从侧栏的工作区菜单打开一个你信任的文件夹。'},
    {title:demo?'了解离线演示':'了解本次授权',Icon:ShieldCheck,
      body:demo?'演示仅支持单 Agent，使用固定回复。发送 demo 后，可检查读取请求和写入差异，再选择允许或拒绝。演示中的操作也会影响当前文件夹。':
        '单 Agent 适合问答，多 Agent 适合分工，编码模式可用隔离副本。提交前核对模型和范围，云端模型可能收到任务材料。'},
    {title:'试试第一条消息',Icon:MessageSquareText,
      body:hasDraft?'已为你保留现有草稿。关闭指引后，可以继续编辑。':
        '先把示例放入输入框，检查后再按 '+keys+' 发送。示例不会自动执行。'}
  ]
  const {title,Icon,body}=steps[step]
  return <section className="quick-guide" aria-label="快速上手">
    <div className="row spread">
      <span className="guide-step"><Icon/> 快速上手　{step+1} / {steps.length}</span>
      <button className="guide-skip" onClick={end}>{step===2?'完成':'跳过指引'}</button>
    </div>
    <div aria-live="polite"><h3>{title}</h3><p>{body}</p>
      {!step&&<div className="guide-status"><span className={offline?'bad':'online'}>{status}</span>
        <code title={ws?.workspace}>{ws?.workspace||'等待工作区信息'}</code><button className="guide-models" onClick={onModels}>模型与 API</button></div>}
      {step===1&&<div className="guide-status"><ClipboardCheck/>遇到审批时，先查看目标和改动内容。</div>}
      {step===2&&!hasDraft&&<div className="guide-status">{demo?'demo':sampleText}</div>}
    </div>
    <div className="row spread guide-footer">
      <span className="guide-dots" aria-hidden="true">{steps.map((s,i)=><i key={s.title} data-current={step===i}/>)}</span>
      <div className="row">{step>0&&<button onClick={()=>move(step-1)}><ChevronLeft/>上一步</button>}
        {step<2?<button className="primary" onClick={()=>move(step+1)}>下一步<ArrowRight/></button>
        :hasDraft?<button className="primary" onClick={end}>继续编辑</button>
        :<button className="primary" disabled={!ws||offline} onClick={()=>{end();sample()}}>填入示例<ArrowRight/></button>}</div>
    </div>
  </section>
}

export const sampleText='不用调用工具，帮我列一份新项目的启动清单。'
export function DemoNote({ws,open,fill,onModels}:{ws:Workspace;onModels:()=>void;open:()=>void;fill?:()=>void}){
  return <div className="demo-hint">
    <span><LifeBuoy/> 离线演示</span>
    <small>当前使用固定回复。添加模型后，重启应用即可使用。</small>
    <button onClick={onModels}>模型与 API</button>
    {fill&&<button onClick={fill}>填入 demo</button>}<button onClick={open}>如何使用</button>
  </div>
}

export function Help({page,change,close,...props}:Props&{page:HelpPage;change:(page:HelpPage)=>void;close:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null)
  const [linkError,notice]=useState(false)
  useEffect(()=>{dialog.current?.showModal()},[])
  const demo=isDemo(props.ws)
  async function author(){
    try{await invoke('open_project_home');notice(false)}catch{notice(true)}
  }
  return <dialog className="intro-dialog" aria-label="帮助与关于" ref={dialog} onCancel={close}>
    <div className="row spread intro-head">
      <div className="row"><button aria-pressed={page==='guide'} onClick={()=>change('guide')}>快速上手</button>
        <button aria-pressed={page==='about'} onClick={()=>change('about')}>关于 Miao</button></div>
      <button aria-label="关闭帮助" onClick={close}><X/></button>
    </div>
    {page==='guide'?<>
      <Guide {...props} end={close}/>
      <div className="intro-keys"><h3><Command/>常用快捷键</h3>
        <div><span>搜索工具、会话和作业</span><kbd>Ctrl + K</kbd></div>
        <div><span>发送消息</span><kbd>{props.enter?'Enter':'Ctrl + Enter'}</kbd></div>
        <div><span>关闭面板</span><kbd>Esc</kbd></div>
        <div><span>打开帮助</span><kbd>F1</kbd></div>
      </div>
    </>:<div className="about-body">
      <div className="about-logo"><Mark/><div><h2>MiaoAgent</h2><small>版本 1.1.0 · Windows x64</small></div></div>
      <p>面向个人项目的桌面助手。可以在工作区里问答、核对资料、编写代码和组织跨应用任务。</p>
      <div className="about-meta">
        <div><span>作者</span><button title="用默认浏览器打开作者的 GitHub 主页" onClick={author}>@miaoxutao123 <ExternalLink/></button></div>
        {linkError&&<small role="status">未能打开浏览器。作者主页为 github.com/miaoxutao123</small>}
        <div><span>本机服务</span><b>{props.offline?'未连接':!props.ws?'连接中':demo?'离线演示':'AgentFlow 在线'}</b></div>
        <div><span>使用许可</span><b>非商业使用</b></div>
      </div>
      <p>不授权 Anthropic 及其控制的实体使用，详见随附的 LICENSE。</p>
      <h3>数据与隐私</h3>
      <p>对话和索引保存在本机。选择外部模型或网络工具时，请先检查发送的内容。项目凭据不应写入普通对话。</p>
      <h3>第三方组件</h3>
      <p>桌面基于 Tauri、React 与 WebView2。第三方组件及模型保留各自许可，详见随附的第三方声明。</p>
    </div>}
    {demo&&page==='about'&&<div className="guide-demo"><b>如何退出演示</b><p>打开「模型与 API」，填写服务地址和密钥，拉取或手动输入模型，设为默认后重启。</p><button className="outline" onClick={props.onModels}>模型与 API</button></div>}
  </dialog>
}
