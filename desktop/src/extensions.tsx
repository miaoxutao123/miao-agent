import {useEffect,useRef,useState} from 'react'
import {invoke} from '@tauri-apps/api/core'
import {Blocks,Check,ChevronLeft,FileText,FolderOpen,LayoutPanelLeft,Plug,Plus,RotateCw,Trash2,X} from 'lucide-react'
import './extensions.css'

type Tab='mcp'|'skills'|'pages'
type Entry={name:string;enabled:boolean;type?:string;target?:string;tools?:string[];description?:string;path?:string}
export type ExtensionPage={id:string;title:string;enabled:boolean}
type Block={title?:string}&(
  {type:'input';key:string;label:string;placeholder?:string}|
  {type:'text';text:string}|{type:'template';label:string;text:string}|
  {type:'metrics';items:{label:string;value:string}[]}|{type:'table';columns:string[];rows:string[][]}
)
type Page={id:string;title:string;description?:string;blocks:Block[]}
type Reply={ok:boolean;message?:string;mcp?:Entry[];skills?:Entry[];pages?:ExtensionPage[];preview?:Entry[];tools?:string[];page?:Page}
type Props={close:()=>void;initial?:string;changed:()=>void;onDraft?:(text:string)=>void}
const call=(request:object)=>invoke<Reply>('extensions_setup',{request})
export async function pageMenu():Promise<ExtensionPage[]>{
  const r=await call({action:'list',kind:'page'})
  return r.ok?(r.pages||[]).filter(p=>p.enabled):[]
}
const tabs=[['mcp','MCP 服务',Plug],['skills','Skills',FileText],['pages','插件页面',LayoutPanelLeft]] as const
const sample={schema:'miao.page.v1',id:'review-brief',title:'审查清单',description:'根据输入生成审查草稿，发送前仍可修改。',blocks:[
  {type:'input',key:'subject',label:'审查对象',placeholder:'例如：最近一次提交'},
  {type:'text',title:'检查范围',text:'定位行为变化，列出依据、风险和建议的验证方法。'},
  {type:'template',label:'填入对话',text:'只读审查 {{subject}}。请按影响程度列出行为变化、证据和复现方法，不要修改文件。'}
]}
const desc={
 mcp:'连接远程服务或本机程序，选择允许在对话中使用的工具。',
 skills:'从受信任的目录载入技能。可选择单个技能或包含多个技能的父目录。',
 pages:'安装插件声明的交互页面。启用后可从侧栏直接进入。'
}
const addLabel={mcp:'添加服务',skills:'添加技能',pages:'导入页面'}

function PageView({page,onDraft}:{page:Page;onDraft?:Props['onDraft']}){
 const [inputs,fill]=useState<Record<string,string>>({})
 const [copied,copy]=useState<number>()
 return <div className="xp-plugin">
  <h2>{page.title}</h2><p>{page.description}</p>
  {page.blocks.map((b,i)=>{
    let view
    switch(b.type){
      case 'input':
        view=<label>{b.label}<input placeholder={b.placeholder} value={inputs[b.key]||''} maxLength={2048}
            onChange={e=>fill({...inputs,[b.key]:e.target.value})}/></label>
        break
      case 'text':view=<div className="xp-text">{b.text}</div>;break
      case 'metrics':view=<div className="xp-stats">{b.items.map(({label,value},k)=><div key={k}>{label}<strong>{value}</strong></div>)}</div>;break
      case 'table':view=<div className="xp-table"><table><thead><tr>{b.columns.map((v,k)=><th key={k}>{v}</th>)}</tr></thead>
        <tbody>{b.rows.map((row,j)=><tr key={j}>{row.map((v,k)=><td key={k}>{v}</td>)}</tr>)}</tbody></table></div>;break
      case 'template':{
        const text=b.text.replace(/\{\{([^{}]*)\}\}/g,(full,key)=>Object.hasOwn(inputs,key)&&inputs[key].trim()?inputs[key]:full)
        view=<><div className="xp-preview">{text}</div>
          <div className="xp-actions">
          {!onDraft&&<small>请先打开空白对话或复制文本。</small>}
          <button onClick={async()=>{try{await navigator.clipboard.writeText(text);copy(i)}catch{copy(-1)}}}>{copied===i?'已复制':copied===-1?'请手动复制':'复制'}</button>
          <button disabled={!onDraft||text.includes('{{')} className="primary" onClick={()=>onDraft?.(text)}>{b.label}</button>
          </div></>
        break
      }
    }
    return <section key={i}>{b.title&&<strong>{b.title}</strong>}{view}</section>
  })}
 </div>
}

