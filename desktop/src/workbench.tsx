import {useState} from 'react'
import {ArrowLeft, ChartColumn, FileSearch, FlaskConical, GitBranch, GitCompare} from 'lucide-react'
import {Run, TestProfile} from './api'
import {WorkingChanges} from './studio'
import {ProjectSearch,ProjectContext} from './project'
import {WorktreeReview} from './isolation'
import {ReviewHistory} from './reviewer'
import {Files} from './files'
import {FolderTree, Network} from 'lucide-react'
import {ProjectStudy} from './study'
import {ProjectQuality} from './quality'

export type CodeView='changes'|'symbols'|'isolated'|'quality'|'files'|'study'
type Action=(path:string,body?:object)=>void
type DeskProps={
  view:CodeView
  onView:(view:CodeView|null)=>void
  run?:Run
  profiles?:TestProfile[]
  context?:ProjectContext
  publication?:string
  rounds:ReviewHistory
  discard:(id:string)=>void
  busy:boolean
  request:Action
  visit:(id:string)=>void
}

export const defaultTest='python_unittest'
const profileTitles:Record<string,string>={
  python_unittest:'Python unittest',
  pytest:'pytest',
  cargo:'Cargo test',
  go:'Go test',
  npm:'npm test',
  tsc:'TypeScript'
}
export function testName(id:string){
  return profileTitles[id]||id
}
export const isTest=(id:string)=>Object.hasOwn(profileTitles,id)

export function TestSelect({label,profile,onChange,profiles}:{label:string;profile:string;onChange:(item:string)=>void;profiles?:TestProfile[]}){
  return <label>{label}
    <select aria-label={label} value={profile} onChange={e=>onChange(e.target.value)}>
      {profiles?.map(p=><option key={p.name} value={p.name} disabled={!p.available}
        title={p.available?[p.command,...p.args].join(' '):'当前环境不可用'}>
        {p.label||testName(p.name)}{p.available?'':'（不可用）'}
      </option>)}
      {!profiles?.some(p=>p.name===profile)&&<option value={profile}>{testName(profile)}</option>}
    </select>
  </label>
}

export type CodingOptions={isolated:boolean;profile:string;reworks:number}
export function CodeOptions({value,update,profiles}:{
  value:CodingOptions
  update:(form:Partial<CodingOptions>)=>void
  profiles?:TestProfile[]
}){
  return <div className="coding-options">
    <div className="switch-group">
      <label className="switch" title="在独立工作树中修改。回写原工作区仍需另行批准。">
        <input type="checkbox" role="switch" checked={value.isolated}
          onChange={e=>update({isolated:e.target.checked})}/>
        隔离开发
      </label>
      {!value.isolated&&<span className="zone">直接修改当前工作区</span>}
    </div>
    {value.isolated&&<label title="复核要求修改时，允许重新处理的次数。新一轮测试仍需审批。">自动返工
      <select aria-label="自动返工上限" value={value.reworks} onChange={e=>update({reworks:Number(e.target.value)})}>
        <option value={0}>关闭</option><option value={1}>最多 1 次</option><option value={2}>最多 2 次</option>
      </select>
    </label>}
    <TestSelect label="测试预设" profile={value.profile} profiles={profiles} onChange={profile=>update({profile})}/>
  </div>
}

export function CodeDesk({view,onView,run,profiles,busy,request,visit,discard,context,publication,rounds}:DeskProps){
  const [profile,setProfile]=useState(defaultTest)
  const tree=!!run?.isolation&&!run.discarded
  const available=profiles?.find(p=>p.name===profile)?.available??true
  return <article className="code-desk">
    <div className="bar">
      <button className="back" onClick={()=>onView(null)}><ArrowLeft/>返回会话</button>
      {view==='changes'&&<div className="test-options">
        <TestSelect label="手动测试" profile={profile} profiles={profiles} onChange={setProfile}/>
        <button className="outline" disabled={busy||!available} onClick={()=>request('tests',{profile})}>
          <FlaskConical/>{profile===defaultTest?'申请运行单元测试':'申请运行测试'}
        </button>
      </div>}
    </div>
    <div className="views">
      <button aria-pressed={view==='changes'} onClick={()=>onView('changes')}><GitBranch/>工作区变更</button>
      <button aria-pressed={view==='symbols'} onClick={()=>onView('symbols')}><FileSearch/>项目检索</button>
      <button aria-pressed={view==='files'} onClick={()=>onView('files')}><FolderTree/>项目文件</button>
      <button aria-pressed={view==='study'} onClick={()=>onView('study')}><Network/>项目分析</button>
      <button aria-pressed={view==='quality'} onClick={()=>onView('quality')}><ChartColumn/>质量看板</button>
      {tree&&<button aria-pressed={view==='isolated'} onClick={()=>onView('isolated')}>
        <GitCompare/>隔离审查
      </button>}
    </div>
    {view==='changes'&&<>
      {tree&&<p className="notice">这里的 Git 状态、手动测试和回滚针对原工作区。隔离修改请到“隔离审查”查看。</p>}
      <WorkingChanges busy={busy} request={request} visit={visit}/>
    </>}
    {view==='symbols'&&<ProjectSearch runId={tree?run?.id:undefined} context={context}/>}
    {view==='files'&&<Files key={tree?run?.id:'project'} runId={tree?run?.id:undefined}/>}
    {view==='study'&&<ProjectStudy/>}
    {view==='quality'&&<ProjectQuality visit={visit}/>}
    {view==='isolated'&&run&&<WorktreeReview run={run} busy={busy} request={request}
      discard={discard} publication={publication} visit={visit} rounds={rounds}/>}
  </article>
}
