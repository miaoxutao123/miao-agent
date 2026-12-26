import {useState,useLayoutEffect} from 'react'
import {MediaPreview} from './media-preview'
import {Database,FilePlus2,FileText,Image,BookOpen,Search,Trash2,Upload,ChevronRight,ShieldCheck,Plus,ArrowLeft} from 'lucide-react'
import {invoke} from '@tauri-apps/api/core'
import {api,checkPublicInput,importAsset,usePoll} from './api'

type Asset={id:string;mime:string;label:string;size:number}
type Source={source_id:string;title:string;entries:number;kind:string;modalities:string[];model:string;version:string;space:string;dimensions:number}
type Row={id:string;source_id:string;text:string;score?:number;rerank_score?:number;source:{title?:string;index?:number;page?:number;asset_id?:string}}
type Mode='find'|'document'|'assets'|'read'
type Op={available:boolean;models:Record<string,string[]>}
type Scopes={operations:{embedding:Op;rerank:Op}}
type Space=Pick<Source,'version'|'space'|'model'|'dimensions'>
type Reply=Space&{hits?:Row[];indexed?:number;reused?:number;deleted?:number}
const kinds:Record<string,string>={text:'文本',image:'图片',video:'视频',audio:'音频'}
const identity=(s:Source)=>({source_id:s.source_id,model:s.model,version:s.version,space:s.space,dimensions:s.dimensions})
const pretty=(m:string)=>m==='embed-google'?'Gemini · Google 官方':m==='embed-gemini'?'Gemini · pie-xian':m==='embed-local'?'仅本机':m
const key=(s:Source)=>JSON.stringify(identity(s))

function AssetView({id}:{id:string}){
  const {value:v}=usePoll(id,()=>api<{mime:string;data_url:string;id:string}>('media',{action:'preview',id}),0)
  if(!v||v.id!==id||!v.data_url.startsWith('data:'+v.mime+';base64,'))return <small>读取本机预览…</small>
  return <div className="kb-preview"><MediaPreview mime={v.mime} src={v.data_url} alt="知识库素材预览"/></div>
}

