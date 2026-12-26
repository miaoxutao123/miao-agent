import {memo,useCallback,useLayoutEffect,useEffect,useRef,useState} from 'react'
import {Guide,Help,DemoNote,isDemo,sampleText,useGuide} from './welcome'
import {ChevronDown,CircleHelp,LayoutGrid,SlidersHorizontal} from 'lucide-react'
import {GatewaySetup} from './gateway-setup'
import {Extensions,pageMenu,type ExtensionPage} from './extensions'
import {Puzzle,PanelsTopLeft} from 'lucide-react'
import {createRoot} from 'react-dom/client'
import {flushSync} from 'react-dom'
import {Activity,ArrowDown,ArrowUp,Cloud,CodeXml,FileSearch,GitBranch,History,KeyRound,Menu,Monitor,PanelLeft,PanelRight,Square,
        RotateCw,Search,SquarePen,SquareTerminal,UsersRound,Workflow,X,Bot,Layers,FolderGit2} from 'lucide-react'
import {active,api,ApiError,errorText,isCode,Job,JobStatus,Log,Mode,Models,modeName,Run,RunRow,Session,Workspace,TestProfile,status,time,usePoll,useRun} from './api'
import {Overview} from './overview'
import {useSecretReview,VariableManager} from './variables'
import {Workspaces,workspaces,Panel} from './workspaces'
import {Checkpoints,StageControls} from './checkpoints'
import {TeamRouting} from './team'
import {TeamModels,modelLabel,remoteMcp,variableRequest} from './api'
import {Badge,Mark,Timeline,PendingReview} from './timeline'
import {WorkspaceControl,SupervisionControl,SupervisionStatus,Supervision} from './controls'
import {PreferencesPanel,usePreferences} from './desktop-preferences'
import {TaskTabs} from './tabs'
import {useReferences,withReferences} from './references'
import {RunActivity} from './run-activity'
import {ReviewDesk} from './review-desk'
import {Export,Notifications,UsagePanel} from './studio'
import {CodeDesk,CodeOptions,CodeView,CodingOptions,defaultTest} from './workbench'
import {TaskDetails,PauseAction} from './isolation'
import {LinkedDraft,RelatedTasks} from './related'
import {reviewHistory} from './reviewer'
import {LocationProvider} from './language'
import {GroupShelf,ParallelPanel,useParallel} from './parallel'
import './style.css'
import './studio.css'
import './workbench.css'
import './reviewer.css'
import './parallel.css'
import './mission.css'
import './adaptive.css'
import './monitor.css'
import './overview.css'
import './study.css'
import './conversation.css'
import './shell.css'

// Composer edits should not traverse the previous messages and evidence tree.
const Conversation=memo(Timeline)
function useCurrent<T extends (...args:any[])=>unknown>(fn:T){
  const latest=useRef(fn)
  useLayoutEffect(()=>{latest.current=fn})
  return useCallback((...args:Parameters<T>)=>latest.current(...args),[])
}

function JobView({job,go}:{job:Job;go:(rid:string)=>void}){
  const path='jobs/'+job.job_id
  const {value:detail,error}=usePoll(path,async()=>({...await api<JobStatus>(path),checked:new Date().toLocaleTimeString('zh-CN')}),2000)
  type Stream = 'stdout'|'stderr'
  const [stream,setStream]=useState<Stream>('stdout')
  const [pages,setPages]=useState([0])
  const [tail,setTail]=useState(false)
  const output=useRef<HTMLPreElement>(null)
  const offset=pages.at(-1)!
  const remote=job.target!=='local'
  const url=path+'/logs?stream='+stream+'&offset='+offset
  const log=usePoll(remote||tail?'':url,()=>api<Log>(url),2000)
  const text=remote||tail?(stream==='stdout'?detail?.stdout_tail:detail?.stderr_tail):log.value?.text
  const bytes=detail?.[`${stream}_bytes`]
  useEffect(()=>{
    if(output.current)output.current.scrollTop=tail?output.current.scrollHeight:0
  },[tail,stream,offset,tail?text:null])
  function switchStream(s:Stream){setStream(s);setPages([0])}
  return <article>
    <div className="kicker">JOB　/　{job.job_id.slice(0,8)}</div>
    <div className="row spread"><h1>{job.profile}</h1>{detail&&<Badge state={detail.state}/>}</div>
    <div className="row muted">{remote?<Cloud/>:<Monitor/>}{job.target}　{detail?.exit_code!=null&&'退出码 '+detail.exit_code}
      {detail&&<span>核对于 {detail.checked}</span>}</div>
    {detail?.cancel_requested&&detail.state==='running'&&<p>已请求取消，等待进程退出。</p>}
    {error&&<p className="notice">{error}</p>}
    <section className="logs"><div className="row">
      <button aria-pressed={stream==='stdout'} onClick={()=>switchStream('stdout')}>标准输出</button>
      <button aria-pressed={stream==='stderr'} onClick={()=>switchStream('stderr')}>错误输出</button>
      <button aria-pressed={tail} title="跟随已获授权的作业，每两秒查看尾部" onClick={()=>setTail(!tail)}>
        <SquareTerminal/>{tail?'停止跟随':'跟随尾部'}</button>
      <small>{remote?'远端日志尾部':tail?'本机尾部 / '+(bytes??'—')+' B':offset+'–'+(log.value?.next_offset??offset)+' / '+(bytes??'—')+' B'}</small></div>
      <pre tabIndex={0} aria-label="作业终端输出" ref={output}>{log.error||text||'暂无输出'}</pre>
      <small>只读终端 · {tail?'跟随最新输出，返回分页可查看历史':'已授权作业的输出'}{detail?.elapsed_ms!=null&&' · '+(detail.elapsed_ms/1000).toFixed(1)+' 秒'}</small>
    </section>
    {!remote&&!tail&&<div className="row end">
      <button disabled={pages.length===1} onClick={()=>setPages(pages.slice(0,-1))}>上一页</button>
      <button disabled={!log.value||log.value.next_offset<=offset||log.value.next_offset>=(bytes??0)} onClick={()=>setPages([...pages,log.value!.next_offset])}>下一页</button>
    </div>}
    <button className="outline" onClick={()=>go(job.run_id)}><History/>查看启动记录</button>
  </article>
}

