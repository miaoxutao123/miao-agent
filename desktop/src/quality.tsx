import {useState} from 'react'
import {Budget,Contest,ReviewPair} from './comparison'
import {ChartColumn,RotateCw} from 'lucide-react'
import {api,errorText,status,usePoll} from './api'

export type Quality={
  runs:number;finished:number;full_passed:number;reviewed:number;rework_passed:number
  edited:number;tested:number;first_passed:number;reworked:number;review_passed:number
  first_pass_rate:number|null;rework_success_rate:number|null;test_coverage:number|null
  review_pass_rate:number|null;full_pass_rate:number|null
  total_tokens:number|null;cost_micros:number|null;elapsed_s:number|null
  token_coverage:number|null;cost_coverage:number|null
}
const pct=(v:number|null)=>v==null?'—':v>0&&v<.001?'<0.1%':(v*100).toLocaleString('zh-CN',{maximumFractionDigits:1})+'%'
function Rate({title,value,count,total}:{title:string;value:number|null;count:number;total:number}){
  return <div className="rate">
    <div className="row"><span className="grow">{title}</span>
      {total!=null&&<small>{count} / {total}</small>}<b>{pct(value)}</b>
    </div>
    <div className="track"><i style={{width:(value||0)*100+'%'}}/></div>
  </div>
}

export function Metrics({value:q}:{value:Quality}){
  return <div className="quality">
    <div className="totals">
      <div><small>已结束 / 运行</small><b>{q.finished} / {q.runs}</b></div>
      <div><small>完整回归通过</small><b>{q.full_passed}</b></div>
      <div><small>已复核</small><b>{q.reviewed}</b></div>
      <div><small>返工后通过</small><b>{q.rework_passed}</b></div>
    </div>
    <Rate title="一次通过率" value={q.first_pass_rate} count={q.first_passed} total={q.edited}/>
    <Rate title="返工成功率" value={q.rework_success_rate} count={q.rework_passed} total={q.reworked}/>
    <Rate title="完整测试覆盖率" value={q.test_coverage} count={q.tested} total={q.edited}/>
    <Rate title="完整测试通过率" value={q.full_pass_rate} count={q.full_passed} total={q.tested}/>
    <Rate title="复核通过率" value={q.review_pass_rate} count={q.review_passed} total={q.reviewed}/>
    <div className="consumption">
      <div className="row spread"><small>已计量 Token</small><b>{q.total_tokens?.toLocaleString()??'—'}</b></div>
      <div className="row spread"><small>计量费用</small>
        <b>{q.cost_micros==null?'—':(q.cost_micros/1e6).toLocaleString('zh-CN',{maximumFractionDigits:6})}</b></div>
      <div className="row spread"><small>累计用时</small><b>{q.elapsed_s==null?'—':q.elapsed_s.toLocaleString('zh-CN',{maximumFractionDigits:1})+' 秒'}</b></div>
    </div>
    <small>Token 覆盖 {pct(q.token_coverage)} · 计价覆盖 {pct(q.cost_coverage)}</small>
  </div>
}

type Sample={comparable?:boolean;run_id:string;test_profile?:string;at:number;state:string;selector:string;models:string[];edited:boolean;tested:boolean
  full_passed:boolean|null;review_passed:boolean|null;first_passed:boolean|null;reworked:boolean
  elapsed_s:number|null;total_tokens:number|null;cost_micros:number|null}
type Visit={visit:(id:string)=>void}
const signals=[['完整回归','full_passed'],['一次通过','first_passed'],['复核','review_passed']] as const
const mark=(v:boolean|null)=>v===null?'—':v?'通过':'未通过'
const outcomes:Record<string,string>={equivalent:'语法树一致',semantic_duplicate:'语法树一致',verified:'已验证',unapproved:'未经批准',incomplete:'证据不完整',duplicate:'补丁重复',
  no_files:'无修改',test_failed:'测试失败',test_missing:'缺少测试',review_rejected:'复核未通过',review_missing:'缺少复核'}
