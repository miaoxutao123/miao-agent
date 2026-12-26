import {useEffect,useRef,useState,type DragEvent} from 'react'
import {FileCode2,Paperclip,Search,X} from 'lucide-react'
import {api,usePoll} from './api'
import type {Listing} from './files'

// Only project-relative paths can enter the message. Browser File bytes are never read.
export function withReferences(text:string,paths?:string[]){
  return paths?.length?text+'\n\n工作区引用文件（相对路径）\n'+JSON.stringify(paths):text
}

export function useReferences(selected:string[]=[],select:(paths:string[])=>void){
  const [open,toggle]=useState(false),[names,match]=useState<string[]>([])
  const [filter,search]=useState('')
  const [hover,highlight]=useState(false)
  const dragging=useRef('')
  const panel=useRef<HTMLDivElement>(null)
  const {value,error}=usePoll(open?'project/tree':'',()=>api<Listing>('project/tree'),0)
  function show(files:string[]=[]){
    match(files);search('');toggle(true)
    requestAnimationFrame(()=>panel.current?.querySelector('input')?.focus())
  }
  function close(){toggle(false);highlight(false);dragging.current=''}
  useEffect(()=>{if(!open)return
    const escape=(e:KeyboardEvent)=>{if(e.key==='Escape')close()}
    window.addEventListener('keydown',escape)
    return()=>window.removeEventListener('keydown',escape)
  },[open])
  const files=value?.files?.filter(f=>(!names.length||names.includes(f.path.split('/').at(-1)!))&&
    f.path.toLowerCase().includes(filter.toLowerCase()))
  function attach(path:string){if(!selected.includes(path))select([...selected,path])}
  function onDrop(e:DragEvent){
    if(!dragging.current&&!e.dataTransfer.types.includes('Files'))return
    e.preventDefault()
    highlight(false)
    if(dragging.current){
      attach(dragging.current)
      close()
    }else show(Array.from(e.dataTransfer.files).map(file=>file.name))
  }
  return {selected,select,close,
    drop:{
      onDragOver:(e:DragEvent)=>{
        if(dragging.current||e.dataTransfer.types.includes('Files')){
          e.preventDefault()
          e.dataTransfer.dropEffect='copy'
          highlight(true)
        }
      },
      onDragLeave:(e:DragEvent)=>{if(!(e.relatedTarget instanceof Node&&e.currentTarget.contains(e.relatedTarget)))highlight(false)},
      onDrop
    },
    hover,
    button:<button type="button" aria-label="引用项目文件" title="引用项目文件，也可拖入文件匹配项目内的同名路径"
      aria-expanded={open} onClick={()=>open?close():show()}><Paperclip/></button>,
    browser:open&&<div className="ref-browser" ref={panel} role="group" aria-label="选择项目文件">
      <div className="row spread">
        <label className="row grow"><Search/><input aria-label="搜索项目文件" placeholder="输入文件名或路径" value={filter}
          onChange={e=>search(e.target.value)}/></label>
        <button onClick={close} aria-label="关闭文件引用"><X/></button>
      </div>
      <small>{names.length?'仅按文件名匹配，请确认要引用的项目路径。':'点击或拖至下方输入区。仅发送主工作区内的相对路径。'}</small>
      <div className="ref-list">{files?.slice(0,60).map(f=><button key={f.path} type="button" draggable
        onDragStart={e=>{dragging.current=f.path;e.dataTransfer.effectAllowed='copy';e.dataTransfer.setData('application/x-miao-ref',f.path)}}
        onDragEnd={()=>{dragging.current='';highlight(false)}}
        disabled={selected.includes(f.path)} onClick={()=>attach(f.path)}>
        <FileCode2/><span className="cut">{f.path}</span>
      </button>)}
      {error?<p role="alert">{error}</p>:!value?<p>正在读取项目索引…</p>:!files?.length?<p>未找到匹配的项目文件</p>:null}
      {((files?.length||0)>60||value?.truncated)&&<small>仅显示部分项目文件，可输入更完整的路径。</small>}</div>
    </div>
  }
}
