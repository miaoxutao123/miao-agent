// Voice UI only. A synthetic media-device object, in-memory Web Audio stubs and a
// local IPC simulator replace microphone, speaker, backend and network access.
import {chromium} from 'playwright-core'
import {build} from 'esbuild'
import {readFile} from 'node:fs/promises'
import {fileURLToPath} from 'node:url'
import assert from 'node:assert/strict'

const root=fileURLToPath(new URL('.',import.meta.url))
const javascript=await readFile(new URL('./src/microphone.js',import.meta.url),'utf8')
const bundle=await build({
  absWorkingDir:root,stdin:{resolveDir:root,loader:'tsx',contents:`
    import './src/style.css'
    import './src/b7.css'
    import './src/workspaces.css'
    import {Voice,encodeWav} from './src/voice'
    import {createRoot} from 'react-dom/client'
    import {useRef,useEffect,useState} from 'react'
    window.silentWav=encodeWav(new Float32Array(16000))
    function Test(){
      const dialog=useRef(null), [show,switchTo]=useState(true)
      useEffect(()=>dialog.current.showModal(),[])
      return <dialog className="resource" ref={dialog}>
        <div className="row resource-top"><button onClick={()=>switchTo(x=>!x)}>切换面板</button></div>
        {show&&<Voice tick={0}/>}
      </dialog>
    }
    createRoot(document.querySelector('main')).render(<Test/>)
  `},
  write:false,bundle:true,jsx:'automatic',outfile:'sandbox.js',define:{'process.env.NODE_ENV':'"production"'}
})