function Compare({rows,visit}:Visit&{rows:Sample[]}){
  const [runs,update]=useState<string[]>([])
  const [busy,lock]=useState(false)
  const [error,fail]=useState('')
  const [result,show]=useState<Contest>()
  if(rows.length<2)return null
  async function compare(form:HTMLFormElement){
    const budget=Object.fromEntries(Array.from(new FormData(form)).filter(([,value])=>value!=='')
      .map(([key,value])=>[key,Number(value)]))
    lock(true);fail('');show(undefined)
    try{show(await api<Contest>('quality/contest',Object.keys(budget).length?{runs,budget}:{runs}))}
    catch(e){fail(errorText(e))}
    finally{lock(false)}
  }
  return <details className="compare-runs">
    <summary>对比隔离方案　{runs.length} / 6</summary>
    <p>选择 2–6 项原任务、测试预设和基线相同的独立运行。只比较回执和差异，不会回写。</p>
    <div>{rows.slice().reverse().map(r=><label key={r.run_id} title={r.run_id}>
      <input type="checkbox" disabled={busy||!runs.includes(r.run_id)&&runs.length>=6} checked={runs.includes(r.run_id)}
        onChange={e=>{update(e.target.checked?[...runs,r.run_id]:runs.filter(id=>id!==r.run_id));show(undefined);fail('')}}/>
      <code>{r.run_id.slice(0,10)}</code> {r.models.join(' + ')||r.selector} · {r.test_profile}
      <small>{new Date(r.at*1000).toLocaleString('zh-CN')}</small>
    </label>)}</div>
    <form className="limits" onSubmit={e=>{e.preventDefault();compare(e.currentTarget)}}
      onChange={()=>{show(undefined);fail('')}}>
      <small>可选上限仅用于本次追加建议，不会启动推理或修改项目配额。</small>
      <fieldset disabled={busy}>
        <label>候选上限<input type="number" name="limit" min={2} max={6} placeholder="4"/></label>
        <label>调用上限<input type="number" name="max_calls" min={0} placeholder="不限"/></label>
        <label>Token 上限<input type="number" name="max_tokens" min={0} placeholder="不限"/></label>
      </fieldset>
      <button type="submit" className="outline" disabled={busy||runs.length<2}>比较候选</button>
    </form>
    {error&&<p className="notice" role="alert">{error}</p>}
    {result&&<><ReviewPair result={result}/><section>
      <Budget result={result}/>
      <p>{result.selected?'建议查看 '+result.selected.slice(0,10):'没有符合条件的方案'}　{result.distinct} 份不同补丁 · {result.duplicates} 份重复</p>
      {result.ranked.map(r=><button key={r.id} title={r.patch_sha256||r.id} onClick={()=>visit(r.id)}>
        <b>#{r.rank}　{r.id.slice(0,10)} · {r.model}　{outcomes[r.reason]||r.reason}</b>
        <small>{r.changed_lines??'—'} 行改动 · 测试 {r.test==='pass'?'通过':r.test==='fail'?'失败':'未知'} · 复核 {r.review==='pass'?'通过':r.review==='changes_requested'?'需修改':'未知'}
          {r.duplicate_of?' · 与 '+r.duplicate_of.slice(0,10)+' 字节相同':r.semantic_of?' · 与 '+r.semantic_of.slice(0,10)+' 语法树一致':''}</small>
      </button>)}
    </section></>}
  </details>
}

