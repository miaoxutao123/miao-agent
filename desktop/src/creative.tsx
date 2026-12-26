import {useEffect,useState} from 'react'
import {Columns2,Layers,WandSparkles} from 'lucide-react'
import './creative.css'
import {api} from './api'

type Item={id:string;label?:string;mime:string}
type Budget={limit:number|null;used:number;window_hours:number}
type Draft={label:string;prompt:string}
type Reply={model:string;note:string;prompt?:string;choice?:'A'|'B'|'none';variants?:Draft[];remaining?:number|null}
export function Creative({items,current,budget,changed,adopt,initial}:{
  items:Item[];current?:Item;budget?:Budget;changed:()=>void;adopt:(text:string)=>void;initial:string
}){
  const [goal,edit]=useState(''),[other,choose]=useState(''),[cap,setCap]=useState('')
  const [result,show]=useState<Reply>(),[note,notify]=useState(''),[waiting,lock]=useState(false)
  const options=items.filter(v=>v.id!==current?.id&&['image/png','image/jpeg'].includes(v.mime))
  const b=options.find(v=>v.id===other)||options[0]
  const [request,pin]=useState(''),[confirmClear,confirm]=useState(false)
  const stamp=JSON.stringify([current?.id,b?.id,goal])
  useEffect(()=>{confirm(false);setCap(budget?.limit==null?'':String(budget.limit))},[budget?.limit])
  const primary=current&&['image/png','image/jpeg'].includes(current.mime)
  const remaining=budget?budget.limit==null?null:Math.max(0,budget.limit-budget.used):result?.remaining
  async function run(action:'refine_image'|'compare_images'|'prepare_variants'){
    const pair=action==='compare_images'
    if(!current||!goal.trim()||waiting||(pair&&!b))return
    show(undefined);notify('');lock(true);pin(stamp)
    try{
      const ids=pair?[current.id,b.id]:[current.id]
      show(await api<Reply>('media',{action,ids,goal:goal.trim()}))
    }catch{notify('无法完成本机分析。请核对 Strata、目标和素材大小。')}
    finally{lock(false)}
  }
  const invalid=cap===''?budget?.limit==null:!/^\d+$/.test(cap)||Number(cap)>10000
  async function changeLimit(){
    if(invalid||waiting)return
    if(cap===''&&!confirmClear){confirm(true);return}
    confirm(false);lock(true);notify('')
    try{
      await api('media',{action:'image_limit',limit:cap===''?null:Number(cap)})
      notify('项目出图上限已更新。');changed()
    }catch{notify('未更新，请刷新后核对。')}
    finally{lock(false)}
  }
  return <div className="creative-panel">
    {budget&&<details><summary>云端出图 · 近 24 小时 {budget.used} / {budget.limit??'不限'}</summary>
      <label>项目出图次数上限<input type="text" inputMode="numeric" value={cap} disabled={waiting}
        onChange={e=>{setCap(e.target.value);confirm(false)}} placeholder="留空不限，0 为停用"/></label>
      <p className="res-help">按提交次数计算，包含未确认的请求。相同任务 ID 不重复计算。</p>
      <button className="outline" onClick={changeLimit} disabled={waiting||invalid}>{confirmClear?'确认解除上限':'保存次数上限'}</button>
    </details>}
    {primary&&<details><summary>本机改写与图片比选</summary>
      <p className="res-help">当前预览为 A。仅在本机 Qwen4 中核对，不会触发生成。</p>
      <label>创作目标<textarea rows={3} maxLength={512} value={goal} disabled={waiting}
        placeholder="例如，主体应为白色折纸猫" onChange={e=>edit(e.target.value)}/></label>
      {initial&&<button disabled={waiting} onClick={()=>edit(initial)}>使用原始要求</button>}
      <div className="creative-tools">
        <button className="outline" onClick={()=>run('refine_image')} disabled={waiting||!goal.trim()}><WandSparkles/>建议新提示词</button>
        <button className="outline" onClick={()=>run('prepare_variants')} disabled={waiting||!goal.trim()}><Layers/>双方案</button>
      </div>
      {b&&<><label>候选 B<select value={b.id} disabled={waiting} onChange={e=>choose(e.target.value)}>
        {options.map(o=><option key={o.id} value={o.id}>{o.label||o.id.slice(0,14)}</option>)}</select></label>
        <button className="outline" onClick={()=>run('compare_images')} disabled={waiting||!goal.trim()}><Columns2/>比较两张图</button></>}
      {waiting&&<p role="status">正在处理…</p>}
      {stamp===request&&result&&<div className="res-card">
        {result.choice&&<b>{result.choice==='none'?'暂无合适候选':'建议选用 '+result.choice}</b>}
        {result.variants&&<b>两个本机草案</b>}
        <p>{result.note}</p>
        {result.variants&&<>
          <small className={remaining===0?'risk':'good'}>{remaining==null?'项目未设次数上限':'近 24 小时还可提交 '+remaining+' 次云端出图'}</small>
          {result.variants.map((v,i)=><section className="creative-draft" key={i}>
            <h3>方案 {i+1} · {v.label}</h3>
            <p>{v.prompt}</p>
            <button className="outline" onClick={()=>adopt(v.prompt)}>采用方案 {i+1}</button>
          </section>)}
          <small>采用只会填入描述。云端出图需重新确认。</small>
        </>}
        {result.prompt&&<><p>{result.prompt}</p>
          <button onClick={()=>adopt(result.prompt!)}>填入画面描述</button></>}
      </div>}
    </details>}
    {note&&<p role="status">{note}</p>}
  </div>
}