export function Extensions({close,initial,changed,onDraft}:Props){
 const modal=useRef<HTMLDialogElement>(null)
 const [tab,select]=useState<Tab>(initial==='skills'?'skills':initial==='pages'||initial?.startsWith('page:')?'pages':'mcp')
 const [data,setData]=useState<Reply>({ok:true})
 const [busy,setBusy]=useState('')
 const [note,say]=useState(''),[error,fail]=useState('')
 const [adding,add]=useState(false)
 const [page,open]=useState<Page>()
 const [mode,setMode]=useState('http')
 const [name,setName]=useState(''),[address,setAddress]=useState(''),[args,setArgs]=useState('')
 const [secret,setSecret]=useState(''),[source,setSource]=useState('')
 const [preview,show]=useState<Entry[]>([]),[samplePages,showPages]=useState<Page[]>([])
 const [current,pick]=useState<Entry>()
 const [available,list]=useState<string[]>(),[tools,allow]=useState<string[]>([])
 const [remove,mark]=useState('')
 const [pending,restart]=useState(false)
 const generation=useRef(0)
 function clear(){
   add(false);open(undefined);pick(undefined);setSource('');setName('');setAddress('');setArgs('');setSecret('')
   show([]);showPages([]);list(undefined);allow([]);mark('');fail('');say('')
 }
 function choose(item?:Entry){pick(item);list(undefined);allow(item?.tools||[]);mark('');fail('')}
 const kind=tab==='pages'?'page':tab==='skills'?'skill':'mcp'
 const entries=tab==='mcp'?data.mcp||[]:data.skills||[]
 async function run(action:string,params:Record<string,unknown>={}){
   const seq=++generation.current
   setBusy(action);fail('');say('')
   try{
     const r=await call({action,kind,...params})
     if(generation.current!==seq)return
     if(!r.ok){fail(r.message||'未完成，请检查设置。');return}
     if(action==='preview'){
       if(tab==='pages')showPages(r.preview as unknown as Page[])
       else{show(r.preview||[]);choose(r.preview?.[0])}
     }else if(action==='test'){
       list(r.tools||[]);allow(tools.filter(t=>r.tools?.includes(t)))
     }else if(action==='get')open(r.page)
     else {
       setData(r)
       if(action!=='list'){
         clear()
         if(tab==='pages')changed()
         else restart(true)
       }
     }
     say(r.message||'')
   }catch{if(generation.current===seq)fail('无法读取本机扩展设置。请使用完整的工作台启动器。')}
   finally{if(generation.current===seq)setBusy('')}
 }
 useEffect(()=>{modal.current?.showModal();return ()=>{generation.current++}},[])
 useEffect(()=>{
   if(tab==='pages'&&initial?.startsWith('page:')&&generation.current===0)void run('get',{name:initial.slice(5)})
   else void run('list')
 },[tab])
 function parseMCP(){
   if(mode==='json')return source
   if(!name.trim()||!address.trim())throw Error('请填写名称与服务地址或命令。')
   const info=mode==='http'?{type:'http',url:address.trim(),...(secret.trim()?{headers:{Authorization:'Bearer '+secret.trim()}}:{})}:
     {command:address.trim(),args:args.split(/\r?\n/).filter(s=>s.trim())}
   return JSON.stringify({mcpServers:{[name.trim()]:info}})
 }
 async function inspect(){
   try{
     if(tab==='mcp'){
       const raw=parseMCP()
       setSource(raw)
       await run('preview',{json:raw})
     }else await run('preview',tab==='skills'?{path:address.trim()}:{json:source})
   }catch(e){fail(e instanceof Error?e.message:'输入有误')}
 }
 async function chooseFolder(){
   try{const result=await invoke<string|null>('choose_skill_folder');if(result)setAddress(result)}
   catch{fail('目录选择器不可用，可手动填写。')}
 }
 function save(enabled:boolean){
   if(!current)return
   const params={name:current.name,tools,enabled}
   if(!adding){void run('toggle',params);return}
   void run('save',{...params,...(tab==='mcp'?{json:source}:{path:address.trim()})})
 }
 const replacing=samplePages.some(s=>data.pages?.some(p=>p.id===s.id))||preview.some(s=>entries.some(p=>p.name===s.name))
 const back=()=>{clear();void run('list')}
 const editing=!!(adding||current||page)
 const hasPreview=samplePages.length>0||preview.length>0
 return <dialog className="xp" aria-label="扩展" ref={modal} onCancel={()=>close()}>
   <header className="xp-head"><Blocks/><h2>扩展</h2>
    {pending&&<small>服务与技能将在重启后生效</small>}
    <button aria-label="关闭扩展" onClick={close}><X/></button></header>
   <div className="xp-grid">
    <nav>{tabs.map(([id,label,Icon])=>
     <button key={id} disabled={!!busy} aria-pressed={tab===id} onClick={()=>{if(tab===id)back();else{clear();select(id)}}}><Icon/>{label}</button>)}</nav>
    <div className="xp-body">
     {editing&&<button disabled={!!busy} className="xp-back" onClick={back}><ChevronLeft/>{tabs.find(t=>t[0]===tab)?.[1]}</button>}
     {page?<PageView page={page} onDraft={onDraft?text=>{onDraft(text);close()}:undefined}/>:
        !editing?<><div className="xp-actions xp-top"><h3>{tabs.find(t=>t[0]===tab)?.[1]}</h3>
          <button disabled={!!busy} className="primary" onClick={()=>{clear();add(true)}}><Plus/>{addLabel[tab]}</button></div>
          <p>{desc[tab]}</p>
          {!busy&&!(tab==='pages'?data.pages:entries)?.length&&<div className="xp-empty"><Blocks/><b>还没有添加{tabs.find(t=>t[0]===tab)?.[1]}</b>
            <span>{tab==='mcp'?'支持 HTTP、标准输入输出及配置 JSON':tab==='skills'?'选择包含 SKILL.md 的目录':'导入 page.json 或带有 pages 的 plugin.json'}</span></div>}
          {tab==='pages'?data.pages?.map(p=>
            <section className="xp-card" key={p.id}><button className="xp-grow" disabled={!p.enabled||!!busy} onClick={()=>run('get',{name:p.id})}>{p.title}</button>
            <button disabled={!!busy} onClick={()=>run('toggle',{name:p.id,enabled:!p.enabled})}>{p.enabled?'停用':'启用'}</button>
            <button aria-label={'移除 '+p.title} disabled={!!busy} onClick={()=>mark(p.id)}><Trash2/></button></section>):
           entries.map(row=>
             <section className="xp-card" key={row.name}><button className="xp-grow" disabled={!!busy} onClick={()=>choose(row)}><strong>{row.name}</strong>
             <small>{row.type||'Skill'} · {row.target||row.description||row.path}</small></button>
             <button disabled={!!busy} onClick={()=>row.enabled?run('toggle',{name:row.name,enabled:false}):choose(row)}>{row.enabled?'停用':'启用'}</button>
             <button aria-label={'移除 '+row.name} disabled={!!busy} onClick={()=>mark(row.name)}><Trash2/></button></section>)}
          {remove&&<div className="xp-actions"><span>移除 {remove} 的配置？</span><button onClick={()=>mark('')}>取消</button><button className="outline" disabled={!!busy} onClick={()=>run('delete',{name:remove})}>确认移除</button></div>}
         </>:<fieldset disabled={!!busy}>
          <h3>{adding?addLabel[tab]:current?.name}</h3>
          {adding&&!hasPreview&&<>
           {tab==='mcp'&&<>
            <div className="xp-actions xp-tabs">{[['http','HTTP'],['stdio','本机命令'],['json','粘贴 JSON']].map(([k,v])=>
              <button key={k} aria-pressed={mode===k} onClick={()=>{setMode(k);setAddress('');setArgs('');setSecret('');setSource('');fail('')}}>{v}</button>)}</div>
            {mode==='json'?<label>服务配置 JSON<textarea spellCheck={false} rows={8} placeholder={'{"mcpServers":{"docs":{"type":"http","url":"https://example.com/mcp"}}}'} value={source} onChange={e=>setSource(e.target.value)}/></label>:
            <><label>名称<input value={name} placeholder="例如 docs" onChange={e=>setName(e.target.value)}/></label>
            <label>{mode==='http'?'服务地址':'命令'}<input value={address} placeholder={mode==='http'?'https://example.com/mcp':'例如 python'} onChange={e=>setAddress(e.target.value)}/></label>
            {mode==='http'?<label>Bearer Token（选填）<input type="password" autoComplete="new-password" value={secret} placeholder="无需填写 Bearer 前缀" onChange={e=>setSecret(e.target.value)}/></label>:
             <label>命令参数（每行一个）<textarea rows={4} value={args} onChange={e=>setArgs(e.target.value)} spellCheck={false}/></label>}</>}
            <p>预览不会连接服务。自定义请求头、环境变量和多个服务可使用 JSON 格式。</p>
           </>}
           {tab==='skills'&&<>
             <p>选择包含 SKILL.md 的文件夹或它的父目录，放在工作区之外。</p>
             <label>技能目录<div className="xp-actions"><input aria-label="技能目录" value={address} onChange={e=>setAddress(e.target.value)}/>
             <button onClick={chooseFolder}><FolderOpen/>选择文件夹</button></div></label>
           </>}
           {tab==='pages'&&<>
            <p>仅导入声明式内容，不执行插件脚本。勿在页面中存放密钥。</p>
            <div className="xp-actions"><button className="outline" onClick={()=>setSource(JSON.stringify(sample,null,2))}>填入示例</button>
            <label className="xp-file">选择 JSON 文件<input type="file" accept=".json" onChange={async e=>{
              const f=e.target.files?.[0];if(!f)return
              if(f.size>240000){fail('清单过大');return}
              try{setSource(await f.text())}catch{fail('无法读取该文件')}
            }}/></label></div>
            <label>页面清单<textarea value={source} rows={9} onChange={e=>setSource(e.target.value)} spellCheck={false} placeholder="粘贴 page.json 或 plugin.json"/></label>
           </>}
           <div className="xp-actions"><button onClick={back}>取消</button><button className="primary" onClick={inspect}>预览</button></div>
          </>}
          {hasPreview&&<div className="xp-actions"><button className="xp-back" onClick={()=>{showPages([]);show([]);choose();say('')}}>返回编辑</button>
            {preview.length>1&&<select aria-label="选择要添加的项目" value={current?.name} onChange={e=>choose(preview.find(p=>p.name===e.target.value))}>
             {preview.map(p=><option key={p.name} value={p.name}>{p.name}</option>)}</select>}</div>}
          {replacing&&<p className="xp-warn">存在相同名称或 ID，保存将替换对应配置。</p>}
          {samplePages.map(p=><section key={p.id} className="xp-page-preview"><PageView page={p}/></section>)}
          {!!samplePages.length&&<div className="xp-actions"><button className="primary" onClick={()=>run('save',{json:source,replace:replacing})}>
            <Check/>{replacing?'替换并启用':'安装并启用'}</button></div>}
          {current&&<>
            <div className="xp-preview"><strong>{current.name}</strong><div>{current.target||current.path}</div>
             {current.description&&<div>{current.description}</div>}</div>
            {tab==='mcp'?<>
              <p>{current.type==='stdio'?'测试或启用会以当前用户身份执行该命令。请先确认命令和参数可信。':'测试或启用会连接上述服务，并发送配置的认证信息。'}</p>
              <button className="outline" onClick={()=>run('test',{name:current.name,...(adding?{json:source}:{})})}><Plug/>测试并获取工具</button>
              <div className="xp-tools">
              {(available||current.tools||[]).map(t=><label key={t}>
                 <input type="checkbox" checked={tools.includes(t)} onChange={e=>allow(e.target.checked?[...tools,t]:tools.filter(x=>x!==t))}/>{t}</label>)}
              {available?.length===0&&<small>未发现工具</small>}</div>
              <p>只会向模型提供已勾选的工具。实际调用仍遵循工作区审批规则。</p>
            </>:<p>只启用你信任的技能。移除配置不会删除原目录。</p>}
            <div className="xp-actions">
             <button onClick={()=>save(false)}>保存并停用</button>
             <button disabled={tab==='mcp'&&!tools.length} className="primary" onClick={()=>save(true)}><Check/>保存并启用</button>
            </div>
          </>}
         </fieldset>}
        <div className="xp-info" role={error?'alert':'status'}>{busy?busy==='test'?'正在连接并发现工具…':'处理中…':error||note}</div>
        {pending&&!editing&&<div className="xp-actions"><button disabled={!!busy} className="outline" onClick={async()=>{
          try{await invoke('gateway_relaunch')}catch(e){fail(typeof e==='string'?e:'请关闭后重新打开工作台。')}
        }}><RotateCw/>重启应用</button></div>}
     </div>
    </div>
   </dialog>
}
