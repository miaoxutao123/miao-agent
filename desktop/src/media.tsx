import {useEffect,useLayoutEffect,useState} from 'react'
import {MediaPreview} from './media-preview'
import {AudioLines,Box,Cpu,Download,Image,ImagePlus,LoaderCircle,Play,Square,Upload} from 'lucide-react'
import {Creative} from './creative'
import {api,checkPublicInput,importAsset,usePoll} from './api'

type Asset={id:string;label?:string;mime:string;size:number;preview?:{width?:number;height?:number};sha256:string}
type Adapter={id:string;label:string;available:boolean;reason?:string;vram_mib:number;input_mime?:string;models?:string[];cloud?:boolean}
type Job={id:string;adapter:string;input?:string;prompt?:string;seed?:number;state:string;output?:string;native?:string;progress:number;model?:string;error?:string;warning?:string;width?:number;height?:number}
type Snapshot={image_budget?:{used:number;limit:number|null;window_hours:number};jobs:Job[];submitted_id?:string;assets:Asset[];adapters:Adapter[];gpu:{available:boolean;name:string;total_mib:number;free_mib:number;used_mib:number}}
type Data={id:string;mime:string;data_url:string}
const extensions:Record<string,string>={'image/png':'png','image/jpeg':'jpg','image/gif':'gif','audio/wav':'wav','video/mp4':'mp4','application/x-blender':'blend'}
const states:Record<string,string>={running:'生成中',queued:'排队中',completed:'已完成',cancelled:'已取消',failed:'失败',unknown:'待核对'}
const working=(job:Job)=>['queued','running'].includes(job.state)
const title=(a:Asset)=>a.label||a.id.slice(0,10)+'.'+extensions[a.mime]
const size=(a:Asset)=>[a.preview?.width?a.preview.width+' × '+a.preview.height:'',extensions[a.mime]?.toUpperCase(),a.size>=1048576?(a.size/1048576).toFixed(1)+' MB':Math.ceil(a.size/1024)+' KB'].filter(Boolean).join(' · ')
const refresh=(s:Snapshot)=>s.jobs.some(working)?1500:6500

async function mediaData(action:'preview'|'download',asset:Asset){
  const data=await api<Data>('media',{action,id:asset.id})
  if(data.id!==asset.id||!Object.hasOwn(extensions,data.mime)||data.mime!==asset.mime||
    !data.data_url.startsWith('data:'+data.mime+';base64,'))throw new Error('无法核对媒体类型')
  return data
}