function Trend({tick,visit}:Visit&{tick:number}){
  const {value,error}=usePoll('quality/history',()=>api<{runs:Sample[];truncated:boolean}>('quality/history'),0,tick)
  const [active,setActive]=useState('')
  const [metric,select]=useState(0)
  const [model,filter]=useState('')
  const [profile,setProfile]=useState('')
  const [result,match]=useState('')
  const rows=value?.runs
  if(error)return <p className="notice">{error}</p>
  if(!rows?.length)return <p className="muted">{value?'暂无已结束的编码任务。':'正在读取历史…'}</p>
  const key=signals[metric][1]
  const models=[...new Set(rows.flatMap(r=>r.models))]
  const profiles=[...new Set(rows.flatMap(r=>r.test_profile?[r.test_profile]:[]))]
  const samples=rows.filter(r=>(!model||r.models.includes(model))&&(!profile||r.test_profile===profile)&&(!result||mark(r[key])===result))
  const known=samples.filter(r=>r[key]!=null)
  const passed=known.filter(r=>r[key]).length
  const metered=samples.filter(r=>r.total_tokens!=null)
  const tokens=metered.reduce((total,r)=>total+r.total_tokens!,0)
  const run=samples.find(r=>r.run_id===active)||samples.at(-1)
  const max=Math.max(1,...samples.map(r=>r.elapsed_s||0))
  const stamp=(r:Sample)=>new Date(r.at*1000).toLocaleString('zh-CN')
  return <section className="trend">
    <div className="row spread">
      <b>最近 {rows.length} 次运行 · 匹配 {samples.length}</b>
      <select aria-label="趋势模型" value={model} onChange={e=>filter(e.target.value)}>
        <option value="">全部模型</option>
        {models.map(m=><option key={m}>{m}</option>)}
      </select>
      <select aria-label="趋势预设" value={profile} onChange={e=>setProfile(e.target.value)}>
        <option value="">全部预设</option>
        {profiles.map(p=><option key={p}>{p}</option>)}
      </select>
    </div>
    <div className="row trend-filter">
      <select aria-label="趋势指标" value={metric} onChange={e=>select(+e.target.value)}>
        {signals.map(([label],i)=><option key={label} value={i}>{label}</option>)}
      </select>
      <select aria-label="趋势结果" value={result} onChange={e=>match(e.target.value)}>
        <option value="">全部结果</option>
        <option>通过</option><option>未通过</option><option value="—">无记录</option>
      </select>
    </div>
    <Compare rows={rows.filter(r=>r.comparable)} key={tick} visit={visit}/>
    {!run?<p className="muted">暂无匹配的记录。</p>:<>
    <small className="trend-subset">
      {signals[metric][0]}　{passed} / {known.length} 通过 · {pct(known.length?passed/known.length:null)}　已计量 {metered.length?tokens.toLocaleString():'—'} Token
    </small>
    <div className="trend-bars" aria-label="完成时间从早到晚">
      {samples.map(r=><button key={r.run_id} aria-pressed={r===run} onClick={()=>setActive(r.run_id)}
        title={stamp(r)+' · '+mark(r[key])+' · '+(r.elapsed_s??'—')+' 秒'}>
        <i data-result={mark(r[key])} style={{height:Math.max(10,(r.elapsed_s||0)/max*100)+'%'}}/>
      </button>)}
    </div>
    <div className="row trend-legend"><small>从早到晚 · 柱高为用时</small>
      <small>通过</small><small>未通过</small><small>无记录</small></div>
    <div className="row spread">
      <small>{stamp(run)} · {status(run.state)}{run.reworked?' · 已返工':''}</small>
      <button onClick={()=>visit(run.run_id)}>查看运行 {run.run_id.slice(0,8)} ›</button>
    </div>
    <p>{run.models.join(' + ')||run.selector}{run.test_profile&&<small> · {run.test_profile}</small>}</p>
    <div className="row">{signals.map(([name,field])=><small key={field}>{name} {mark(run[field])}</small>)}</div>
    <small>{run.elapsed_s??'—'} 秒 · {run.total_tokens?.toLocaleString()??'—'} Token · 费用 {run.cost_micros==null?'—':run.cost_micros/1e6}</small>
    </>}
  </section>
}

export function ProjectQuality({visit}:Visit){
  const [tick,bump]=useState(0)
  const {value,error}=usePoll('quality',()=>api<Quality>('quality'),0,tick)
  return <div>
    <div className="row spread">
      <h3><ChartColumn/>项目编码质量</h3>
      <button onClick={()=>bump(n=>n+1)}><RotateCw/>刷新指标</button>
    </div>
    {error&&<p className="notice">{error}</p>}
    {value?<Metrics value={value}/>:!error&&<p className="muted">正在读取项目指标…</p>}
    <Trend tick={tick} visit={visit}/>
    <details className="criteria">
      <summary>统计口径</summary>
      <p>统计模型发起的编码和隔离任务。整合或手动测试等独立操作以服务记录为准。没有对应样本的指标显示为“—”。</p>
      <p>完整测试覆盖率统计已编辑任务中，最后一次编辑后有完整测试回执的比例。返工成功率统计检查或复核未通过后再次编辑并最终通过的比例。</p>
      <p>费用按项目计价单位表示，缺少计量时仅统计已返回的用量。累计用时按各运行分别相加。</p>
    </details>
  </div>
}
