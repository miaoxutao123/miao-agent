import {useState} from 'react'
import {ClipboardCheck, FlaskConical, ShieldCheck} from 'lucide-react'
import {CheckScope,Event,Review,status} from './api'
import {Locator,tokenPosition} from './language'

type Source={path:string;line:number;qualified:string;snippet:string}
type Check=CheckScope & {job_id:string;state:string;error?:string;exit_code:number|null;profile?:string}
type Round={review:Review;tests:Source[];checks:Check[];callers:string[]}

export function reviewHistory(events:Event[],reviews?:Review[]):Round[]{
  const rounds:Round[]=[]
  let tests:Source[]=[],checks:Check[]=[],callers:string[]=[]
  for(const {kind,body} of events){
    if(kind==='test_result')checks.push(body)
    if(kind==='review_context'){tests=body.tests||[];callers=body.callers||[]}
    if(kind==='review'){
      rounds.push({review:body,tests,checks,callers})
      tests=[];checks=[];callers=[]
    }
  }
  return reviews?.length?reviews.map((review,i)=>rounds[i]||{review,tests:[],checks:[],callers:[]}):rounds
}

export type ReviewHistory=ReturnType<typeof reviewHistory>

export function checkName(scope?:string){
  return scope==='targeted'?'定向测试':scope==='full'?'完整回归':'测试'
}

const levels:Record<string,string>={critical:'严重',high:'高',medium:'中',low:'低',error:'错误',warning:'警告',info:'提示'}
export function Findings({review}:{review:Review}){
  return <>{review.findings?.map((item,i)=><div className="finding" key={i}>
    <div className="row">
      <small className={'severity '+item.severity}>{levels[item.severity]||item.severity}</small>
      {item.path&&<Locator point={{path:item.path,line:item.line||1,column:item.column||1}}>{item.path}:{item.line}</Locator>}
      {item.source&&<small>{item.source} {item.code}</small>}
    </div>
    <p>{item.message}</p>
  </div>)}</>
}

function Evidence({round}:{round:Round}){
  const {checked=[],unverified=[]}=round.review
  if(!round.tests.length&&!round.checks.length&&!checked.length&&!unverified.length&&!round.callers.length)return null
  return <details className="evidence">
    <summary>复核依据　{round.checks.length} 项检查 · {round.tests.length} 个相关测试</summary>
    {checked.length>0&&<p>已对照诊断　<code>{checked.join('、')}</code></p>}
    {unverified.length>0&&<p className="muted">诊断未覆盖　<code>{unverified.join('、')}</code></p>}
    {round.callers.length>0&&<p>关联调用方　<code>{round.callers.join('、')}</code></p>}
    {round.checks.map(c=><div className="row" key={c.job_id}>
      <FlaskConical/><span>{checkName(c.scope)}　{c.profile}</span>
      <code title={c.job_id}>{c.job_id.slice(0,8)}</code>
      <small className={c.error?'bad':'online'}>{c.error||status(c.state)} · 退出码 {c.exit_code??'—'}</small>
      {!!c.targets?.length&&<code className="targets">{c.targets.join('、')}</code>}
    </div>)}
    {round.tests.map(t=><div className="assertion" key={t.path+':'+t.line}>
      <div className="row"><Locator point={tokenPosition(t,t.qualified)}>{t.path}:{t.line}</Locator><small>{t.qualified}</small></div>
      <pre>{t.snippet}</pre>
    </div>)}
  </details>
}

export function ReviewRecord({rounds,current}:{rounds:Round[];current:Review}){
  const [selected,choose]=useState<number>()
  const index=selected??rounds.length-1
  const round=rounds[index]
  const review=round?.review||current
  const passed=review.verdict==='pass'
  return <div className={'verdict '+review.verdict}>
    <div className="row spread">
      <h3><ShieldCheck/>{index<rounds.length-1?'历史复核 · ':''}{passed?'审查通过':'审查建议修改'}</h3>
      {review.votes?.length?<small>交叉复核 · {review.votes.every(v=>v.verdict===review.verdict)?'结论一致':'意见不同'}</small>:
        review.model&&<small>Reviewer · {review.model}</small>}
    </div>
    {rounds.length>1&&<div className="row attempts" aria-label="复核轮次">
      {rounds.map(({review:r},i)=><button key={i} aria-pressed={i===index}
        onClick={()=>choose(i===rounds.length-1?undefined:i)}>
        <ClipboardCheck/>第 {i+1} 轮 · {r.verdict==='pass'?'通过':'需修改'}
      </button>)}
    </div>}
    {!review.votes?.length&&<p>{review.summary.split('\n').filter(line=>!review.findings?.some(f=>
      line.startsWith('FINDING '+f.path+':'+f.line+' '))).join('\n')}</p>}
    {review.votes?.map(v=><details key={v.model} className="cross-vote">
      <summary>{v.model} · {v.verdict==='pass'?'通过':'需修改'}</summary>
      <p>{v.summary}</p>
      {v.findings?.map((item,i)=><p key={i}><code>{item.path}:{item.line}</code> {item.message}</p>)}
    </details>)}
    <Findings review={review}/>
    {!!review.unverified?.length&&<p className="muted">有 {review.unverified.length} 个文件缺少可对照的语义诊断。</p>}
    {round&&<Evidence round={round}/>}
    {index<rounds.length-1&&<p className="muted">正在查看历史复核。下方差异与回写条件以最新工作树为准。</p>}
  </div>
}
