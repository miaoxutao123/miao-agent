// Isolated first-use and UI interaction checks. No desktop or live service access.
import {chromium} from 'playwright-core'
import {pathToFileURL,fileURLToPath} from 'node:url'
import {resolve} from 'node:path'
import {mkdir} from 'node:fs/promises'
import assert from 'node:assert/strict'

const here=fileURLToPath(new URL('.',import.meta.url))
const baseline=process.argv.includes('--baseline')
const browser=await chromium.launch({channel:'msedge',headless:true})
const folder=resolve(here,'../.runtime/release-ui')
await mkdir(folder,{recursive:true})
const errors=[]
const page=await browser.newPage({viewport:{width:1250,height:820},colorScheme:'light'})
page.setDefaultTimeout(5500)
page.on('pageerror',e=>errors.push(e.message))
await page.route(/^https?:/,route=>{errors.push('Unexpected network access');return route.abort()})
await page.addInitScript(()=>{
  window.trace=[]
  window.__TAURI_INTERNALS__={invoke:async(command,{path,body}={})=>{
    window.trace.push({command,path,body})
    if(command==='open_project_home')return true
    if(command==='extensions_setup')return {ok:true,pages:[]}
    if(command!=='agent')throw Error('Unexpected call: '+command)
    const demo=localStorage.getItem('ui-test-demo')==='yes'
    const workspace={project:demo?'demo':'strata',workspace:'E:/Projects/CoastalLab',tools:5,skills:2,
      demo,demo_reason:demo?'no_model':undefined}
    if(path==='recall'&&body?.action==='status')return {status:200,data:{items:[],pending:[],total:0,pending_total:0}}
    if(path==='workspace/hub')return {status:200,data:{recent:[],inbox:[],preferences:{},environment:[]}}
    if(path==='capabilities')return {status:200,data:{items:[],services:[]}}
    if(path==='variables')return {status:200,data:{items:[]}}
    if(path==='media'&&!body)return {status:200,data:{
      assets:[{id:'mock-video',label:'样本',mime:'video/mp4',size:3,sha256:'1234567890abcdef'}],
      adapters:[],jobs:[],gpu:{available:false}
    }}
    if(path==='media'&&body?.action==='preview')return {status:200,data:{id:'mock-video',mime:'video/mp4',data_url:'data:video/mp4;base64,AAAA'}}
    if(path==='vectors'&&body?.action==='sources')return {status:200,data:{total:0,sources:[]}}
    if(path==='model-capabilities')return {status:200,data:{operations:{}}}
    if(body)return {status:400,data:{error:'unexpected POST'}}
    const models={qwen4:{local_strata:true,tools:true,inflight:0,queued:0,max_inflight:1}}
    const response=path==='workspace'?workspace:path==='models'?models:path==='activity'?{runs:[],local_jobs:[]}:[] 
    return {status:200,data:response}
  }}
})
const url=pathToFileURL(resolve(here,'dist/index.html')).href
const field=page.getByRole('textbox',{name:'输入任务'})
const shot=async(name)=>{
  await page.evaluate(()=>document.fonts.ready)
  await page.screenshot({path:resolve(folder,name+'.png'),animations:'disabled'})
}
const btn=name=>page.getByRole('button',{name,exact:true})
try{
  await page.goto(url)
  await page.getByText('AgentFlow 在线',{exact:true}).first().waitFor()
  if(baseline){
    await shot('before')
    console.log('PASS baseline')
  }
  if(!baseline){
    const guide=page.getByRole('region',{name:'快速上手'})
    await guide.getByText('核对工作区').waitFor()
    await shot('guide')
    await btn('下一步').click()
    await guide.getByText('了解本次授权').waitFor()
    await btn('上一步').click()
    await btn('跳过指引').click()
    await guide.waitFor({state:'hidden'})
    await page.reload()
    await field.waitFor()
    assert.equal(await guide.count(),0)
    await shot('after')
    await page.keyboard.press('F1')
    const modal=page.getByRole('dialog',{name:'帮助与关于'})
    await modal.waitFor()
    await btn('下一步').click()
    await btn('下一步').click()
    await btn('填入示例').click()
    await modal.waitFor({state:'hidden'})
    assert.match(await field.inputValue(),/项目/)
    await field.fill('新建草稿请勿替换')
    await btn('帮助与关于').click()
    await btn('下一步').click()
    await btn('下一步').click()
    await btn('继续编辑').click()
    assert.equal(await field.inputValue(),'新建草稿请勿替换')
    await page.keyboard.press('Control+k')
    const search=page.getByLabel('搜索会话和作业')
    await search.fill('语音')
    await btn('语音工作台').waitFor()
    assert.equal(await btn('并行编码').count(),0)
    await page.keyboard.press('Escape')
    await btn('更多工具').click()
    await btn('语音工作台').waitFor()
    await btn('更多工具').click()
    assert.equal(await btn('语音工作台').count(),0)
    await btn('设置').click()
    await page.getByLabel('主题',{exact:true}).selectOption('dark')
    await btn('关于 Miao').click()
    await modal.getByText(/1\.1\.0/).waitFor()
    await shot('about-dark')
    await modal.getByRole('button',{name:/miaoxutao123/}).click()
    assert.equal(await page.evaluate(()=>window.trace.filter(c=>c.command==='open_project_home').length),1)
    await page.keyboard.press('Escape')
    await modal.waitFor({state:'hidden'})
    await field.fill('')
    await shot('after-dark')
    await page.evaluate(()=>{localStorage.setItem('ui-test-demo','yes');localStorage.removeItem('miao.start.v1');localStorage.removeItem('miao.appearance.v1')})
    await page.reload()
    await guide.getByText('核对工作区').waitFor()
    await guide.getByText('离线演示').waitFor()
    for(const [width,height] of [[390,684],[640,480],[780,660],[1000,710],[1250,820]]){
      await page.setViewportSize({width,height})
      assert(await page.evaluate(()=>[document.body,document.querySelector('.center'),document.querySelector('.quick-guide'),document.querySelector('.composer')].every(e=>e.scrollWidth<=e.clientWidth+1)),'overflow '+width)
      if(width===640)await shot('guide-640')
    }
    await btn('下一步').click()
    await guide.getByText('了解离线演示').waitFor()
    await btn('下一步').click()
    await btn('填入示例').click()
    assert.equal(await field.inputValue(),'demo')
    assert.equal(await page.evaluate(()=>window.trace.filter(c=>c.body).length),0)
    await field.fill('')
    await shot('demo')
    assert.equal(await page.getByRole('button',{name:'多 Agent',exact:true}).isDisabled(),true)
    await page.getByRole('button',{name:'管理工作区'}).click()
    assert.equal(await page.getByRole('button',{name:'在新窗口打开文件夹'}).isDisabled(),true)
    await page.keyboard.press('Escape')
    await page.keyboard.press('Control+k')
    await search.fill('项目记忆')
    await btn('项目记忆').waitFor()
    await search.focus()
    await page.keyboard.press('Enter')
    await page.getByRole('dialog',{name:'工作台'}).waitFor().catch(async e=>{console.error(errors,await page.evaluate(()=>({active:document.activeElement.outerHTML.slice(0,245),state:window.trace.slice(-3)})));throw e})
    const target=page.getByRole('toolbar',{name:'切换工作台'}).getByRole('button',{name:'项目记忆'})
    assert.equal(await target.getAttribute('aria-pressed'),'true')
    assert.equal(await page.evaluate(()=>window.trace.filter(c=>c.path==='capabilities').length),0)
    for(const width of [1250,1121,1080,940,761,390,640,755]){
      await page.setViewportSize({width,height:690})
      assert(await page.getByRole('toolbar',{name:'切换工作台'}).evaluate(e=>e.scrollWidth<=e.clientWidth+1),'toolbar overflow '+width)
      if(width===640)await shot('toolbar-640')
    }
    await target.focus()
    await page.keyboard.press('ArrowUp')
    assert.equal(await page.evaluate(()=>document.activeElement.innerText),'跨应用任务')
    await page.keyboard.press('ArrowDown')
    assert.equal(await page.evaluate(()=>document.activeElement.innerText),'项目记忆')
    await page.setViewportSize({width:1250,height:820})
    await page.keyboard.press('ArrowRight')
    assert.equal(await page.evaluate(()=>document.activeElement.innerText),'桌面感知')
    await page.keyboard.press('End')
    assert.equal(await page.evaluate(()=>document.activeElement.innerText),'语音工作台')
    const toolbar=page.getByRole('toolbar',{name:'切换工作台'})
    await toolbar.getByRole('button',{name:'媒体工作台'}).click()
    await page.locator('.media-view video').evaluate(el=>{el.pause=()=>{window.didPause=true}})
    await toolbar.getByRole('button',{name:'多模态知识库'}).click()
    assert(await page.evaluate(()=>window.didPause),'preview did not release playback')
    await page.waitForFunction(()=>window.trace.some(c=>c.path==='vectors'))
    await target.click()
    await btn('刷新工作台').click()
    await page.waitForFunction(()=>window.trace.filter(c=>c.path==='recall').length>=3)
    const background=await page.evaluate(()=>window.trace.filter(c=>['media','vectors','model-capabilities'].includes(c.path)).map(c=>c.path).sort())
    assert.deepEqual(background,['media','media','media','model-capabilities','vectors'])
    await btn('关闭工作台').click()
    await page.keyboard.press('Control+k')
    assert.equal(await search.evaluate(el=>el===document.activeElement),true)
    await search.fill('')
    await field.fill('参考文本')
    assert.equal(await field.inputValue(),'参考文本')
    const ms=await page.evaluate(async()=>{
      const el=document.querySelector('textarea[aria-label="输入任务"]')
      const change=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set
      const samples=[]
      for(let i=0;i<60;i++){
        await new Promise(resolve=>requestAnimationFrame(resolve))
        const t=performance.now()
        change.call(el,el.value+'字')
        el.dispatchEvent(new Event('input',{bubbles:true}))
        await Promise.resolve()
        samples.push(performance.now()-t)
      }
      return samples.sort((a,b)=>a-b)
    })
    assert.equal((await field.inputValue()).length,64)
    console.log('PASS first run, skip, persistence, F1, About, local demo, draft, command search, widths, light/dark, playback cleanup, inactive panel requests')
    console.log('60 synthetic input-event-to-microtask samples. median',ms[30].toFixed(2),'ms, p95',ms[56].toFixed(2),'ms')
  }
  assert.deepEqual(errors,[])
}finally{await browser.close()}
