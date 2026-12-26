import {Activity} from 'lucide-react'
import {Event,Run,status} from './api'

export function modelRole(body:Event['body']){
  return ({approval:'智能监督',approval_prediction:'独立预测',approval_review:'强模型复核',review:'独立复核',plan:'规划',work:'执行',
    source_locate:'函数定位',source_draft:'生成提案'} as Record<string,string>)[body.phase]||body.agent||'模型'
}

const strategies:Record<string,string>={block:'代码块',condition:'条件',append_branches:'补充分支',literal:'字面值',numbered:'按行号编辑'}
type Location={path:string;name:string;line:number;end:number;kind?:'caller'|'callee';call_line?:number;via?:number}

function callSite(body:Event['body'],site:Location){
  const owner=site.kind==='caller'?site:body.locations?.[body.sites.indexOf(site.via)]
  return owner?owner.path+':'+site.call_line:'第 '+site.call_line+' 行'
}

function sourceStep({kind,body:b}:Event){
  if(kind==='source_selection')return '定位函数 · '+b.names.join('、')
  if(kind==='source_retry')return '第 '+b.attempt+' 次提案 · '+(strategies[b.from]||b.from)+' → '+(strategies[b.to]||b.to)
  if(kind==='prepared_proposal')return '已组装提案 · '+Object.keys(b.versions).length+' 个文件'
  if(kind==='source_fallback')return modelRole(b)+'未完成，转常规编码'
}

export function SourceEvidence({events}:{events:Event[]}){
  const rows=events.filter(({kind})=>['source_selection','source_retry','source_fallback','prepared_proposal'].includes(kind))
  if(!rows.length)return null
  return <details className="source-evidence" aria-label="自主修复">
    <summary>自主修复　{sourceStep(rows.at(-1)!)}</summary>
    {rows.map(({kind,body:b,seq},i)=>kind==='source_selection'?<div key={seq}>
      <div className="row spread"><b>{sourceStep(rows[i])}</b><small title={b.version}>源码 {b.version.slice(0,12)}</small></div>
      {[...b.locations||[],...b.dependencies||[]].map((site:Location,j)=><div className="source-site" key={j}>
        <span>{site.kind==='caller'?'调用方':site.kind==='callee'?'被调函数':'候选位置'}</span>
        <div><b>{site.name}</b>　<code>{site.path}:{site.line}–{site.end}</code>
        {site.call_line&&<small>　调用点 {callSite(b,site)}</small>}</div>
      </div>)}
    </div>:<div className="source-switch" key={seq}>
      {sourceStep(rows[i])}　<small>{b.reason==='unusable_draft'?'无法采用本次定位或提案':b.reason}</small>
    </div>)}
    <small>定位仅供参考，授权以本次差异为准。</small>
  </details>
}

export function codingRecovery(b:Event['body']){
  const names:Record<string,string>={read_repeated:'重复读取',edit_refocused:'重新引导提案',old_repaired:'对齐原文',
    version_changed:'文件版本变化',match_required:'需重新定位'}
  const line=b.line?':'+b.line+(b.end>b.line?'–'+b.end:''):''
  return [names[b.kind]||'编码恢复',b.path&&b.path+line,b.count>1&&b.count+' 次'].filter(Boolean).join(' · ')
}

function describe(event:Event){
  const {kind,body:b}=event
  switch(kind){
    case 'model':
    case 'team_model': {
      const role=modelRole(b)
      return role+' · '+b.model+(b.usage?.total_tokens!=null?' · '+b.usage.total_tokens.toLocaleString()+' Token':'')
    }
    case 'team_agent':return b.agent+' · '+status(b.state)
    case 'auto_judging':return '监督判断中 · '+b.model
    case 'auto_decision':return (b.allowed?'自动批准':'交给用户')+' · '+b.name
    case 'dispatched':return '工具 · '+b.name
    case 'coding_recovery':return codingRecovery(b)
    case 'approval':return (b.expired?'审批已过期':b.allowed?'已批准一次':'已拒绝')+(b.operation_id?' · 操作 '+b.operation_id.slice(0,8):'')
    case 'test_started':return '启动测试 · '+b.job_id.slice(0,8)
    case 'test_result':return (b.scope==='targeted'?'定向':'全量')+'测试 · '+(b.error?'未通过':status(b.state))
    case 'engineering':return '工程检查 · '+(b.findings.length?b.findings.length+' 项诊断':b.full_passed?'回归通过':b.files.length+' 个文件')
    case 'review':return '独立复核 · '+(b.verdict==='pass'?'通过':'有修改建议')
    case 'published':return '已回写'
    case 'rollback':return '已回滚'
    default:return sourceStep(event)
  }
}

export function RunActivity({events,run}:{events:Event[];run:Run}){
  const rows=[]
  let calls=0,tokens=0,metered=0
  for(const event of events){
    if(event.kind==='model'||event.kind==='team_model'){
      calls++
      const count=event.body.usage?.total_tokens
      if(count!=null){tokens+=count;metered++}
    }
    const label=describe(event)
    if(label)rows.push({label,seq:event.seq,at:event.at})
  }
  if(!rows.length)return null
  return <details className="run-activity">
    <summary>
      <b className="row"><Activity/>本轮活动 <small className="grow">{status(run.state)}</small></b>
      <small className="cut" title={rows.at(-1)!.label}>{rows.at(-1)!.label}</small>
    </summary>
    {!!calls&&<small>{calls} 次模型请求 · {metered?tokens.toLocaleString()+' Token':'暂无计量'}
      {metered!==calls&&' · '+(calls-metered)+' 次无计量'}</small>}
    <ol>{rows.slice(-15).reverse().map(row=><li key={row.seq}>
      <time>{row.at?new Date(row.at*1000).toLocaleTimeString('zh-CN'):'#'+row.seq}</time>
      <span>{row.label}</span>
    </li>)}</ol>
  </details>
}
