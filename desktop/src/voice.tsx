import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {AudioLines,Download,Mic,Play,Square} from 'lucide-react'
import {api,checkPublicInput,usePoll} from './api'

type Clip={id:string;label:string;mime:string}
type VoiceReply={wav:string;duration_ms:number}
type Speech={text:string;confidence:number|null;duration_ms:number}
type Engines={models?:Record<string,string[]>}
type SpeechCaps={operations:{asr?:Engines;tts?:Engines}}
const GEM_ASR='gemini-3.5-transcribe',GEM_TTS='gemini-3.8-flash-tts'
const engineName=(id:string)=>id===GEM_ASR?'Gemini · 云端':id==='sensevoice-small'?'SenseVoice · CPU':'Windows 识别'

export function encodeWav(samples:Float32Array){
  const b=new ArrayBuffer(44+2*samples.length),d=new DataView(b)
  function word(pos:number,text:string){for(let i=0;i<text.length;i++)d.setUint8(pos+i,text.charCodeAt(i))}
  word(0,'RIFF');d.setUint32(4,b.byteLength-8,true);word(8,'WAVEfmt ');d.setUint32(16,16,true)
  d.setUint16(20,1,true);d.setUint16(22,1,true);d.setUint32(24,16000,true);d.setUint32(28,32000,true)
  d.setUint16(32,2,true);d.setUint16(34,16,true);word(36,'data');d.setUint32(40,2*samples.length,true)
  for(let i=0;i<samples.length;i++)d.setInt16(44+i*2,Math.max(-32768,Math.min(32767,Math.round(samples[i]*32767))),true)
  const bytes=new Uint8Array(b)
  let binary=''
  for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192))
  return btoa(binary)
}

type SendDraft=(target:'perception'|'workflows',text:string)=>void

function Draft({rows,submit}:{rows:Speech[];submit:SendDraft}){
  const [picked,pick]=useState<number[]>([])
  const [busy,lock]=useState(false),[note,tell]=useState('')
  const alive=useRef(true)
  useLayoutEffect(()=>{alive.current=true;return ()=>{alive.current=false}},[])
  const value=rows.filter((_,i)=>picked.includes(i)).map(r=>r.text.trim()).join(' ').replace(/[\r\n]+/g,' ').trim()
  async function handoff(target:Parameters<SendDraft>[0]){
    if(busy||!value||value.length>320)return
    lock(true);tell('')
    try{
      if(value.includes('{{secret:')||!await checkPublicInput(value)){
        if(alive.current)tell('所选文字可能包含凭据，请重新选择。')
        return
      }
      if(alive.current)submit(target,value)
    }catch{if(alive.current)tell('本机检查不可用，未带入。')}
    finally{if(alive.current)lock(false)}
  }
  return <details className="voice-draft">
    <summary>选择本机转写片段作为目标</summary>
    <small>核对文字后再选择去向。只带入所选片段，不附音频、窗口画面或授权。需要手动开始规划。</small>
    {rows.map((r,i)=><label key={i} className="row"><input type="checkbox" disabled={busy}
      aria-label={'选择转写片段 '+(i+1)} checked={picked.includes(i)} onChange={()=>{
        pick(picked.includes(i)?picked.filter(n=>n!==i):[...picked,i]);tell('')
      }}/><span>{r.text}</span></label>)}
    {value&&<p>目标草稿　{value}</p>}
    <div className="row">
      <button className="outline" onClick={()=>handoff('perception')} disabled={busy||!value||value.length>320}>带入桌面操作</button>
      <button className="outline" onClick={()=>handoff('workflows')} disabled={busy||!value||value.length>320}>带入跨应用任务</button>
    </div>
    {value.length>320&&<small>所选文字超过 320 字，请减少片段。</small>}
    {note&&<small className="risk">{note}</small>}
  </details>
}