const browser=await chromium.launch({channel:'msedge',headless:true,args:['--mute-audio','--disable-audio-output']})
const problems=[]
try{
  const page=await browser.newPage({permissions:[],viewport:{width:1260,height:820}})
  page.setDefaultTimeout(3000)
  page.on('pageerror',err=>problems.push(err.message))
  // A secure origin is needed for crypto.randomUUID. Fulfil it locally and abort every other URL.
  const origin='https://miao-voice.invalid/'
  await page.route('**/*',route=>route.request().url()===origin ? route.fulfill({
    contentType:'text/html; charset=utf-8',body:'<html lang="zh"><meta charset="utf-8"><main></main></html>'
  }):route.abort())
  await page.goto(origin)
  await page.evaluate(()=>{
    const state=window.sim={
      calls:[],gets:[],opened:0,released:0,contexts:0,closed:0,outputs:0,playing:false,modules:[],
      mode:'normal',timers:new Map(),faults:[],processors:{},
      count(action){return this.calls.filter(c=>c.path==='voice'&&c.body.action===action).length},
      feed(peak,blocks){
        for(let i=0;i<blocks;i++){
          const a=new Float32Array(128).fill(peak)
          a[1]=-peak
          this.work.process([[a]])
        }
      },
      endTimer(){for(const cb of Array.from(this.timers.values()))cb()},
      hold(){return new Promise(resolve=>this.resume=resolve)}
    }
    // No native audio object is instantiated for capture. Playback is a flag only.
    HTMLMediaElement.prototype.play=async function(){state.playing=true}
    HTMLMediaElement.prototype.pause=function(){state.playing=false}
    const timeout=window.setTimeout.bind(window)
    const clear=window.clearTimeout.bind(window)
    window.setTimeout=(fn,ms,...args)=>{
      if(ms!==30000)return timeout(fn,ms,...args)
      const i=-state.gets.length-1
      state.timers.set(i,()=>fn(...args))
      return i
    }
    window.clearTimeout=i=>{state.timers.delete(i);clear(i)}
    Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async args=>{
      state.gets.push(args)
      if(state.mode==='denied')throw new Error('fixture declined')
      if(state.mode==='waiting')await state.hold()
      state.opened++
      let live=true
      const track={stop(){if(live){state.released++;live=false}}}
      return {getTracks:()=>[track]}
    }}})
    window.AudioContext=class{
      constructor({sampleRate}){
        state.contexts++
        if(sampleRate!==16000)state.faults.push('input rate')
        this.state='running'
        this.destination={}
        this.audioWorklet={addModule:async path=>{
          state.modules.push(path)
          if(state.mode==='preparing')await state.hold()
        }}
      }
      createMediaStreamSource(){return {connect(){},disconnect(){}}}
      async resume(){this.state='running'}
      async close(){if(this.state!=='closed'){this.state='closed';state.closed++}}
    }
    window.AudioWorkletProcessor=class{}
    window.registerProcessor=(name,klass)=>{state.processors[name]=klass}
    window.AudioWorkletNode=class{
      constructor(context,name){
        this.port={onmessage:null}
        const processor=state.work=new state.processors[name]()
        processor.port={postMessage:chunk=>this.port.onmessage?.({data:structuredClone(chunk)})}
      }
      connect(){state.outputs++}
      disconnect(){state.outputs--}
    }
    window.__TAURI_INTERNALS__={invoke:async(cmd,{path,body})=>{
      if(cmd!=='agent')throw new Error('unexpected native request')
      state.calls.push({path,body})
      const ok=data=>({status:200,data})
      if(path==='model-capabilities')return ok({operations:{asr:{models:{'windows-dictation':['audio'],
        ...(state.sense?{'sensevoice-small':['audio']}:{}),...(state.cloud?{'gemini-3.5-transcribe':['audio']}:{})}},
        tts:{models:{'windows-speech':['text'],...(state.cloud?{'gemini-3.8-flash-tts':['text']}:{})}}}})
      if(path==='media')return ok({assets:[
        {id:'picture',label:'Photo',mime:'image/png'},
        {id:'clip',label:'合成片段.wav',mime:'audio/wav'},
        ...(state.cloud?[{id:'alt',label:'第二段.wav',mime:'audio/wav'}]:[])
      ]})
      if(path==='variables/inspect'){
        if(state.mode==='inspecting')await state.hold()
        return ok({matches:body.text==='fixture-credential'?[{}]:[]})
      }
      if(path==='voice'&&body.action==='interrupt'){
        const previous=state.calls.filter(c=>c.path==='voice').at(-2)?.body
        if(previous?.token!==body.token||previous?.action==='interrupt')state.faults.push('wrong interruption token')
        return ok({interrupted:true})
      }
      if(path==='voice'&&body.action==='speak'){
        if(state.mode==='synthesizing')await state.hold()
        return ok({wav:window.silentWav,duration_ms:1000})
      }
      if(path==='voice'&&body.action==='transcribe'){
        const held=state.mode==='transcribing'
        if(held)await state.hold()
        const text=held?'旧请求内容':body.asset_id?'本机样本':state.phrase||'合成片段'
        return body.model==='sensevoice-small'?ok({model:body.model,elapsed_ms:84,segments:[{text,confidence:null,duration_ms:500}]}):
          ok({segments:[{text,confidence:.94,duration_ms:500}]})
      }
      state.faults.push('unexpected route '+path)
      throw new Error('unexpected IPC route')
    }}
  })
  await page.addScriptTag({content:javascript})
  for(const f of bundle.outputFiles){
    if(f.path.endsWith('.css'))await page.addStyleTag({content:f.text})
    else await page.addScriptTag({content:f.text})
  }
  const btn=name=>page.getByRole('button',{name,exact:true})
  const click=name=>btn(name).click()
  const mode=value=>page.evaluate(value=>{sim.mode=value;sim.resume=null},value)
  const resume=()=>page.evaluate(()=>{sim.mode='normal';sim.resume()})
  const wait=predicate=>page.waitForFunction(predicate)
  const status=page.getByRole('status')
  const text=page.locator('textarea')
  const calls=()=>page.evaluate(()=>sim.calls.filter(c=>c.path==='voice').map(({body:{token,...rest}})=>rest))
  const number=()=>page.evaluate(()=>sim.count('transcribe'))
  const feed=(peak,n)=>page.evaluate(([peak,n])=>sim.feed(peak,n),[peak,n])
  const start=async()=>{
    await click('开始录音')
    await wait(()=>sim.outputs===1)
    assert.equal(await btn('转写素材').isDisabled(),true)
  }
  const released=async()=>{
    assert.deepEqual(await page.evaluate(()=>[sim.opened-sim.released,sim.contexts-sim.closed,sim.outputs,sim.timers.size]),[0,0,0,0])
  }
  const wavInfo=wav=>{
    const b=Buffer.from(wav,'base64')
    assert.equal(b.subarray(0,4).toString(),'RIFF')
    assert.equal(b.subarray(8,16).toString(),'WAVEfmt ')
    assert.equal(b.readUInt32LE(4),b.length-8)
    assert.equal(b.readUInt32LE(40),b.length-44)
    assert.deepEqual([b.readUInt16LE(20),b.readUInt16LE(22),b.readUInt32LE(24),b.readUInt16LE(34)],[1,1,16000,16])
    return b
  }
  await page.getByRole('combobox',{name:'本机 WAV 素材'}).locator('option[value="clip"]').waitFor({state:'attached'})
  assert.equal(await page.locator('[aria-label="本机 WAV 素材"] option').count(),1)
  assert.equal(await page.evaluate(()=>sim.gets.length),0)
  await page.getByRole('combobox',{name:'语音语言'}).selectOption('en-US')
  await click('转写素材')
  await page.getByText('置信度 94%').waitFor()
  assert.deepEqual(await calls(),[{action:'transcribe',asset_id:'clip',language:'en-US'}])
  assert.equal(await text.inputValue(),'')
  await click('复制到下方编辑区')
  assert.equal(await text.inputValue(),'本机样本')
  await click('合成语音')
  await page.locator('audio').waitFor()
  assert.deepEqual((await calls()).at(-1),{action:'speak',language:'en-US',text:'本机样本'})
  const url=await page.locator('audio').getAttribute('src')
  assert.equal(await page.locator('a[download="miao-speech.wav"]').getAttribute('href'),url)
  assert.equal(wavInfo(url.split(',')[1]).length,32044)
  assert.equal(await page.evaluate(()=>sim.playing),false)
  for(const width of [1260,760,640,390]){
    await page.setViewportSize({width,height:660})
    for(const sel of ['dialog.resource','.voice7','.voice7 .kb-center','.voice7 .res-card']){
      const fit=await page.locator(sel).evaluate(el=>el.scrollWidth<=el.clientWidth+1)
      if(!fit)problems.push(sel+' horizontal overflow at '+width)
    }
  }
  await page.setViewportSize({width:760,height:640})
  await page.locator('audio').evaluate(el=>el.play())
  await click('打断')
  assert.equal(await page.evaluate(()=>sim.playing),false)
  await page.locator('audio').evaluate(el=>el.play())
  await click('切换面板')
  if(await page.evaluate(()=>sim.playing))problems.push('detached player not paused on unmount')
  await click('切换面板')
  await text.fill('fixture-credential')
  await click('合成语音')
  await page.getByText('请先去除疑似凭据。').waitFor()
  assert.equal((await calls()).length,2)
  await mode('inspecting')
  await click('合成语音')
  await wait(()=>!!sim.resume)
  await click('打断')
  await resume()
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  if((await status.innerText())!=='已打断。')problems.push('late inspection overrode interruption status')
  await text.fill('示例')
  await mode('synthesizing')
  await click('合成语音')
  await wait(()=>!!sim.resume)
  await click('打断')
  await resume()
  assert.equal(await page.locator('audio').count(),0)
  console.log('PASS WAV asset, editor copy, synthetic TTS, download and no automatic playback')

  await start()
  await feed(.5,32)
  await wait(()=>document.querySelector('progress').value>0)
  await click('结束录音')
  await page.getByText('合成片段',{exact:true}).waitFor()
  await released()
  const bytes=wavInfo((await calls()).at(-1).wav)
  assert.equal(bytes.length,44+2*4096)
  assert.equal(bytes.readInt16LE(44),16384)
  assert.equal(bytes.readInt16LE(46),-16383)
  let n=await number()
  await start()
  await feed(.25,32)
  await feed(0,87)
  assert.equal(await number(),n)
  await feed(0,1)
  await page.getByText('合成片段',{exact:true}).waitFor()
  assert.equal(await number(),n+1)
  await feed(.12,36)
  await page.evaluate(()=>sim.endTimer())
  await wait(()=>sim.outputs===0)
  await released()
  assert.equal(await number(),n+2)
  n=await number()
  await start()
  await feed(0,64)
  await click('结束录音')
  await released()
  assert.equal(await number(),n)
  await start()
  await feed(.35,1001)
  await page.getByText('合成片段',{exact:true}).waitFor()
  assert.equal(wavInfo((await calls()).at(-1).wav).length,44+2*128000)
  await click('结束录音')
  await released()
  assert.equal(await number(),n+1)
  n=await number()
  await start()
  await feed(.25,32)
  await click('打断')
  await released()
  assert.equal(await number(),n)
  await start()
  await feed(.25,32)
  await click('切换面板')
  await released()
  assert.equal(await number(),n)
  await click('切换面板')
  for(const state of ['waiting','preparing']){
    await mode(state)
    await click('开始录音')
    await wait(()=>!!sim.resume)
    await click('打断')
    await resume()
    await released()
  }
  await mode('preparing')
  await click('开始录音')
  await wait(()=>!!sim.resume)
  await page.evaluate(()=>sim.endTimer())
  await released()
  await resume()
  await released()
  await mode('denied')
  await click('开始录音')
  await page.getByText(/麦克风未开启/).waitFor()
  await released()
  console.log('PASS manual start and end, PCM, pause detection, simulated timeout, interruption, denial and panel cleanup')

  await mode('transcribing')
  await start()
  await feed(.3,32)
  await feed(0,88)
  await wait(()=>!!sim.resume)
  await click('打断')
  await released()
  await page.evaluate(()=>{sim.mode='normal'})
  await click('转写素材')
  await page.waitForFunction(expected=>sim.count('transcribe')===expected,n+2,{timeout:750})
    .catch(()=>problems.push('new request blocked behind interrupted transcription'))
  await resume()
  await page.getByText('本机样本',{exact:true}).waitFor()
  assert.equal(await page.getByText('旧请求内容').count(),0)
  await mode('transcribing')
  await click('转写素材')
  await wait(()=>!!sim.resume)
  await click('切换面板')
  await resume()
  await click('切换面板')
  assert.equal(await page.getByText('旧请求内容').count(),0)
  const tokens=await page.evaluate(()=>sim.calls.filter(c=>c.path==='voice'&&c.body.action!=='interrupt').map(c=>c.body.token))
  assert(tokens.every(t=>/^[a-f0-9]{32}$/.test(t)))
  assert.equal(new Set(tokens).size,tokens.length)
  assert.equal(await page.evaluate(()=>sim.count('interrupt')),3)
  await page.evaluate(()=>{sim.sense=true;sim.mode='normal'})
  await click('切换面板')
  await click('切换面板')
  await wait(()=>document.querySelector('[aria-label="识别模型"]').value==='sensevoice-small')
  await start()
  n=await number()
  await feed(.3,32)
  await feed(0,52)
  assert.equal(await number(),n)
  await feed(0,1)
  await page.getByText(/上段处理 84 ms/).waitFor()
  assert.equal((await calls()).at(-1).model,'sensevoice-small')
  assert.equal(await page.getByText(/NaN/).count(),0)
  await click('结束录音')
  await page.getByRole('combobox',{name:'识别模型'}).selectOption('windows-dictation')
  await click('转写素材')
  await page.getByText('置信度 94%').waitFor()
  assert.equal((await calls()).at(-1).model,'windows-dictation')
  await text.fill('合成语速')
  await page.locator('[aria-label="合成语速"]').press('ArrowRight')
  await click('合成语音')
  await page.locator('audio').waitFor()
  assert.equal((await calls()).at(-1).rate,1)
  console.log('PASS SenseVoice explicit routes, 420 ms endpointing, unknown confidence and speech rate')
  await page.evaluate(()=>{sim.cloud=true})
  await click('切换面板')
  await click('切换面板')
  const asr=page.getByRole('combobox',{name:'识别模型'})
  const tts=page.getByRole('combobox',{name:'合成模型'})
  await wait(()=>document.querySelector('[aria-label="识别模型"]').value==='sensevoice-small')
  assert.equal(await tts.inputValue(),'windows-speech')
  await asr.selectOption('gemini-3.5-transcribe')
  const approveWave=page.getByRole('checkbox',{name:/所选素材/})
  assert(await btn('开始录音').isDisabled())
  assert(await btn('转写素材').isDisabled())
  await approveWave.check()
  await page.getByRole('combobox',{name:'本机 WAV 素材'}).selectOption('alt')
  assert(!await approveWave.isChecked())
  await approveWave.check()
  await page.getByRole('combobox',{name:'语音语言'}).selectOption('en-US')
  assert(!await approveWave.isChecked())
  await approveWave.check()
  await click('转写素材')
  await page.getByText('本机样本',{exact:true}).waitFor()
  assert(!await approveWave.isChecked())
  assert(await btn('转写素材').isDisabled())
  assert.deepEqual((await calls()).at(-1),{action:'transcribe',asset_id:'alt',language:'en-US',model:'gemini-3.5-transcribe',allow_cloud:true})
  await text.fill('Test one')
  await tts.selectOption('gemini-3.8-flash-tts')
  const approveText=page.getByRole('checkbox',{name:/上面这段文字/})
  assert(await btn('合成语音').isDisabled())
  await approveText.check()
  await text.fill('Test two')
  assert(!await approveText.isChecked())
  await approveText.check()
  await page.getByRole('combobox',{name:'音色'}).selectOption('Puck')
  assert(!await approveText.isChecked())
  await approveText.check()
  await click('合成语音')
  await page.locator('audio').waitFor()
  assert.deepEqual((await calls()).at(-1),{action:'speak',text:'Test two',language:'en-US',voice:'Puck',model:'gemini-3.8-flash-tts',allow_cloud:true})
  assert(!await approveText.isChecked())
  assert(await btn('合成语音').isDisabled())
  for(const width of [1260,760,640,390]){
    await page.setViewportSize({width,height:720})
    for(const sel of ['dialog.resource','.voice7','.voice7 .kb-center','.voice7 .res-card']){
      assert(await page.locator(sel).evaluate(el=>el.scrollWidth<=el.clientWidth+1),sel+' cloud overflow at '+width)
    }
  }
  console.log('PASS explicit cloud models, target and voice changes consume consent, cloud recording disabled')
  await asr.selectOption('sensevoice-small')
  await page.getByRole('checkbox',{name:'本轮唤醒词'}).check()
  await page.locator('[aria-label="唤醒词"]').fill('你好喵喵')
  await start()
  await page.locator('audio').evaluate(el=>el.play())
  await feed(.45,32)
  assert(!await page.evaluate(()=>sim.playing))
  await feed(0,55)
  await page.getByText(/等待本轮唤醒词/).waitFor()
  assert.equal(await page.getByText('合成片段',{exact:true}).count(),0)
  await page.evaluate(()=>{sim.phrase='你好喵喵，请记笔记'})
  await feed(.4,32)
  await feed(0,55)
  await page.getByText('请记笔记',{exact:true}).waitFor()
  await click('结束录音')
  await released()
  assert((await calls()).filter(c=>c.wav).every(c=>!c.allow_cloud&&!c.model?.includes('gemini')))
  assert.equal(await text.inputValue(),'Test two')
  console.log('PASS per-recording wake phrase, no accidental text submission and barge-in')
  assert.deepEqual(await page.evaluate(()=>sim.faults),[])
  assert(await page.evaluate(()=>sim.modules.every(x=>x==='microphone.js')&&sim.gets.every(g=>g.video===false&&g.audio.channelCount===1)))
  assert.deepEqual(problems,[])
  console.log('PASS no stale results, complete playback cleanup, independent restart and widths 1260/760/640/390')
}finally{await browser.close()}
