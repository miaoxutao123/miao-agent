import {useEffect,useRef,useState} from 'react'
import {FileCode2,GitMerge,PencilLine,RotateCw,X} from 'lucide-react'
import {api,usePoll,MergeFingerprints} from './api'
import {Patch} from './studio'

type Manual=MergeFingerprints & {text:string}
type Selection=string|Manual
type Piece={base:string;variants:Record<string,string>;merged:string|null;conflict:boolean}
type Candidate={blocks?:Piece[];path:string;diff:string;agents:string[];conflict:boolean;resolution?:Selection
  base_text?:string;base_sha256?:string;variants:{agent:string;diff:string;text?:string;sha256?:string}[]}

function versionNote(text:string){
  const length=new TextEncoder().encode(text).length
  return length+' B · '+(text.includes('\r\n')?'CRLF':'LF')+(text.endsWith('\n')?' · 末尾换行':' · 末尾无换行')
}

function ManualMerge({file,selected,close}:{file:Candidate;selected?:Selection;close:(value?:Manual)=>void}){
  const dialog=useRef<HTMLDialogElement>(null)
  const sources=[{agent:'共同基线',text:file.base_text!,sha256:file.base_sha256},...file.variants]
  const initial=typeof selected==='object'?selected.text:
    (file.variants.find(v=>v.agent===selected)??file.variants[0]).text!
  const [original,seed]=useState(initial)
  const [draft,update]=useState(initial)
  const [replace,confirm]=useState<{agent:string;text:string}>()
  const [blocks,toggle]=useState(false)
  const conflicts=file.blocks?.filter(b=>b.conflict)||[]
  const [choices,select]=useState<Record<number,string>>({})
  const [index,focus]=useState(0)
  const selectedBlock=conflicts[index]
  const pieces=blocks?[{agent:'共同基线',text:selectedBlock.base,sha256:''},
    ...file.variants.map(v=>({agent:v.agent,text:selectedBlock.variants[v.agent],sha256:''}))]:sources
  const gutter=useRef<HTMLPreElement>(null)
  const [position,locate]=useState([1,1])
  function stage(agent:string,text:string){
    toggle(false)
    if(draft===original)load(text)
    else confirm({agent,text})
  }
  function choose(agent:string){
    select({...choices,[index]:agent})
    focus(Math.min(index+1,conflicts.length-1))
  }
  function compose(){
    let n=0
    const next=file.blocks!.map(row=>{
      if(!row.conflict)return row.merged
      const choice=choices[n++]
      return choice==='共同基线'?row.base:row.variants[choice]
    })
    stage('分块结果',next.join(''))
  }
  const tooLarge=new TextEncoder().encode(draft).length>65536
  function load(text:string){seed(text);update(text);confirm(undefined)}
  useEffect(()=>{dialog.current?.showModal()},[])
  function save(){
    const versions=Object.fromEntries(file.variants.map(v=>[v.agent,v.sha256!]))
    close({text:draft,base_sha256:file.base_sha256!,variants_sha256:versions})
  }
  return <dialog className="three-way" ref={dialog} aria-label="手动合并" onCancel={()=>close()}
    onKeyDown={e=>{
      if(!blocks||e.target instanceof HTMLTextAreaElement||e.ctrlKey||e.metaKey||e.altKey||e.nativeEvent.isComposing)return
      if(e.key==='ArrowLeft')focus(Math.max(0,index-1))
      else if(e.key==='ArrowRight')focus(Math.min(index+1,conflicts.length-1))
      else if(/^[0-6]$/.test(e.key)&&pieces[+e.key]&&!e.repeat)choose(pieces[+e.key].agent)
      else return
      e.preventDefault()
    }}>
    <div className="row spread">
      <h3><GitMerge/>手动合并　<code>{file.path}</code></h3>
      <button aria-label="关闭手动合并" onClick={()=>close()}><X/></button>
    </div>
    {!!conflicts.length&&<div className="row block-nav">
      <button aria-pressed={blocks} onClick={()=>toggle(!blocks)}>{blocks?'返回全文':'按块选用'}</button>
      {blocks&&<>
        <button disabled={!index} onClick={()=>focus(index-1)}>上一块</button>
        <small>冲突 {index+1} / {conflicts.length}</small>
        <button disabled={index===conflicts.length-1} onClick={()=>focus(index+1)}>下一块</button>
        <button className="outline" disabled={Object.keys(choices).length!==conflicts.length}
          onClick={compose}>生成合并草稿</button>
      </>}
      <small>{blocks?'← → 切换 · 数字选用 · 其余自动合并':'共 '+conflicts.length+' 处冲突'}</small>
    </div>}
    <div className="merge-sources">
      {pieces.map((source,i)=><section key={source.agent}>
        <div className="row spread"><b>{blocks&&<kbd>{i}</kbd>} {source.agent}</b>
          {blocks?<button aria-pressed={choices[index]===source.agent} onClick={()=>choose(source.agent)}>选用{source.agent}</button>
          :<button onClick={()=>stage(source.agent,source.text!)}>从{source.agent}起草</button>}
        </div>
        <pre>{source.text||'（空文件）'}</pre>
        <small title={source.sha256}>{source.sha256==='new'?'新增文件 · 无基线':versionNote(source.text!)}</small>
      </section>)}
    </div>
    {replace!==undefined&&<div className="row notice">
      用{replace.agent}替换当前草稿？
      <button onClick={()=>confirm(undefined)}>保留草稿</button>
      <button onClick={()=>load(replace.text)}>替换草稿</button>
    </div>}
    <div className="row spread"><b>合并结果</b><small>行 {position[0]} · 列 {position[1]}　{versionNote(draft)}</small></div>
    <div className="code-draft">
      <pre ref={gutter} aria-hidden="true">{draft.split('\n').map((_,i)=>i+1).join('\n')}</pre>
      <textarea wrap="off" onScroll={e=>{if(gutter.current)gutter.current.scrollTop=e.currentTarget.scrollTop}}
        onSelect={e=>{
          const field=e.currentTarget
          const lines=field.value.slice(0,field.selectionStart).split('\n')
          locate([lines.length,Array.from(lines.at(-1)!).length+1])
        }} spellCheck={false} aria-label="合并结果" value={draft} onChange={e=>{
      // Browsers normalize textarea line endings. Keep the chosen source's convention.
      update(original.includes('\r\n')?e.target.value.replaceAll('\n','\r\n'):e.target.value)
      confirm(undefined)
    }}/>
    </div>
    <div className="row spread">
      <small>{tooLarge?'文件超过单批 65,536 字节上限。':'先保存到候选。创建整合运行后，仍需审批写入。'}</small>
      <div className="row">
        <button onClick={()=>close()}>取消编辑</button>
        <button className="primary" disabled={tooLarge||blocks||replace!==undefined} onClick={save}>采用手动结果</button>
      </div>
    </div>
  </dialog>
}