function Cancel({run,busy,onStop}:{run:Run;busy:boolean;onStop:()=>void}){
  const [confirm,setConfirm]=useState(false)
  if(run.cancel_requested)return <small>正在收尾</small>
  if(confirm)return <div className="row">
    <button className="stop" disabled={busy} onClick={()=>{setConfirm(false);onStop()}}>确认取消</button>
    <button onClick={()=>setConfirm(false)}>返回</button>
  </div>
  return <button className="stop" disabled={busy} title="停止本轮，已执行的操作保留" onClick={()=>setConfirm(true)}>
    <Square/>取消本轮
  </button>
}

type Draft=CodingOptions & Supervision & {paths?:string[];team?:TeamModels;id:string;text:string;mode:Mode;selector:string;related?:{id:string;text:string}}
type Selection={session:string;rid:string}
const empty={session:'',rid:''}
function App(){
  const settings=usePreferences()
  const guide=useGuide()
  const [gateway,configure]=useState(false)
  const [extension,setExtension]=useState<'mcp'|`page:${string}`>()
  const [pages,setPages]=useState<ExtensionPage[]>([])
  function refreshPages(){void pageMenu().then(setPages).catch(()=>setPages([]))}
  useEffect(refreshPages,[])
  function showExtensions(page?:ExtensionPage){
    setQuery('');expand(false);setOpen('');setExtension(page?`page:${page.id}`:'mcp')
  }
  function openModels(){configure(true);setOpen('')}
  const [expanded,expand]=useState(false)
  const review=useSecretReview()
  const [manageVariables,manage]=useState(false)
  const [panel,openPanel]=useState<Panel>()
  const sending=useRef(false)
  const [tick,bump]=useState(0), [busy,setBusy]=useState(false)
  const [selected,select]=useState<Selection|null>(null), [job,setJob]=useState<Job>()
  const [open,setOpen]=useState(''), [query,setQuery]=useState('')
  const [collapsed,collapse]=useState(false),[pinned,pin]=useState<boolean>()
  const [scrolled,setScrolled]=useState(false)
  const [overview,monitor]=useState(false)
  const [checkpoint,showCheckpoint]=useState<string>()
  const [page,setPage]=useState(0),[historyPage,setHistoryPage]=useState(0)
  const [drafts,setDrafts]=useState<Record<string,Draft>>({})
  const [error,setError]=useState('')
  const [compactTip,setCompactTip]=useState('')
  const [code,setCode]=useState<CodeView|'parallel'|null>(null)
  const parallel=code==='parallel'
  const room=useParallel(parallel,tick)
  const search=useRef<HTMLInputElement>(null), input=useRef<HTMLTextAreaElement>(null)
  const viewport=useRef<HTMLDivElement>(null),follow=useRef(true)
  const workspace=usePoll('workspace',()=>api<Workspace>('workspace'),7000,tick)
  const models=usePoll('models',()=>api<Models>('models'),12000,tick)
  const profiles=usePoll('test-profiles',()=>api<TestProfile[]>('test-profiles'),0,tick)
  const sessions=usePoll('sessions'+page,()=>api<Session[]>('sessions?limit=50&offset='+page*50),2600,tick)
  const jobs=usePoll('jobs',()=>api<Job[]>('jobs'),4000,tick)
  const first=sessions.value?.[0]
  const {session,rid}=selected??(first?{session:first.session,rid:first.run_id}:empty)
  const activeSession=sessions.value?.find(s=>s.session===session)
  const history=usePoll(session&&!job?session+':'+historyPage:'',()=>api<RunRow[]>('sessions/'+session+'/runs?limit=50&offset='+historyPage*50),5000,tick)
  const snapshot=useRun(job||parallel?'':rid,tick,workspace.value?.run_snapshot)
  const run=snapshot.value?.run, events=snapshot.value?.events??[]
  const budget=events.findLast(e=>e.kind==='context_budget'||e.kind==='team_request'&&e.body.input_tokens!=null)?.body
  const context=events.findLast(e=>e.kind==='project_context')?.body
  const publication=events.findLast(e=>e.kind==='publication')?.body
  const occupancy=budget?100*budget.input_tokens/budget.effective_tokens:0
  const model=events.findLast(e=>['model','context_budget','team_model'].includes(e.kind)&&!['approval','approval_review'].includes(e.body.phase))?.body.model
  const latest=activeSession?.run_id??(historyPage?undefined:history.value?.[0]?.id)
  const older=latest&&latest!==rid
  const selector=run?.selector?.startsWith('model:')?run.selector:''
  const defaults=!session?workspace.value?.preferences:undefined
  const draft:Draft=drafts[session]??{
    id:'',text:'',mode:run?.mode==='isolated'?'code':run?.mode??'single',selector,
    isolated:defaults?.isolated??(run?.mode==='isolated'),profile:run?.test_profile||defaults?.test_profile||defaultTest,
    reworks:run?.max_reworks??defaults?.max_reworks??1
  }
  const references=useReferences(draft.paths,paths=>change(draft.limited?{paths,limited:false,auto:undefined}:{paths}))
  const offline=workspace.error||sessions.error
  const waiting=busy||!!offline||!!job||!!(rid&&(!run||active(run.state)))||!!older
  const ws=workspace.value
  const coding=isCode(run?.mode||draft.mode)
  const details=pinned??!!(parallel||job||run&&isCode(run.mode))
  const landing=!job&&!code&&!rid
  const isolated=draft.mode==='code'&&draft.isolated
  const teamOptions=draft.mode==='team'&&models.value&&Object.keys(models.value).length>1?models.value:undefined
  const needsPlanner=draft.mode==='team'&&!draft.team?.planner&&models.value?.[draft.selector.slice(6)]?.tools===false
  const unavailable=draft.mode==='code'&&profiles.value?.some(p=>p.name===draft.profile&&!p.available)
  const title=ws?.workspace?.split(/[\\/]/).filter(Boolean).at(-1)||ws?.project||'本机工作区'
  const refresh=()=>bump(n=>n+1)
  function clearAuto(){
    // Drafts retain text across navigation. Permission belongs only to this visible draft.
    references.close()
    if(draft.auto)change({auto:undefined,limited:false})
  }
  const navigate=(next:Selection)=>{
    clearAuto();select(next);setJob(undefined);setCode(null);setOpen('');setError('');setCompactTip('');setHistoryPage(0)
    setScrolled(false);follow.current=true;refresh()
  }
  function startChat(){
    navigate(empty);setQuery('');pin(undefined)
    setTimeout(()=>input.current?.focus(),0)
  }
  function fillExample(){
    if(drafts['']?.text||drafts['']?.related||drafts['']?.paths?.length)return
    const example:Draft={id:crypto.randomUUID(),text:isDemo(ws)?'demo':sampleText,mode:'single',selector:'',
      profile:defaultTest,reworks:1,isolated:false}
    startChat()
    setDrafts(prev=>({...prev,'':example}))
  }
  function change(patch:Partial<Draft>){
    const next={...draft,...patch,id:crypto.randomUUID()}
    if(next.mode!=='code'||!next.isolated){
      next.auto=undefined
      next.limited=false
      next.engineering=false
    }
    setDrafts(prev=>({...prev,[session]:next}))
    if(!selected)select({session,rid})
  }
  function startRelated(parent:Run){
    setDrafts(prev=>({...prev,'':{
      ...(prev['']||{text:'',mode:parent.mode==='isolated'?'code':parent.mode,selector,
        profile:parent.test_profile||defaultTest,isolated:parent.mode==='isolated',reworks:parent.max_reworks??1}),
      related:{id:parent.id,text:parent.text},auto:undefined,limited:false,id:crypto.randomUUID()
    }}))
    navigate(empty)
    setTimeout(()=>input.current?.focus(),0)
  }
  async function send(){
    if(sending.current||waiting||needsPlanner||unavailable||!draft.text.trim())return
    sending.current=true
    setBusy(true);setError('')
    const name=session||'app-'+draft.id
    let inspected=false
    try{
      const text=withReferences(draft.text,draft.paths)
      const decision=await review.inspect(text,name)
      if(!decision){requestAnimationFrame(()=>input.current?.focus());return}
      inspected=true
      const next=await api<Run>('sessions/'+name+'/messages?async=1',{
        message_id:draft.id,text,...decision,mode:isolated?'isolated':draft.mode,
        role_or_model:draft.selector||(draft.mode==='code'?'role:code':'role:main'),
        ...(draft.mode==='team'&&draft.team?{team_models:draft.team}:{}),
        ...(draft.mode==='code'?{test_profile:draft.profile}:{}),
        ...(isolated?{max_reworks:draft.reworks}:{}),
        ...(isolated&&draft.engineering?{engineering:true}:{}),
        ...(isolated&&draft.auto?{approval_mode:draft.auto}:{}),
        ...(isolated&&draft.auto==='smart'&&draft.limited?{approval_paths:draft.paths}:{}),
        ...(draft.related?{depends_on:draft.related.id}:{})
      })
      if(guide.fresh)guide.dismiss()
      navigate({session:name,rid:next.id})
      setDrafts(prev=>{const copy={...prev};delete copy[session];return copy})
    }catch(e){
      setError(!inspected?'本机敏感信息检查失败，未发送。请检查服务后重试。':
        e instanceof ApiError&&e.code===409?'会话或变量已变化，请核对后重新发送。':'未收到发送确认。草稿已保留，请先核对会话。')
      refresh()
    }finally{sending.current=false;setBusy(false)}
  }
  async function showRun(path:string,body?:object){
    setBusy(true);setError('')
    try{
      const r=await api<Run>(path,body)
      navigate({session:r.session,rid:r.id})
    }catch(e){setError(errorText(e))}
    finally{setBusy(false)}
  }
  async function act(path:string,body:object){
    setBusy(true);setError('')
    try{
      const info=await api<{compacted?:boolean}>(path,body)
      if(path.endsWith('/compact'))setCompactTip(info.compacted?'已保存历史摘要':'暂无需要压缩的新轮次')
      if(path.endsWith('/discard'))switchDesk(null)
    }
    catch(e){setError(e instanceof ApiError&&e.code===409?'运行已变化，请核对新状态。':errorText(e))}
    finally{setBusy(false);refresh();follow.current=true}
  }
  function focusSearch(){
    flushSync(()=>{collapse(false);setOpen(matchMedia('(max-width:780px)').matches?'nav':'')})
    search.current?.focus();search.current?.select()
  }
  function toggleDetails(){
    if(matchMedia('(max-width:1100px)').matches)setOpen(open==='info'?'':'info')
    else pin(!details)
  }
  useEffect(()=>{
    const keys=(e:KeyboardEvent)=>{
      if(sending.current||document.querySelector('dialog[open]'))return
      if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();focusSearch()}
      if(e.key==='F1'){e.preventDefault();setOpen('');guide.setPage('guide')}
      if(e.key==='Escape'){setOpen('');setQuery('');expand(false)}
    }
    window.addEventListener('keydown',keys)
    return()=>window.removeEventListener('keydown',keys)
  },[])
  useEffect(()=>{
    if(!selected&&first)select({session:first.session,rid:first.run_id})
  },[first?.run_id])
  function scrollDown(){
    const area=viewport.current
    if(area)area.scrollTop=area.scrollHeight
    follow.current=true;setScrolled(false)
  }
  useEffect(()=>{
    if(follow.current&&!job&&!code)scrollDown()
  },[events.at(-1)?.seq,run?.state,rid,code,history.value?.[0]?.id])
  function switchDesk(next:CodeView|'parallel'|null){
    clearAuto();setCode(next);setJob(undefined);setOpen('');setError('');setScrolled(false)
    if(viewport.current)viewport.current.scrollTop=0
    follow.current=!next
  }
  function openGroup(id?:string){
    room.focus(id)
    switchDesk('parallel')
  }
  function pickJob(j:Job){clearAuto();setJob(j);setCode(null);setOpen('');setError('');follow.current=false;if(viewport.current)viewport.current.scrollTop=0}
  function match(value:string){return value.toLowerCase().includes(query.toLowerCase())}
  function folder(s:string,r:string){navigate({session:s,rid:r})}
  function inspectTurn(id:string){
    clearAuto();select({session,rid:id});setOpen('');setCode(null);setError('');setScrolled(false);follow.current=true
  }
  const visibleSessions=sessions.value?.filter(s=>match(s.title+' '+s.session))
  const visibleJobs=jobs.value?.filter(j=>match(j.profile+' '+j.target+' '+j.job_id))
  const sampleReady=!!(drafts['']?.text||drafts['']?.related||drafts['']?.paths?.length)
  const firstOpen=landing&&!!ws&&!offline&&guide.fresh&&sessions.value?.length===0&&!page
  function closeHelp(){if(guide.page==='guide')guide.dismiss();guide.setPage(undefined)}
  const settingsForGuide={ws,onModels:openModels,offline:!!offline,hasDraft:sampleReady,sample:fillExample,enter:settings.value.enter}
  const stableAct=useCurrent(act),stableVisit=useCurrent(inspectTurn)
  const stableRemember=useCurrent(()=>openPanel('recall'))
  const stableLoaded=useCurrent(()=>{if(follow.current)scrollDown()})
  function tool(id:Panel){
    setQuery('');expand(false);setOpen('');openPanel(id)
  }
  function utility(id:string){
    setQuery('');expand(false);setOpen('')
    if(id==='parallel')openGroup(room.id)
    else if(id==='overview')monitor(true)
    else if(id==='checkpoint')showCheckpoint('')
    else if(id==='variables')manage(true)
  }
  const tools=[
    ...workspaces.map(t=>({...t,run:()=>tool(t.id)})),
    {id:'extensions',title:'扩展',Icon:Puzzle,run:()=>showExtensions()},
    ...pages.map(p=>({id:'page:'+p.id,title:p.title,Icon:PanelsTopLeft,run:()=>showExtensions(p)})),
    {id:'parallel',title:'并行编码',Icon:Workflow,run:()=>utility('parallel')},
    {id:'overview',title:'运行监控',Icon:Activity,run:()=>utility('overview')},
    {id:'checkpoint',title:'任务断点',Icon:History,run:()=>utility('checkpoint')},
    {id:'variables',title:'变量管理',Icon:KeyRound,run:()=>utility('variables')}
  ]
  const frequent=['workflows','knowledge','parallel']
  const groups=[['资料与记忆','library','recall'],['创作与感知','media','voice','perception'],
    ['项目管理','overview','checkpoint','extensions','capabilities','variables']]
  const matching=tools.filter(t=>match(t.title+' '+t.id))
  function launchers(rows:typeof tools){
    return rows.map(({id,title,Icon,run})=><button key={id} type="button" disabled={busy}
      aria-pressed={id==='parallel'?parallel:undefined} onClick={run} title={id.startsWith('page:')?title:undefined}><Icon/><span className="cut">{title}</span></button>)
  }
  const canFill=!busy&&!waiting&&!code&&!job&&!draft.text&&!draft.related&&!draft.paths?.length
  return <>{extension&&<Extensions initial={extension} close={()=>setExtension(undefined)} changed={refreshPages}
    onDraft={canFill?text=>{
      if(!canFill)return
      change({text,auto:undefined,limited:false});setExtension(undefined)
      requestAnimationFrame(()=>input.current?.focus())
    }:undefined}/>}
  {gateway&&<GatewaySetup demo={isDemo(ws)} close={()=>configure(false)}/>}{review.dialog}
  {guide.page&&<Help {...settingsForGuide} page={guide.page} change={guide.setPage} close={closeHelp}/>}

  <main inert={sending.current} className={['layout',open,collapsed&&'collapsed',details&&'pinned'].filter(Boolean).join(' ')}>
    {manageVariables&&<VariableManager session={session} close={()=>manage(false)}/>}
    {panel&&<Workspaces initial={panel} close={()=>openPanel(undefined)}/>}
    {overview&&<Overview initial={room.id} models={models.value} jobs={jobs.value||[]} offline={!!offline||busy}
      close={()=>monitor(false)} open={gid=>{monitor(false);openGroup(gid)}} pickJob={j=>{monitor(false);pickJob(j)}}
      visit={id=>{monitor(false);showRun('runs/'+id)}}/>}
    {checkpoint!==undefined&&<Checkpoints initial={checkpoint} dismiss={()=>showCheckpoint(undefined)}
      visit={(session,id)=>{showCheckpoint(undefined);folder(session,id)}}/>}
    {open&&<button aria-label="收起面板" className="veil" onClick={()=>setOpen('')}/>}
    <nav className="side" aria-label="工作区与会话">
      <div className="brand row"><Mark/><span className="grow">Miao</span>
        <button aria-label="收起侧栏" title="收起侧栏" onClick={()=>{collapse(true);setOpen('')}}><PanelLeft/></button>
      </div>
      <WorkspaceControl onBranch={()=>switchDesk(null)} ws={ws} run={run} title={title} refresh={refresh} onDesk={switchDesk}
        profiles={profiles.value} models={models.value} visit={folder}/>
      <button className="new" onClick={startChat}><SquarePen/>新会话</button>
      <div className="search row"><Search/><input aria-label="搜索会话和作业" ref={search} placeholder="搜索工具和会话" value={query} onChange={e=>setQuery(e.target.value)}
        onKeyDown={e=>{
          if(e.nativeEvent.isComposing||e.key!=='Enter'||!query.trim())return
          // Let this Enter finish before mounting a modal, so it cannot activate the first toolbar item.
          if(!busy&&matching.length===1){const command=matching[0];setTimeout(()=>command.run(),0)}
          else if(!matching.length&&visibleSessions?.length===1)folder(visibleSessions[0].session,visibleSessions[0].run_id)
        }}/>{query?<button aria-label="清空搜索" onClick={()=>setQuery('')}><X/></button>:<kbd>Ctrl K</kbd>}</div>
      <div className="scroll">
        <div className="tools-nav">
          {query?launchers(matching):<>
            {launchers(tools.filter(t=>frequent.includes(t.id)||t.id.startsWith('page:')))}
            <button aria-expanded={expanded} aria-controls="tool-groups" onClick={()=>expand(!expanded)}>
              <LayoutGrid/><span className="grow">更多工具</span><ChevronDown className="turn-chevron"/></button>
            <div id="tool-groups" hidden={!expanded}>{expanded&&groups.map(([group,...ids])=><div key={group}>
              <div className="label">{group}</div>{launchers(tools.filter(t=>ids.includes(t.id)))}</div>)}</div>
          </>}
        </div>
        <div className="label">最近会话</div>
        {!visibleSessions?.length&&<div className="muted empty">{query?'未找到匹配的会话':'暂无会话'}</div>}
        {visibleSessions?.map(s=>
          <button key={s.session} aria-pressed={!job&&!code&&s.session===session} title={s.title+' · '+status(s.state)}
            onClick={()=>folder(s.session,s.run_id)}>
            <span className="cut grow">{s.title}</span>
            {s.state==='waiting'||s.state==='unknown'?<i className="alertdot" aria-label={status(s.state)}/>:
             active(s.state)?<small>{status(s.state)}</small>:s.run_count>1&&<small>{s.run_count}</small>}
          </button>)}
        <Pager page={page} set={setPage} more={sessions.value?.length===50}/>
        {(!!jobs.value?.length||query)&&<><div className="label">后台作业</div>
        {!visibleJobs?.length&&<div className="muted empty">{query?'未找到匹配的作业':'暂无作业'}</div>}
        {visibleJobs?.map(j=>
          <button key={j.job_id} aria-pressed={job?.job_id===j.job_id} title={j.target+' · '+j.job_id} onClick={()=>pickJob(j)}>
            {j.target==='local'?<SquareTerminal/>:<Cloud/>}<span className="cut grow">{j.profile}</span><small>{j.job_id.slice(0,4)}</small></button>)}</>}
      </div>
      <div className="connection row"><span className={'grow '+(offline?'bad':'online')}>{offline?'服务未连接':ws?'AgentFlow 在线':'正在连接'}</span>
        <button aria-label="帮助与关于" aria-haspopup="dialog" title="帮助与关于 (F1)" onClick={()=>{guide.setPage('guide');setOpen('')}}><CircleHelp/></button>
        <PreferencesPanel {...settings} onHelp={guide.setPage} onModels={openModels} onExtensions={()=>showExtensions()}/>
        <Notifications sessions={sessions.value} run={run} enabled={settings.value.notify} setEnabled={notify=>settings.update({notify})}/>
        <button aria-label="刷新" title="刷新" onClick={refresh}><RotateCw/></button></div>
    </nav>
    <section className={'center'+(landing?' landing':'')}>
      <header className="row spread">
        <button className="mobile" aria-label="会话和作业" onClick={()=>setOpen('nav')}><Menu/></button>
        {collapsed&&<div className="row hidden-nav">
          <button aria-label="展开侧栏" title="展开侧栏" onClick={()=>collapse(false)}><PanelLeft/></button>
          <button aria-label="新会话" title="新会话" onClick={startChat}><SquarePen/></button>
        </div>}
        <div className="row cut grow head-title">
          <span className="muted cut" title={ws?.workspace}>{title}</span><span className="muted">/</span>
          <b className="cut">{parallel?'任务组':code?'代码工作台':job?.profile||activeSession?.title||run?.text||'新会话'}</b>
        </div>
        {!job&&!code&&run&&<Badge state={run.state}/>}
        {!job&&!code&&run&&active(run.state)&&run.state!=='unknown'&&<>
          <PauseAction run={run} busy={busy||!!offline} act={act}/>
          <Cancel key={rid} run={run} busy={busy||!!offline} onStop={()=>act('runs/'+rid+'/cancel',{})}/>
        </>}
        {!job&&!code&&session&&<Export key={session} session={session}/>}
        {run&&!job&&!code&&<ReviewDesk key={'desk-'+run.id} run={run} events={events}
          error={offline||error||snapshot.error} visit={id=>showRun('runs/'+id)}
          approval={<PendingReview run={run} busy={busy||!!offline||!!snapshot.error} act={act}/>}/>}
        <button aria-label="代码工作台" title="项目分析、检索、变更审查与测试" aria-pressed={!!code&&!parallel} onClick={()=>switchDesk(code&&!parallel?null:'changes')}>
          <FolderGit2/><span>代码工作台</span>
        </button>
        <button aria-label="运行详情" title="运行详情" onClick={toggleDetails}><PanelRight/></button>
      </header>
      {ws&&isDemo(ws)&&!firstOpen&&<DemoNote ws={ws} onModels={openModels} open={()=>guide.setPage('guide')} fill={landing&&!sampleReady?fillExample:undefined}/>}
      <TaskTabs current={{session,rid,title:activeSession?.title||run?.text||''}} sessions={sessions.value}
        visible={settings.value.tabs&&!job&&!code} visit={folder}/>
      {(offline||error||snapshot.error)&&<div className="notice row spread" role="alert">{offline||error||snapshot.error}
        <button onClick={()=>{setError('');refresh()}}>刷新</button></div>}
      {!job&&!code&&run&&<SupervisionStatus key={rid} run={run} busy={busy||!!offline} act={act} inspect={()=>switchDesk('isolated')}/>}
      <div className="viewport" ref={viewport} onScroll={e=>{
        const el=e.currentTarget
        follow.current=el.scrollHeight-el.scrollTop-el.clientHeight<70
        setScrolled(!follow.current)
      }}>
        <LocationProvider key={rid} runId={run?.isolation&&!run.discarded?rid:undefined} disabled={!code&&run?.discarded}>
        {parallel?<ParallelPanel room={room} models={models.value} profiles={profiles.value} offline={busy||!!offline}
          open={openGroup} visit={id=>showRun('runs/'+id)}/>:
          code?<CodeDesk view={code} onView={switchDesk} run={run} profiles={profiles.value} context={context} publication={publication}
          rounds={reviewHistory(events,run?.reviews)}
          discard={id=>act('runs/'+id+'/discard',{})}
          busy={busy||!!offline} request={(path,body={})=>showRun(path,body)} visit={id=>showRun('runs/'+id)}/>:
          job?<JobView key={job.job_id} job={job} go={id=>showRun('runs/'+id)}/>:
          run?<Conversation key={rid} run={run} remember={stableRemember} events={events} busy={busy||!!offline||!!snapshot.error} act={stableAct}
            history={history.value} visit={stableVisit} loaded={stableLoaded}/>:
          rid&&<div className="welcome muted">正在读取会话…</div>}
        </LocationProvider>
      </div>
      {!job&&!code&&<footer>
        {scrolled&&run&&<button className="to-bottom" title="回到底部" aria-label="回到底部" onClick={scrollDown}><ArrowDown/></button>}
        {landing&&<div className="welcome"><Mark/><h1>{firstOpen?'欢迎使用 Miao':'今天想做些什么？'}</h1></div>}
        {older?<button className="outline" onClick={()=>folder(session,latest)}>返回最新一轮</button>:
        <div className={'composer'+(references.hover?' dropping':'')} {...references.drop}>
          {references.browser}
          {!!draft.paths?.length&&<div className="ref-chips" aria-label="已选项目文件">
            {draft.paths.map(path=><button key={path} type="button" aria-label={'移除引用 '+path} title={path}
              onClick={()=>references.select(references.selected.filter(p=>p!==path))}>
              <span className="cut">{path}</span><X/></button>)}
          </div>}
          {draft.related&&<LinkedDraft source={draft.related} remove={()=>change({related:undefined})}/>}
          <textarea ref={input} aria-label="输入任务" autoComplete="off" spellCheck={false}
            placeholder={sending.current?'正在本机处理消息…':draft.mode==='code'?'描述要完成的修改和验收条件…':landing?'给 Miao 发送消息…':'继续对话…'}
            value={sending.current?'':draft.text} disabled={busy}
            onChange={e=>change({text:e.target.value})} onKeyDown={e=>{
              if(e.key==='Enter'&&!e.nativeEvent.isComposing&&(e.ctrlKey||e.metaKey||settings.value.enter&&!e.shiftKey&&!e.altKey)){
                e.preventDefault();send()
              }
            }}/>
          <div className="row actions">
            {references.button}
            <button aria-pressed={draft.mode==='single'} onClick={()=>change({mode:'single'})}><Bot/>单 Agent</button>
            <button disabled={!!ws?.demo_reason} aria-pressed={draft.mode==='team'} onClick={()=>change({mode:'team'})}><UsersRound/>多 Agent</button>
            <button disabled={!!ws?.demo_reason} aria-pressed={draft.mode==='code'} title="审查代码变更并选择测试预设" onClick={()=>change({mode:'code'})}><CodeXml/>编码</button>
            <div className="grow"/>
            <select aria-label="下一轮模型" title={models.error||'选择下一轮使用的模型'} value={draft.selector}
              onChange={e=>change({selector:e.target.value})}>
              <option value="">自动路由</option>
              {Object.entries(models.value||{}).map(([alias,info])=>
                <option key={alias} value={'model:'+alias} title={'并发 '+info.inflight+' / '+info.max_inflight+' · 排队 '+(info.queued||0)+(info.tools?' · 工具可用':' · 仅文本')}>{modelLabel(alias,info)}</option>)}
              {draft.selector&&!Object.hasOwn(models.value||{},draft.selector.slice(6))&&
                <option value={draft.selector}>{draft.selector}</option>}
            </select>
            <button className="setup-shortcut" aria-label="配置模型与 API" title="模型与 API" onClick={openModels}><SlidersHorizontal/></button>
            <button className="primary send" title={settings.value.enter?'发送 (Enter)':'发送 (Ctrl + Enter)'} aria-label="发送" disabled={waiting||needsPlanner||unavailable||!draft.text.trim()} onClick={send}><ArrowUp/></button>
          </div>
          {teamOptions&&<TeamRouting models={teamOptions} disabled={busy} value={draft.team} change={team=>change({team})}/>}
          {needsPlanner&&<small>请选择支持工具的主模型或指定团队规划模型。</small>}
          {draft.mode==='code'&&<CodeOptions value={draft} update={change} profiles={profiles.value}/>}
          {isolated&&!waiting&&<SupervisionControl value={draft} update={change} paths={draft.paths}/>}
          {unavailable&&<small>当前测试预设不可用，请选择其他预设。</small>}
        </div>}
        {firstOpen?<Guide {...settingsForGuide} end={guide.dismiss}/>:landing&&!ws?.demo_reason&&<div className="starter">
          <button onClick={()=>switchDesk('symbols')}><FileSearch/>检索代码</button>
          <button onClick={()=>switchDesk('changes')}><GitBranch/>查看变更</button>
          <button onClick={()=>{change({mode:'team',text:draft.text||'梳理当前项目的主要模块和入口'});input.current?.focus()}}>
            <UsersRound/>分工分析
          </button>
          <button onClick={()=>{change({mode:'code',isolated:true});input.current?.focus()}}><CodeXml/>隔离编码</button>
        </div>}
      </footer>}
    </section>
    <aside>
      <div className="row spread"><h3>{parallel?'任务组':job?'作业详情':'运行详情'}</h3><button aria-label="收起详情" onClick={toggleDetails}><X/></button></div>
      {parallel?<GroupShelf room={room} open={openGroup}/>:job?<section>
        <div className="muted">作业编号</div><code>{job.job_id}</code>
        <div className="muted">启动回执</div><Badge state={job.receipt}/>
        <div className="muted">执行位置</div>{job.target}
      </section>:<>
        {run?.parallel&&<button className="outline group-back" aria-label="返回并行任务组" onClick={()=>openGroup(run.parallel?.id)}>
          <Workflow/>返回任务组 · {run.parallel.task||'整合'}
        </button>}
        {run&&<RunActivity key={run.id} events={events} run={run}/>}
        {run&&<TaskDetails run={run} inspect={()=>switchDesk('isolated')} search={()=>switchDesk('symbols')}/>}
        {run?.mode==='isolated'&&<StageControls run={run} busy={busy||!!offline} act={act} open={()=>showCheckpoint(run.id)}/>}
        {run&&<RelatedTasks run={run} events={events} start={startRelated} visit={id=>showRun('runs/'+id)} busy={busy}/>}
        <section>
          <Pair label="模型" value={model||(run?.selector==='local'?'本机操作':draft.selector.slice(6)||'自动路由')}/>
          <Pair label="执行位置" value={run?.pending?.body.name==='variable_request'
            ?variableRequest(run.pending.body)?.origin||'网络目标未知':run?.pending?.body.name.startsWith('mcp__')
            ?'MCP · '+(remoteMcp(run.pending.body.binding)?.origin||run.pending.body.binding?.server||'本机插件')
            :run?.pending?.body.arguments.target||(run?.isolation?'隔离工作树':'本机')}/>
          <Pair label="模式" value={modeName[run?.mode||(draft.mode==='code'&&draft.isolated?'isolated':draft.mode)]}/>
          {coding&&<Pair label="测试预设" value={run?.test_profile||draft.profile}/>}
          <Pair label="工具 / 技能" value={ws?coding?(ws.code_tools??'—')+' / 0':ws.tools+' / '+ws.skills:'—'}/>
          <UsagePanel models={models.value}/>
        </section>
        <section>
          <div className="row spread"><small>上下文占用 {budget?.agent}</small>
            <strong>{!budget?'—':occupancy>0&&occupancy<1?'<1%':Math.round(occupancy)+'%'}</strong>
          </div>
          <div className="meter"><i style={{width:Math.min(100,occupancy)+'%'}}/></div>
          {budget?<><code>{budget.input_tokens.toLocaleString()} / {budget.effective_tokens.toLocaleString()}</code><br/><small>输出预留 {budget.max_output_tokens.toLocaleString()} Token</small></>:<small>等待模型计量</small>}
          {run&&!older&&<button className="compact" disabled={waiting} onClick={()=>act('sessions/'+session+'/compact',{})}><Layers/>压缩历史</button>}
          {!older&&compactTip&&<small role="status">{compactTip}</small>}
        </section>
        {session&&<section className="history"><h3><History/>会话轮次</h3>
          {history.error&&<small>{history.error}</small>}
          {history.value?.map(r=><button key={r.id} aria-pressed={!code&&r.id===rid} title={r.text} onClick={()=>inspectTurn(r.id)}>
            <span className="cut grow">{r.text}</span><small>{time(r.updated_at)}</small></button>)}
          <Pager page={historyPage} set={setHistoryPage} more={history.value?.length===50}/>
        </section>}
        {run&&<details><summary>运行标识</summary><code>{rid}</code><p className="muted">会话</p><code>{session}</code></details>}
      </>}
    </aside>
  </main></>
}

function Pair({label,value}:{label:string;value:string}){
  return <div className="row spread pair"><small>{label}</small><b>{value}</b></div>
}
function Pager({page,set,more}:{page:number;set:(n:number)=>void;more:boolean}){
  return page||more?<div className="row spread pager">
    <button disabled={!page} onClick={()=>set(page-1)}>上一页</button>
    <button disabled={!more} onClick={()=>set(page+1)}>下一页</button>
  </div>:null
}
createRoot(document.getElementById('root')!).render(<App/>)