export function Knowledge({tick,active}:{tick:number;active:boolean}){
  const [mode,setMode]=useState<Mode>('find'), [chosen,choose]=useState<Source>(), [offset,page]=useState(0)
  const [revision,bump]=useState(0),[start,scroll]=useState(0),[busy,lock]=useState(false),[note,tell]=useState('')
  const [q,query]=useState(''),[title,name]=useState(''),[text,type]=useState(''),[docId,setId]=useState('')
  const [which,setModel]=useState(''),[asset,pick]=useState(''),[selected,select]=useState<string[]>([])
  const [kind,filter]=useState(''),[rank,rerank]=useState(false),[hits,show]=useState<Row[]>(),[view,preview]=useState('')
  const [scope,remember]=useState<Space>()
  const [consent,allow]=useState(false),[remove,askRemove]=useState(false)
  const version=tick+':'+revision
  const caps=usePoll(active?'catalog':'',()=>api<Scopes>('model-capabilities'),0,version)
  const list=usePoll(active?'sources'+start:'',()=>api<{total:number;sources:Source[]}>('vectors',{action:'sources',limit:50,offset:start}),0,version)
  const media=usePoll(active?'kbmedia':'',()=>api<{assets:Asset[]}>('media'),0,version)
  const reading=usePoll(active&&mode==='read'&&chosen?key(chosen)+offset:'',()=>api<{total:number;items:Row[]}>('vectors',
      {action:'read_source',...identity(chosen!),limit:5,offset}),0,version)
  const sources=list.value?.sources||[],assets=(media.value?.assets||[]).filter(a=>['image/png','image/jpeg','audio/wav','video/mp4'].includes(a.mime))
  const operations=caps.value?.operations, models=operations?.embedding?.models||{}
  const options=['embed-local','embed-google','embed-gemini'].filter(m=>models[m])
  const model=options.includes(which)?which:options[0]||'', cloud=model==='embed-gemini'||model==='embed-google'
  const supports=(a:Asset)=>models[model]?.includes(a.mime.split('/')[0])
  const available=assets.filter(supports)
  const canRank=operations?.rerank?.models?.['rerank-local']&&!asset
  const totalBytes=assets.filter(a=>selected.includes(a.id)).reduce((v,a)=>v+a.size,0)
  const okay=!!model&&!busy&&(!cloud||consent)
  useLayoutEffect(()=>{allow(false);askRemove(false)},[mode,chosen,active,text,title,docId,asset,q,selected,model,kind,rank])
  function open(tab:Mode,s?:Source){
    tell('');setMode(tab);choose(s);preview('');page(0);show(undefined);allow(false)
  }
  function read(s:Source,at=0){open('read',s);page(at)}
  async function send(data:Record<string,unknown>){
    if(busy)return
    lock(true);tell('');allow(false);askRemove(false)
    try{
      const deleting=data.action==='delete_source'
      if(!deleting&&(!okay||mode==='find'&&q&&!await checkPublicInput(q)))throw Error()
      const resp=await api<Reply>('vectors',deleting?data:{...data,model,...(cloud?{allow_cloud:true}:{})})
      if(resp.hits){remember({version:resp.version,model:resp.model,dimensions:resp.dimensions,space:resp.space});show(resp.hits);preview('');return}
      if(deleting){open('find');tell('已移除 '+resp.deleted+' 条索引，原始文件保留。')}
      else {open('find');select([]);type('');setId('');name('');tell('写入 '+resp.indexed+' 项，复用 '+resp.reused+' 条向量。')}
      scroll(0);bump(v=>v+1)
    }catch{tell('未完成。请核对输入、媒体大小和模型服务。超时后请先刷新来源。')}
    finally{lock(false)}
  }
  async function loadFile(){
    try{
      const file=await invoke<{title:string;text:string}|null>('import_asset',{target:'document'})
      if(file){name(file.title);type(file.text);tell('已读入本机，请检查后建立索引。')}
    }catch{tell('请选择 UTF-8 文本，最多 256K 字符。')}
  }
  const permission=cloud&&<label className="kb-check"><input type="checkbox" checked={consent} onChange={e=>allow(e.target.checked)}/>
    仅这一次将{mode==='document'?'文档正文':mode==='assets'?selected.length+' 件所选原始素材':asset?'查询素材和检索词':'检索词'}发送给 {model==='embed-google'?'Google 官方服务':'pie-xian'} 进行嵌入，可能产生费用。</label>
  const where=(r:Row)=>r.source.page?'第 '+r.source.page+' 页 · 第 '+r.source.index+' 段':r.source.index?'片段 '+r.source.index:r.source.asset_id?.slice(0,14)||'内容'
  const cards=(rows:Row[])=>rows.map(r=>{
    const source=scope&&r.source_id?(sources.find(s=>s.source_id===r.source_id&&s.model===scope.model&&s.space===scope.space&&s.version===scope.version&&s.dimensions===scope.dimensions)||
      {...scope,source_id:r.source_id,title:r.source.title||r.source_id,entries:0,kind:'',modalities:[]}):undefined
    return <div className="res-card kb-row" key={r.id}>
      <div className="row spread"><b>{r.source.title||source?.title||where(r)}</b>
        {r.score!=null&&<small>{r.rerank_score==null?'综合 '+r.score.toFixed(3):'重排 '+r.rerank_score.toFixed(3)}</small>}</div>
      {r.text&&<p>{r.text}</p>}
      {r.source.asset_id&&active&&(mode==='read'||view===r.id)&&<AssetView id={r.source.asset_id}/>}
      <div className="row spread"><small>{where(r)}</small>
        {mode==='find'&&r.source.asset_id&&<button onClick={()=>preview(view===r.id?'':r.id)}>预览</button>}
        {mode==='find'&&source&&<button onClick={()=>read(source,Math.max(0,(r.source.index||1)-1))}>回看来源<ChevronRight/></button>}
      </div></div>
  })
  return <div className="kb-grid">
    <section className="res-pane tint">
      <div className="row spread"><h2><Database/>资料来源</h2><small>{list.value?.total||0} 项</small></div>
      <div className="kb-new"><button className="outline" disabled={busy} onClick={()=>open('document')}><FilePlus2/>文档</button>
        <button className="outline" disabled={busy} onClick={()=>open('assets')}><Image/>素材</button></div>
      <button className="res-entry row" aria-pressed={mode==='find'} disabled={busy} onClick={()=>open('find')}><Search/>检索全部资料</button>
      {sources.map(s=><button className="res-entry row" disabled={busy} key={key(s)} aria-pressed={chosen&&key(chosen)===key(s)} onClick={()=>read(s)}>
        {s.kind==='media'?<Image/>:<FileText/>}<span className="grow"><b className="cut">{s.title||s.source_id}</b>
        <small>{pretty(s.model)} · {s.entries} 项</small></span></button>)}
      {!sources.length&&<p className="res-help">{list.error?'来源读取失败，点击刷新重试。':'在这里管理文档、图片、短片和音频。素材可从媒体工作台导入。'}</p>}
      <div className="row">{start>0&&<button onClick={()=>scroll(start-50)}>上一页</button>}{start+50<(list.value?.total||0)&&<button onClick={()=>scroll(start+50)}>下一页</button>}</div>
    </section>
    <section className="res-pane"><div className="kb-center">
      <div className="row spread"><h2>{mode==='find'?'多模态检索':mode==='read'?<><BookOpen/>{chosen?.title}</>:mode==='document'?'文档索引':'选择本机素材'}</h2>
      {mode!=='read'?<select className="kb-model" aria-label="嵌入模型" disabled={busy} value={model} onChange={e=>{setModel(e.target.value);pick('');select([]);show(undefined)}}>
        {!model&&<option>未配置模型</option>}{options.map(m=><option value={m} key={m}>{pretty(m)}</option>)}</select>:
        <button onClick={()=>open('find')}><ArrowLeft/>返回检索</button>}</div>
      {!model&&mode!=='read'&&<p className="res-card">可回看已存来源。请用 Miao-Local-KB.cmd 或 Miao-Pie.cmd 启用索引和检索。</p>}
      {mode==='find'&&<>
        <p className="res-help">用一句话或一件素材查找项目资料。检索结果只显示在这里。</p>
        <form onSubmit={e=>{e.preventDefault();show(undefined);void send({action:'search',query:asset?{asset_id:asset,...(q.trim()?{text:q.trim()}:{})}:q.trim(),
          modalities:kind?[kind]:[],rerank:!!canRank&&rank,limit:12})}}>
          <div className="row res-compose"><Search/><input aria-label="检索资料" placeholder="输入关键词或描述，例如纸飞机" value={q} disabled={busy} onChange={e=>query(e.target.value)}/>
          <button className="primary" disabled={!okay||(!q.trim()&&!asset)}>检索</button></div>
          <div className="kb-options"><select aria-label="查询素材" value={asset} onChange={e=>pick(e.target.value)}><option value="">仅用文字查询</option>
            {available.map(a=><option key={a.id} value={a.id}>{a.label}</option>)}</select>
            <select aria-label="筛选模态" value={kind} onChange={e=>filter(e.target.value)}><option value="">全部类型</option>
              {Object.entries(kinds).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
            {canRank&&<label className="kb-check"><input type="checkbox" checked={rank} onChange={e=>rerank(e.target.checked)}/>本机重排</label>}</div>
          {permission}
        </form>
        {hits?hits.length?cards(hits):<div className="res-empty">此模型空间中暂无匹配资料。</div>:
          !busy&&!note&&<div className="kb-empty"><div><Database/></div><b>{sources.length?'检索后可回看原文':'建立项目的第一份索引'}</b>
          <p>从文档或媒体素材开始，支持分段、增量更新和跨模态查找。</p><button className="outline" onClick={()=>open('document')}><Plus/>添加文档</button></div>}
      </>}
      {mode==='document'&&<>
        <p className="res-help">支持 TXT、Markdown、RST 和 CSV。换页符分隔页面，每页自动分段。相同文档编号将更新已有索引。</p>
        <button className="outline" onClick={loadFile} disabled={busy}><Upload/>选择本机文档</button>
        <label>标题<input value={title} onChange={e=>name(e.target.value)} maxLength={200}/></label>
        <label>文档编号<input placeholder="可留空，自动分配" value={docId} maxLength={128} onChange={e=>setId(e.target.value)}/></label>
        <label>正文<textarea rows={9} maxLength={262144} placeholder="也可以直接粘贴正文" value={text} onChange={e=>type(e.target.value)}/></label>
        {permission}<button className="primary" disabled={!okay||!text.trim()||!title.trim()||!!docId&&!/^[A-Za-z0-9][A-Za-z0-9_.:-]*$/.test(docId)}
          onClick={()=>send({action:'index_document',id:docId||crypto.randomUUID(),title:title.trim(),pages:text.split('\f')})}>建立文档索引</button>
      </>}
      {mode==='assets'&&<>
        <p className="res-help">最多 8 件，合计不超过 8 MiB。已选模型支持 {models[model]?.map(k=>kinds[k]).join('、')||'未知'}。</p>
        <button className="outline" disabled={busy} onClick={async()=>{try{if(await importAsset('media'))bump(v=>v+1)}catch{tell('未能导入媒体')}}}><Upload/>导入媒体</button>
        {assets.map(a=><label key={a.id} className="kb-check res-card"><input type="checkbox" checked={selected.includes(a.id)} disabled={busy||!supports(a)||(!selected.includes(a.id)&&selected.length>=8)}
          onChange={e=>select(e.target.checked?[...selected,a.id]:selected.filter(k=>k!==a.id))}/>{a.label} · {a.mime} · {Math.ceil(a.size/1024)} KB</label>)}
        {permission}<button className="primary" disabled={!okay||totalBytes>8388608||!selected.length}
          onClick={()=>send({action:'index_assets',asset_ids:selected})}>索引所选素材 · {selected.length} 件</button>
      </>}
      {mode==='read'&&chosen&&<>
        <p className="res-help">{pretty(chosen.model)} · {chosen.dimensions} 维 · {chosen.space} · {reading.value?.total??chosen.entries} 项</p>
        <div className="row spread">{chosen.source_id.startsWith('doc:')&&<button onClick={()=>{setId(chosen.source_id.slice(4));name(chosen.title);type('');setModel(chosen.model);open('document')}}>替换文档</button>}
          <button disabled={busy} className="risk" onClick={()=>remove?send({action:'delete_source',...identity(chosen)}):askRemove(true)}><Trash2/>{remove?'确认清除此来源的向量':'移除索引'}</button></div>
        {reading.error&&<p>无法回看，来源可能已更新。</p>}{cards(reading.value?.items||[])}
        <div className="row">{offset>0&&<button onClick={()=>page(Math.max(0,offset-5))}>上一页</button>}
          {offset+5<(reading.value?.total||0)&&<button onClick={()=>page(offset+5)}>下一页</button>}</div>
      </>}
      <p role="status" className="res-help">{busy?'正在处理…':note}</p>
      <small className="row"><ShieldCheck/>本机保存索引，切换模型后分别管理。移除索引不会删除素材。</small>
    </div></section>
  </div>
}