export function Voice({tick,onDraft}:{tick:number;onDraft?:SendDraft}){
  const [lang,language]=useState('zh-CN'),[text,type]=useState(''),[asset,pick]=useState('')
  const [chunks,set]=useState<Speech[]>([]),[notice,say]=useState(''),[listening,listen]=useState(false)
  const [pending,busy]=useState(false),[url,audio]=useState(''),[level,meter]=useState(0)
  const player=useRef<HTMLAudioElement>(null),capture=useRef<((flush:boolean)=>void)|null>(null)
  const epoch=useRef(0),queue=useRef(Promise.resolve())
  const [model,choose]=useState(''),[rate,speed]=useState(0),[pause,gap]=useState(0)
  const [latency,measured]=useState('')
  const [localResult,markLocal]=useState(false)
  const [speaker,setSpeaker]=useState('windows-speech'),[voice,setVoice]=useState('Kore')
  const [sendWave,allowWave]=useState(false),[sendText,allowText]=useState(false)
  const [wake,setWake]=useState(false),[keyword,setKeyword]=useState('你好喵喵')
  const awake=useRef(true)
  const caps=usePoll('voice-models',()=>api<SpeechCaps>('model-capabilities'),0,tick)
  const engines=caps.value?.operations.asr?.models
  const sense=!!engines?.['sensevoice-small']
  const engine=engines?.[model]?model:sense?'sensevoice-small':'windows-dictation'
  const remoteAsr=engine===GEM_ASR
  const hasTts=!!caps.value?.operations.tts?.models?.[GEM_TTS]
  const remoteTts=hasTts&&speaker===GEM_TTS
  const pauseMs=pause||(engine==='sensevoice-small'?420:700)
  const media=usePoll('audio',()=>api<{assets:Clip[]}>('media'),0,tick)
  const clips=(media.value?.assets||[]).filter(c=>c.mime==='audio/wav')
  const selected=clips.find(c=>c.id===asset)||clips[0]
  useLayoutEffect(()=>{allowWave(false);allowText(false)},[selected?.id,engine,lang,speaker,voice,text,tick])
  useLayoutEffect(()=>{markLocal(false)},[engine,lang,selected?.id,tick])
  const running=useRef('')
  function interrupt(){
    epoch.current++;queue.current=Promise.resolve()
    allowWave(false);allowText(false)
    const token=running.current
    running.current=''
    if(token)void api('voice',{action:'interrupt',token}).catch(()=>{})
    player.current?.pause()
    capture.current?.(false)
  }
  const stop=()=>{interrupt();listen(false);busy(false);meter(0)}
  async function speech<T>(data:object){
    const token=crypto.randomUUID().replaceAll('-','')
    running.current=token
    try{return await api<T>('voice',{...data,token})}
    finally{if(running.current===token)running.current=''}
  }
  useEffect(()=>{const audio=player.current;return ()=>audio?.pause()},[url])
  useEffect(()=>interrupt,[])
  function transcribe(data:{asset_id?:string;wav?:string},id:number){
    if(remoteAsr&&(!data.asset_id||!sendWave))return
    busy(true)
    const task=queue.current.then(async()=>{
      if(id!==epoch.current)return
      try{
        const r=await speech<{segments:Speech[];model?:string;elapsed_ms?:number}>({
          action:'transcribe',language:lang,...(remoteAsr?{model:GEM_ASR,allow_cloud:true}:sense?{model:engine}:{}),...data})
        if(id!==epoch.current)return
        if(r.model&&r.elapsed_ms!=null)measured(engineName(r.model)+' · 上段处理 '+r.elapsed_ms+' ms')
        let rows=r.segments
        if(data.wav&&!awake.current){
          const key=keyword.trim().toLowerCase()
          const pos=rows.findIndex(s=>s.text.toLowerCase().includes(key))
          if(pos<0){say('等待本轮唤醒词。唤醒前的内容不会展示。');return}
          awake.current=true
          rows=rows.slice(pos)
          const first=rows[0],end=first.text.toLowerCase().indexOf(key)+key.length
          rows=[{...first,text:first.text.slice(end).replace(/^[，。、,.!！?？\s]+/,'')},...rows.slice(1)].filter(s=>s.text)
          if(!rows.length){say('已唤醒，请继续说话。');return}
        }
        markLocal(!remoteAsr)
        set(v=>v.concat(rows));say(rows.length?'请核对识别结果，文字不会自动发送。':'没有识别出清晰的语音。')
      }catch{if(id===epoch.current)say(remoteAsr?'云端转写未确认，请先核对供应商记录。':'转写未完成。请检查识别模型和 WAV 格式。')}
    })
    queue.current=task
    void task.finally(()=>{if(id===epoch.current&&task===queue.current)busy(false)})
  }
  async function record(){
    if(remoteAsr||wake&&keyword.trim().length<2)return
    stop();const id=epoch.current
    awake.current=!wake
    set([]);measured('');listen(true);say('等待麦克风授权…')
    let stream:MediaStream|undefined,ctx:AudioContext|undefined,work:AudioWorkletNode|undefined,timer=0
    const frames=new Float32Array(128000)
    let n=0,silence=0,talk=false
    function flush(){
      if(n>=4000&&talk&&id===epoch.current)transcribe({wav:encodeWav(frames.slice(0,n))},id)
      n=0;silence=0;talk=false
    }
    const close=(send:boolean)=>{
      window.clearTimeout(timer)
      if(work){work.port.onmessage=null;work.disconnect()}
      stream?.getTracks().forEach(t=>t.stop())
      if(ctx&&ctx.state!=='closed')void ctx.close()
      if(send)flush()
      if(capture.current===close)capture.current=null
      if(id===epoch.current){listen(false);meter(0);say(send?'采集已停止，已录片段将在本机处理。':'已停止。')}
    }
    capture.current=close
    try{
      stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true},video:false})
      if(epoch.current!==id||capture.current!==close){stream.getTracks().forEach(t=>t.stop());return}
      timer=window.setTimeout(()=>close(true),30000)
      ctx=new AudioContext({sampleRate:16000})
      await ctx.audioWorklet.addModule('microphone.js')
      if(epoch.current!==id||capture.current!==close)return
      work=new AudioWorkletNode(ctx,'miao-pcm')
      const mic=ctx.createMediaStreamSource(stream)
      work.port.onmessage=({data:v}:{data:Float32Array})=>{
        if(id!==epoch.current)return
        if(n+v.length>frames.length)flush()
        frames.set(v,n);n+=v.length
        const peak=v.reduce((a,x)=>Math.max(a,Math.abs(x)),0)
        if(peak>.021){
          if(!talk)player.current?.pause()
          talk=true;silence=0
        }else silence+=v.length
        if(n%1024<v.length)meter(Math.min(1,peak*6))
        if(!talk&&n>4800){
          frames.copyWithin(0,n-3200,n)
          n=3200
        }
        if(talk&&silence>=pauseMs*16)flush()
      }
      mic.connect(work);work.connect(ctx.destination)
      say(wake?'正在本机等待唤醒词「'+keyword.trim()+'」。':'正在本机分段转写，停顿约 '+pauseMs+' 毫秒后提交一段。')
    }catch{if(capture.current===close){close(false);say('麦克风未开启。可从媒体工作台选择本机 WAV。')}}
  }
  async function speak(){
    if(remoteTts&&!sendText)return
    stop();const id=epoch.current
      audio('');busy(true);say(remoteTts?'正在云端合成…':'正在本机合成…')
      try{
        if(!await checkPublicInput(text)){if(id===epoch.current)say('请先去除疑似凭据。');return}
        if(id!==epoch.current)return
        const r=await speech<VoiceReply>({action:'speak',language:lang,text,...(remoteTts?{model:GEM_TTS,voice,allow_cloud:true}:rate?{rate}:{})})
        if(id===epoch.current){audio('data:audio/wav;base64,'+r.wav);say('已合成 '+(r.duration_ms/1000).toFixed(1)+' 秒语音，点击播放可试听。')}
      }catch{if(id===epoch.current)say(remoteTts?'云端合成未确认，请先核对供应商记录。':'请检查本机语音合成语言包。')}
      finally{if(id===epoch.current)busy(false)}
  }
  return <div className="res-pane voice7"><div className="kb-center">
    <div className="row spread"><h2><AudioLines/>语音工作台</h2>
    <select aria-label="语音语言" className="kb-model" value={lang} disabled={pending||listening} onChange={e=>language(e.target.value)}>
      <option value="zh-CN">简体中文</option><option value="en-US">English</option></select></div>
    <p className="res-help">麦克风仅在本机处理，每次最多 30 秒。点击打断会停播并丢弃未返回的片段。</p>
    <section className="res-card">
      <div className="row">
        <label className="grow">识别模型<select aria-label="识别模型" value={engine} disabled={pending||listening} onChange={e=>{choose(e.target.value);measured('')}}>
          {sense&&<option value="sensevoice-small">SenseVoice · CPU</option>}
          {(!sense||engines?.['windows-dictation'])&&<option value="windows-dictation">Windows 识别</option>}
          {engines?.[GEM_ASR]&&<option value={GEM_ASR}>Gemini 3.5 · 云端素材</option>}
        </select></label>
        <label className="grow">停顿分段<select disabled={remoteAsr||pending||listening} aria-label="停顿分段" value={pause} onChange={e=>gap(Number(e.target.value))}>
          <option value="0">自动 · {engine==='sensevoice-small'?420:700} ms</option>
          <option value="350">短停顿 · 350 ms</option><option value="700">自然 · 700 ms</option>
          <option value="1200">长停顿 · 1200 ms</option>
        </select></label>
      </div>
      {!remoteAsr&&<div className="row">
        <label className="row"><input type="checkbox" checked={wake} onChange={e=>setWake(e.target.checked)} disabled={pending||listening}/>本轮唤醒词</label>
        {wake?<input aria-label="唤醒词" className="grow" maxLength={24} value={keyword} disabled={pending||listening} onChange={e=>setKeyword(e.target.value)}/>:<small>开始录音后，检测到语音会中断当前播放。</small>}
      </div>}
      {wake&&!remoteAsr&&<small>需手动点开始录音。仅当本机某一段识别结果包含上述词语时才开始显示文字。请至少输入两个字符。</small>}
      <div className="row"><button className="primary" disabled={remoteAsr||!listening&&wake&&keyword.trim().length<2} onClick={()=>listening?capture.current?.(true):record()}><Mic/>{listening?'结束录音':'开始录音'}</button>
      <progress max={1} value={level} aria-label="麦克风音量"/><button className="outline" onClick={()=>{stop();say('已打断。')}}><Square/>打断</button></div>
      {remoteAsr&&<label className="row"><input type="checkbox" checked={sendWave} disabled={pending||!selected} onChange={e=>allowWave(e.target.checked)}/>
        仅这一次将所选素材「{selected?.label||'未选择'}」的音频发送给 Google Gemini 3.5 转写，可能计费。不会发送麦克风分段。</label>}
      <div className="row"><select aria-label="本机 WAV 素材" disabled={listening||pending} value={selected?.id||''} onChange={e=>pick(e.target.value)}>
        {!clips.length&&<option value="">可从媒体工作台导入 WAV</option>}{clips.map(a=><option key={a.id} value={a.id}>{a.label}</option>)}</select>
        <button disabled={!selected||pending||listening||remoteAsr&&!sendWave} onClick={()=>{stop();set([]);measured('');say('正在转写…');transcribe({asset_id:selected.id},epoch.current)}}>转写素材</button></div>
      <p className="res-help">支持最长 30 秒、4 MiB 以内的 16 位 PCM WAV。{remoteAsr?'仅处理本次所选素材。':engine==='sensevoice-small'?'SenseVoice 自动识别语言。':'需要对应语言的 Windows 识别包。'}</p>
      {latency&&<small>{latency}</small>}
      {chunks.map((r,i)=><div key={i} className="row spread"><span>{r.text}</span><small>{r.confidence!=null?'置信度 '+Math.round(r.confidence*100)+'%':(r.duration_ms/1000).toFixed(1)+' 秒'}</small></div>)}
      {chunks.length>0&&<button onClick={()=>type(chunks.map(r=>r.text).join(' ').slice(0,320))}>复制到下方编辑区</button>}
      {onDraft&&localResult&&!remoteAsr&&!listening&&!pending&&chunks.length>0&&
        <Draft rows={chunks} submit={(target,value)=>{stop();onDraft(target,value)}}/>}
    </section>
    <p role="status">{notice}</p>
    <label>朗读内容<textarea rows={4} maxLength={320} value={text} onChange={e=>type(e.target.value)} placeholder="输入要合成的文字，最多 320 字"/></label>
    {hasTts&&<div className="row"><label className="grow">合成模型<select aria-label="合成模型" value={speaker} disabled={pending||listening} onChange={e=>setSpeaker(e.target.value)}>
      <option value="windows-speech">Windows · 本机</option><option value={GEM_TTS}>Gemini 3.8 Flash · 云端</option>
    </select></label>
      {remoteTts&&<label className="grow">音色<select aria-label="音色" value={voice} disabled={pending||listening} onChange={e=>setVoice(e.target.value)}>
        {['Kore','Puck','Aoede','Orus'].map(v=><option key={v}>{v}</option>)}
      </select></label>}
    </div>}
    {remoteTts?<label className="row"><input type="checkbox" checked={sendText} disabled={pending||listening||!text.trim()} onChange={e=>allowText(e.target.checked)}/>
      只将上面这段文字发送给 Google Gemini 3.8 Flash TTS 合成一次，可能计费。</label>:<label className="row">合成语速<input aria-label="合成语速" type="range" min={-3} max={3} step={1}
      style={{width:'50%',padding:0}} value={rate} disabled={pending||listening} onChange={e=>speed(Number(e.target.value))}/><span>{rate===0?'标准':rate>0?'+'+rate:rate}</span></label>}
    <div className="row"><button className="primary" disabled={pending||listening||!text.trim()||remoteTts&&!sendText} onClick={speak}><Play/>合成语音</button>
      {url&&<><audio ref={player} src={url} controls/><a href={url} download="miao-speech.wav"><Download/>保存 WAV</a></>}</div>
  </div></div>
}