export function Media({tick,active}:{tick:number;active:boolean}){
  const [revision,reload]=useState(0),[busy,setBusy]=useState(false),[note,notify]=useState('')
  const [adapter,setAdapter]=useState(''),[prompt,type]=useState(''),[seed,edit]=useState(''),[source,choose]=useState('')
  const [reviewing,review]=useState(''),[verdict,report]=useState<{output:string;message:string}>()
  const [selected,select]=useState(''),[follow,watch]=useState('')
  const snapshot=usePoll(active?'media':'',()=>api<Snapshot>('media'),refresh,tick+revision)
  const {jobs=[],assets=[],adapters=[],gpu}=snapshot.value||{}
  const engine=adapters.find(a=>a.id===adapter)||adapters.find(a=>a.available&&!a.input_mime)||adapters[0]
  const [imageModel,setImageModel]=useState(''),[confirm,approve]=useState(false)
  const external=engine?.id==='pie-image.v1'
  const model=engine?.models?.includes(imageModel)?imageModel:engine?.models?.[0]
  useLayoutEffect(()=>approve(false),[prompt,engine?.id,model,active])
  const needsPrompt=external||['qwen-art.v1','comfyui.v1'].includes(engine?.id)
  const inputs=assets.filter(a=>a.mime===engine?.input_mime)
  const audio=inputs.find(a=>a.id===source)||inputs[0]
  const asset=assets.find(a=>a.id===selected)||assets.find(a=>a.mime.startsWith('image/'))||assets[0]
  const native=asset?.mime==='application/x-blender'
  const preview=usePoll(active&&asset&&!native?asset.id:'',()=>mediaData('preview',asset),0,tick)
  useEffect(()=>{
    const job=jobs.find(j=>j.id===follow)
    if(job&&!working(job)){if(job.output)select(job.output);watch('')}
  },[jobs,follow])
  async function act(body?:Record<string,unknown>){
    if(busy)return
    notify('');setBusy(true)
    if(body?.allow_cloud)approve(false)
    try{
      if(typeof body?.prompt==='string'&&!await checkPublicInput(body.prompt)){
        notify('提示词可能含有敏感信息，未提交。请移除后再试。');return
      }
      const next=body?await api<Snapshot>('media',body):await importAsset<Snapshot>('media')
      if(!next)return
      if(body?.action==='submit'){
        const created=next.submitted_id||next.jobs.find(j=>!jobs.some(old=>old.id===j.id))?.id
        if(created)watch(created)
        type('');approve(false)
      }else if(!body){
        const added=next.assets.find(a=>!assets.some(old=>old.id===a.id))
        if(added){select(added.id);watch('');if(added.mime==='audio/wav')choose(added.id)}
        else notify('已导入，内容相同的素材会合并。')
      }
      reload(v=>v+1)
    }catch{notify(body?.allow_cloud?'提交结果未知，请刷新任务并核对账单，勿重复提交。':body?'请求未完成，请刷新核对任务、执行器及显存。':'导入失败，请检查格式和文件大小。')}
    finally{setBusy(false)}
  }
  async function compare(job:Job){
    if(!job.output||reviewing)return
    review(job.id);report(undefined);show(job.output)
    try{
      const r=await api<{model:string;note:string;verdict:'match'|'mismatch'|'uncertain'}>('media',{action:'review_image',id:job.id})
      const label={match:'符合要求',mismatch:'有明显差异',uncertain:'需人工核对'}[r.verdict]
      report({output:job.output,message:'本机 Qwen4 · '+label+'。'+r.note})
    }catch{report({output:job.output,message:'本机复核未完成，请检查 Strata 连接。图片已保留。'})}
    finally{review('')}
  }
  async function save(){
    if(!asset||busy)return
    setBusy(true);notify('')
    try{
      const data=await mediaData('download',asset)
      const link=document.createElement('a')
      link.href=data.data_url
      link.download='Miao-'+asset.id.slice(0,12)+'.'+extensions[data.mime]
      link.click()
    }catch{notify('导出失败，请刷新后重试。')}
    finally{setBusy(false)}
  }
  function show(id:string){select(id);watch('')}
  const budget=snapshot.value?.image_budget
  const limited=budget?.limit!=null&&budget.used>=budget.limit
  const validSeed=!seed||/^\d+$/.test(seed)&&Number(seed)<=2147483647
  return <div className="resource-layout media-layout">
    <section className="res-pane tint media-files">
      <div className="row spread"><h2>本机素材</h2><small>{assets.length} 项</small></div>
      <button className="outline" disabled={busy} onClick={()=>act()}><Upload/>导入媒体</button>
      <p className="res-help">PNG、JPEG、GIF、WAV、MP4<br/>单个文件不超过 8 MB</p>
      {!assets.length&&<div className="res-empty">导入或生成后，素材会出现在这里。</div>}
      {assets.map(a=><button className="res-entry row" key={a.id} aria-pressed={asset===a} onClick={()=>show(a.id)}>
        {a.mime==='audio/wav'?<AudioLines/>:a.mime.startsWith('image/')?<Image/>:<Box/>}
        <span className="grow"><b className="cut">{title(a)}</b><small>{size(a)}</small></span></button>)}
    </section>
    <section className="res-pane media-canvas">
      <div className="row spread"><h2 className="cut">{asset?title(asset):'预览'}</h2>
        {asset&&<button className="outline" disabled={busy} onClick={save}><Download/>导出</button>}</div>
      <div className="media-view">
        {!asset?<div className="res-empty"><ImagePlus/><p>导入一张图像或一段音频，<br/>也可以从右侧新建生成任务。</p></div>:
          native?<div className="res-empty"><Box/><p>Blender 源文件<br/>导出后可在 Blender 中打开。</p></div>:
          preview.value?<MediaPreview mime={asset.mime} src={preview.value.data_url} alt={'预览 '+title(asset)}/>:<small>{preview.error?'无法读取预览':'正在读取预览…'}</small>}
      </div>
      {asset&&<div className="row spread"><small>{size(asset)}</small><small className="cut" title={asset.sha256}>SHA-256　{asset.sha256?.slice(0,12)}</small></div>}
      {asset&&jobs.some(j=>j.output===asset.id&&j.warning==='size_mismatch')&&<small className="risk">供应商返回尺寸与请求的 1024 × 1024 不符。</small>}
      {asset&&verdict?.output===asset.id&&<p className="res-help" role="status">{verdict.message}</p>}
      <div className="row spread"><h3>生成任务</h3><small>{jobs.filter(working).length} 项进行中</small></div>
      <div className="media-jobs">
        {!jobs.length&&<small>暂无任务</small>}
        {jobs.map(j=><div key={j.id} className="row media-job">
          <div className="grow"><b className="cut">{adapters.find(a=>a.id===j.adapter)?.label||j.adapter}</b>
            <small className="cut">{j.model&&j.model+' · '}{j.id.slice(0,8)}{j.error==='provider_unconfirmed'?' · 供应商回执未确认，请先核对账单':j.error==='provider_rejected'?' · 供应商拒绝':''}{j.seed!=null&&' · 种子 '+j.seed}</small></div>
          <span className={j.state==='failed'?'risk':'good'}>{states[j.state]||j.state}</span>
          {working(j)&&<><progress max={100} value={j.progress||0}/><button disabled={busy} aria-label={'取消任务 '+j.id} onClick={()=>act({action:'cancel',id:j.id})}><Square/></button></>}
          {j.output&&j.adapter==='pie-image.v1'&&<button disabled={!!reviewing} title="将图片和要求送往本机 Qwen4 比较" onClick={()=>compare(j)}>{reviewing===j.id?'复核中…':'本机复核'}</button>}
          {j.output&&<button onClick={()=>show(j.output!)}>查看结果</button>}
          {j.native&&<button onClick={()=>show(j.native!)}>源文件</button>}
        </div>)}
      </div>
    </section>
    <section className="res-pane tint media-controls">
      <h2>新建任务</h2>
      <label>生成方式<select value={engine?.id||''} onChange={e=>setAdapter(e.target.value)}>{adapters.map(a=>
        <option key={a.id} value={a.id}>{a.label}{a.available?'':' · 不可用'}</option>)}</select></label>
      {engine&&<p className="res-help">{engine.reason||({'pattern.v1':'使用数学图案绘图，可设置种子复现。','blender.v1':'使用本机 Blender 生成几何场景、图像与源文件。',
        'waveform.v1':'从本机 WAV 文件绘制波形。','qwen-art.v1':'本机 Qwen4 解读描述，按场景参数绘制风景。','comfyui.v1':'使用本机已配置的 ComfyUI 工作流。'} as Record<string,string>)[engine.id]}</p>}
      {needsPrompt&&<label>画面描述<textarea maxLength={512} placeholder="例如，暮色中的松林与远山" autoComplete="off" spellCheck={false} value={prompt} onChange={e=>type(e.target.value)}/></label>}
      {external?<><label>图片模型<select value={model} onChange={e=>setImageModel(e.target.value)}>{engine.models?.map(m=><option key={m}>{m}</option>)}</select></label>
        <label className="row"><input type="checkbox" checked={confirm} onChange={e=>approve(e.target.checked)}/>允许将上方描述发给 pie-xian 生成一张图片，可能产生费用。</label></>:engine?.input_mime?<label>输入素材<select value={audio?.id||''} onChange={e=>choose(e.target.value)}>
        {!audio&&<option value="">请先导入 WAV 音频</option>}{inputs.map(a=><option value={a.id} key={a.id}>{title(a)}</option>)}</select></label>:
        <label>随机种子<input type="number" min="0" max="2147483647" placeholder="可选，默认为 0" value={seed} onChange={e=>edit(e.target.value)}/></label>}
      {!external&&!validSeed&&!engine?.input_mime&&<small className="risk">请输入 0 到 2147483647 的整数。</small>}
      <button className="primary" disabled={busy||!engine?.available||(needsPrompt&&!prompt.trim())||(external?(!confirm||!model||limited):engine?.input_mime?!audio:!validSeed)}
        onClick={()=>act({action:'submit',adapter:engine.id,...(needsPrompt?{prompt:prompt.trim()}:{}),
          ...(external?{model,allow_cloud:true,request_id:crypto.randomUUID().replaceAll('-','')}:engine.input_mime?{input:audio.id}:seed?{seed:Number(seed)}:{})})}>{busy?<LoaderCircle/>:<Play/>}开始生成</button>
      {(note||snapshot.error)&&<p role="status" className="risk">{note||'媒体服务不可用，请刷新。'}</p>}
      {external&&limited&&<small className="risk">已达到本项目近 24 小时出图次数上限。</small>}
      <Creative items={assets} current={asset} budget={budget} changed={()=>{approve(false);reload(v=>v+1)}}
        initial={jobs.find(j=>j.output===asset?.id)?.prompt||''} adopt={v=>{
          if(!needsPrompt)setAdapter(adapters.find(a=>a.available&&a.id==='qwen-art.v1')?.id||adapters.find(a=>a.cloud)?.id||'qwen-art.v1')
          type(v);approve(false);notify('已填入新描述，请核对后再提交。')
        }}/>
      <div className="res-card gpu">
        <h3><Cpu/>本机 GPU</h3>
        {gpu?.available?<><p>{gpu.name}</p><progress max={gpu.total_mib||1} value={gpu.used_mib||0}/>
          <small>可用 {gpu.free_mib} / {gpu.total_mib} MiB</small></>:<p className="res-help">未读取到显存状态</p>}
        {!!engine?.vram_mib&&<small>预计需要 {engine.vram_mib} MiB</small>}
      </div>
    </section>
  </div>
}