// Only reconstruct lines actually present in the daemon's unified diffs.
function baseExcerpt(file:Candidate){
  const snippets=new Map<number,string>()
  for(const v of file.variants){
    let n=0
    for(const line of v.diff.split('\n')){
      const header=/^@@ -(\d+)/.exec(line)
      if(header)n=Number(header[1])
      else if(n>0&&[' ','-'].includes(line[0]))snippets.set(n++,line.slice(1))
    }
  }
  return [...snippets].sort(([a],[b])=>a-b).map(([n,line])=>n+'  '+line).join('\n')
}

type Preview={files:Candidate[];conflicts:string[]}
type Choices=Record<string,Selection>
type MergeProps={id:string;ready:boolean;busy:boolean;integrate:(resolutions:Choices)=>void}

export function MergeCandidates({id,ready,busy,integrate}:MergeProps){
  const [choices,set]=useState<Choices>({})
  const [editing,edit]=useState<Candidate>()
  const [tick,bump]=useState(0)
  const path='parallel/'+id+'/diff'
  const {value,error}=usePoll(path,()=>api<Preview>(path),0,tick)
  const remaining=value?.conflicts.filter(file=>!Object.hasOwn(choices,file)).length||0
  return <section className="merge">
    {editing&&<ManualMerge file={editing} selected={choices[editing.path]} close={value=>{
      if(value)set({...choices,[editing.path]:value})
      edit(undefined)
    }}/>}
    <div className="row spread">
      <h3><GitMerge/>合并候选 {value&&<small>{value.files.length} 个文件</small>}</h3>
      <button disabled={busy} onClick={()=>{set({});bump(n=>n+1)}}><RotateCw/>刷新候选</button>
    </div>
    {error?<p className="notice">{error}</p>:!value?<p className="muted">正在读取各工作树的改动…</p>:<>
      {value.conflicts.length>0&&<p className="notice">
        {ready?'每个冲突需选择完整版本。提供完整原文的文件也可手动合并。':'下方列出整合前各成员提交的版本，最终差异请查看整合运行。'}
      </p>}
      {value.files.map((f,i)=>{
        const selected=ready?Object.hasOwn(choices,f.path)?choices[f.path]:undefined:
          f.resolution??f.variants.find(v=>v.diff===f.diff)?.agent
        const manual=typeof selected==='object'?selected:undefined
        return <details key={f.path} className="candidate" open={f.conflict||i===0}>
        <summary><span className="row"><FileCode2/><code className="grow">{f.path}</code>
          <small>{f.agents.join(' + ')}</small>
          {f.conflict&&<span className={'badge '+(selected?'ok':'unknown')}>{manual?'手动合并':selected?'已选 '+selected:'冲突'}</span>}
        </span></summary>
        {f.conflict&&ready&&f.base_text!==undefined&&
          <button className="edit-merge outline" disabled={busy} onClick={()=>edit(f)}>
            <PencilLine/>{manual?'修改手动结果':'手动合并'} · 查看完整版本
          </button>}
        {f.conflict?<div className="compare">
          <div className="base">
            <small>共同基线 · 相关行</small>
            <pre>{baseExcerpt(f)||'无原文片段'}</pre>
          </div>
          {f.variants.map(v=><div className="variant" key={v.agent}>
          {ready?<label><input type="radio" disabled={busy} name={f.path}
            checked={choices[f.path]===v.agent} onChange={()=>set({...choices,[f.path]:v.agent})}/>
            采用 {v.agent} 的完整文件</label>:<b>{v.agent}</b>}
          {v.diff?<Patch text={v.diff}/>:<p className="muted">与基线相同</p>}
        </div>)}</div>:<Patch text={f.diff}/>}
        {manual&&<div className="merged-text">
          <div className="row spread"><b>手动合并结果</b><small>{versionNote(manual.text)}</small></div>
          <pre>{manual.text||'（空文件）'}</pre>
        </div>}
      </details>})}
      {ready&&<div className="row spread merge-next">
        <small>{remaining?'仍有 '+remaining+' 个冲突待选择':'整合到独立工作树。编辑、完整回归和回写分别审批。'}</small>
        <button className="primary" disabled={busy||!!remaining||!value.files.length} onClick={()=>integrate(choices)}>
          <GitMerge/>创建整合运行
        </button>
      </div>}
    </>}
  </section>
}
