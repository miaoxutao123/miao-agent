// Synthetic IPC only. No real windows, files, credentials, models, microphone or playback.
import {chromium} from 'playwright-core'
import {build} from 'esbuild'
import {fileURLToPath} from 'node:url'
import assert from 'node:assert/strict'

const root=fileURLToPath(new URL('.',import.meta.url))
const bundle=await build({
  absWorkingDir:root,stdin:{resolveDir:root,loader:'tsx',contents:`
    import './src/style.css'
    import {Workspaces} from './src/workspaces'
    import {createRoot} from 'react-dom/client'
    import {encodeWav} from './src/voice'
    window.synthetic=encodeWav(new Float32Array(1600))
    createRoot(document.querySelector('main')).render(<Workspaces initial="voice" close={()=>{}}/>)
  `},bundle:true,write:false,jsx:'automatic',outfile:'fixture.js',define:{'process.env.NODE_ENV':'"production"'}
})
const browser=await chromium.launch({channel:'msedge',headless:true,args:['--mute-audio','--disable-audio-output']})
try{
  const page=await browser.newPage({permissions:[],viewport:{width:1260,height:820}})
  page.setDefaultTimeout(5000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  const origin='https://miao-handoff.invalid/'
  await page.route('**/*',r=>r.request().url()===origin?r.fulfill({
    contentType:'text/html; charset=utf-8',body:'<html lang="zh"><meta charset="utf-8"><main></main></html>'}):r.abort())
  await page.goto(origin)
  await page.evaluate(()=>{
    window.calls=[]
    window.failures=[]
    Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{window.failures.push('mic');throw Error()}}})
    HTMLMediaElement.prototype.play=async()=>{window.failures.push('unexpected playback')}
    window.__TAURI_INTERNALS__={invoke:async(cmd,{path,body,...params})=>{
      window.calls.push({cmd,path,body,...params})
      const ok=data=>({status:200,data})
      if(cmd==='perceive_window')return {ticket:'temporary',width:500,height:400,dpi:96,
        controls:[{id:3,name:'行号',enabled:true,state:'off',action:'check',role:'复选框',rect:[5,5,76,36]}]}
      if(cmd==='stop_perception')return
      if(cmd==='execute_desktop')return {status:'completed',note:'不朗读原文',
        results:[{id:3,action:'check',state:'verified',before:'off',after:'on'}]}
      if(cmd==='agent'){
        if(path==='media'&&!body)return ok({assets:[{id:'wave',label:'合成样本',mime:'audio/wav'}]})
        if(path==='model-capabilities')return ok({operations:{asr:{models:{'windows-dictation':[], 'gemini-3.5-transcribe':[]}}}})
        if(path==='workflows'&&body.action==='list')return ok({runs:[],capabilities:['data','browser'],team:true})
        if(path==='variables/inspect'){
          if(window.delay)await new Promise(resolve=>window.release=resolve)
          return ok({matches:body.text.includes('测试凭据')?[{}]:[]})
        }
        if(path==='voice'&&body.action==='transcribe')return ok({segments:[
          {text:'不要带过去。',confidence:.88},{text:'勾选行号。',confidence:.94},{text:'测试凭据',confidence:.91}
        ]})
        if(path==='voice'&&body.action==='speak')return ok({wav:window.synthetic,duration_ms:100})
        if(path==='desktop/plan')return ok({steps:[{id:3,action:'check'}],reason:'proposed'})
      }
      window.failures.push(path||cmd);throw Error('unexpected call')
    }}
  })
  for(const f of bundle.outputFiles){
    if(f.path.endsWith('.css'))await page.addStyleTag({content:f.text})
    else await page.addScriptTag({content:f.text})
  }
  const btn=name=>page.getByRole('button',{name,exact:true})
  const draft=page.getByText('选择本机转写片段作为目标',{exact:true})
  const calls=()=>page.evaluate(()=>window.calls)
  const select=async i=>page.getByRole('checkbox',{name:'选择转写片段 '+i}).check()
  async function transcribe(){
    await btn('转写素材').click()
    await draft.click()
    assert(await btn('带入桌面操作').isDisabled())
    assert(await btn('带入跨应用任务').isDisabled())
  }
  await transcribe()
  await select(3)
  await btn('带入桌面操作').click()
  await page.getByText(/所选文字可能包含凭据/).waitFor()
  await page.getByRole('checkbox',{name:'选择转写片段 3'}).uncheck()
  await select(2)
  for(const width of [640,760,1260]){
    await page.setViewportSize({width,height:730})
    assert(await page.locator('.voice-draft').evaluate(n=>n.scrollWidth<=n.clientWidth+1))
  }
  await btn('带入跨应用任务').click()
  assert.equal(await page.getByLabel('任务目标').inputValue(),'勾选行号。')
  assert.equal(await page.getByLabel('执行模式').inputValue(),'local')
  assert.equal(await page.locator('.flow-apps input:checked').count(),0)
  await btn('语音工作台').click()
  assert.equal(await draft.count(),0)
  await btn('跨应用任务').click()
  assert.equal(await page.getByLabel('任务目标').inputValue(),'')
  await btn('语音工作台').click()
  await transcribe();await select(2)
  await page.evaluate(()=>window.delay=true)
  await btn('带入桌面操作').click()
  await page.waitForFunction(()=>window.release)
  await btn('跨应用任务').click()
  await page.evaluate(()=>{window.release();window.delay=false})
  assert.equal(await page.getByLabel('任务目标').inputValue(),'')
  await btn('语音工作台').click()
  await transcribe();await select(2)
  await btn('带入桌面操作').click()
  await btn('选择窗口').waitFor()
  assert(!(await calls()).some(r=>r.cmd==='perceive_window'||r.path==='desktop/plan'||r.cmd==='execute_desktop'))
  await btn('选择窗口').click()
  assert.equal(await page.getByLabel('操作目标').inputValue(),'勾选行号。')
  assert(!(await calls()).some(r=>r.path==='desktop/plan'||r.cmd==='execute_desktop'))
  await btn('本机规划').click()
  await btn('核对并执行').click()
  await btn('合成本机回执语音').click()
  await page.locator('.rc-speech-result audio').waitFor()
  const speak=(await calls()).find(r=>r.path==='voice'&&r.body.action==='speak').body
  assert.equal(speak.text,'操作结束。计划1步，其中1步已核验。')
  assert.equal((await calls()).find(r=>r.path==='desktop/plan').body.goal,'勾选行号。')
  assert(!(await calls()).some(r=>r.body?.allow_cloud||JSON.stringify(r).includes('不要带过去')))
  await btn('语音工作台').click()
  await btn('桌面感知').click()
  await btn('选择窗口').click()
  assert.equal(await page.getByLabel('操作目标').inputValue(),'')
  await btn('语音工作台').click()
  await page.getByLabel('识别模型').selectOption('gemini-3.5-transcribe')
  await page.getByRole('checkbox',{name:/仅这一次/}).check()
  await btn('转写素材').click()
  await page.getByText('不要带过去。',{exact:true}).waitFor()
  assert.equal(await draft.count(),0)
  await page.getByLabel('识别模型').selectOption('windows-dictation')
  assert.equal(await draft.count(),0)
  assert.deepEqual(await page.evaluate(()=>window.failures),[])
  assert.deepEqual(errors,[])
  console.log('PASS local speech selection, replay prevention, cloud isolation, no implicit execution, local receipt')
}finally{
  await browser.close()
}
