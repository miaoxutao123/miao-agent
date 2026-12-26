// Render the actual media panel against in-memory IPC. No file picker, provider or credentials.
import {chromium} from 'playwright-core'
import {build} from 'esbuild'
import assert from 'node:assert/strict'
import {fileURLToPath} from 'node:url'

const root=fileURLToPath(new URL('.',import.meta.url))
const out=await build({
  absWorkingDir:root,stdin:{resolveDir:root,loader:'tsx',contents:`
    import './src/style.css'
    import './src/studio.css'
    import './src/workbench.css'
    import {Workspaces} from './src/workspaces'
    import {createRoot} from 'react-dom/client'
    createRoot(document.querySelector('main')).render(<Workspaces initial="media" close={()=>{}}/>)
  `},
  bundle:true,write:false,jsx:'automatic',outfile:'fixture.js',define:{'process.env.NODE_ENV':'"production"'}
})
const browser=await chromium.launch({channel:'msedge',headless:true})
try{
  const page=await browser.newPage({viewport:{width:1260,height:820},offline:true,serviceWorkers:'block'})
  page.setDefaultTimeout(6000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  // randomUUID requires a secure origin, served entirely by this route.
  const origin='https://miao-media.invalid/'
  await page.route('**/*',route=>{
    if(route.request().isNavigationRequest()&&route.request().url()===origin){
      return route.fulfill({contentType:'text/html',body:'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><main></main></html>'})
    }
    errors.push('Unexpected network request')
    return route.abort()
  })
  await page.goto(origin)
  await page.evaluate(()=>{
    const canvas=document.createElement('canvas')
    canvas.width=832
    canvas.height=1248
    const ctx=canvas.getContext('2d')
    ctx.fillStyle='#327560'
    ctx.fillRect(0,0,832,1248)
    ctx.fillStyle='#eed173'
    ctx.fillRect(175,320,482,608)
    const image=canvas.toDataURL('image/jpeg')
    const output='media_'+'a'.repeat(64)
    const snapshot={
      gpu:{available:false},jobs:[],assets:[],
      adapters:[
        {id:'pattern.v1',label:'程序绘图',available:true,vram_mib:0},
        {id:'pie-image.v1',label:'云端图片 · pie-xian',available:true,vram_mib:0,cloud:true,
          models:['gpt-image-2.6','gpt-image-2.5','grok-imagine-image-lite']}
      ]
    }
    window.trace=[]
    window.unexpected=[]
    window.__TAURI_INTERNALS__={invoke:async(cmd,{path,body})=>{
      const ok=data=>({status:200,data:structuredClone(data)})
      const bad=()=>{window.unexpected.push([cmd,path,body?.action]);throw Error('Unexpected IPC')}
      window.trace.push({cmd,path,body:structuredClone(body)})
      if(cmd!=='agent')return bad()
      if(path==='variables/inspect')return ok({matches:body.text==='合成敏感测试'?[{kind:'fixture'}]:[]})
      if(path!=='media')return bad()
      if(!body)return ok(snapshot)
      if(body.action==='submit'){
        if(body.prompt==='模拟未确认回执')return {status:503,data:{error:'unknown'}}
        await new Promise(resolve=>{window.releaseSubmit=resolve})
        const id=body.request_id
        snapshot.jobs=[{id,adapter:body.adapter,model:body.model,prompt:body.prompt,state:'completed',
          progress:100,output,width:832,height:1248,warning:'size_mismatch'}]
        snapshot.assets=[{id:output,label:'合成画面',sha256:output.slice(6),mime:'image/jpeg',
          size:Math.floor(image.length*3/4),preview:{width:832,height:1248}}]
        return ok({...snapshot,submitted_id:id})
      }
      if(body.action==='preview'&&body.id===output)return ok({id:output,mime:'image/jpeg',data_url:image})
      if(body.action==='review_image'&&body.id===snapshot.jobs[0]?.id){
        await new Promise(resolve=>{window.releaseReview=resolve})
        return ok({model:'qwen4',verdict:'mismatch',note:'实际为矩形色块。'})
      }
      return bad()
    }}
  })
  for(const f of out.outputFiles){
    if(f.path.endsWith('.css'))await page.addStyleTag({content:f.text})
    else await page.addScriptTag({content:f.text})
  }
  const panel=page.getByRole('dialog',{name:'工作台'})
  const button=name=>panel.getByRole('button',{name,exact:true})
  const adapter=panel.getByLabel('生成方式')
  const model=panel.getByLabel('图片模型')
  const prompt=panel.getByLabel('画面描述')
  const consent=panel.getByRole('checkbox',{name:/pie-xian/})
  const submit=button('开始生成')
  const calls=action=>page.evaluate(k=>window.trace.filter(t=>t.body?.action===k).map(t=>t.body),action)
  async function unapproved(){
    await page.waitForFunction(()=>document.querySelector('.media-controls input[type=checkbox]')?.checked===false)
    assert(!await consent.isChecked())
    assert(await submit.isDisabled())
  }
  await adapter.locator('option[value="pie-image.v1"]').waitFor({state:'attached'})
  assert.equal(await adapter.inputValue(),'pattern.v1')
  await adapter.selectOption('pie-image.v1')
  await prompt.fill('一只折纸猫')
  await unapproved()
  await consent.check()
  assert(await submit.isEnabled())
  await model.selectOption('grok-imagine-image-lite')
  await unapproved()
  await consent.check()
  await prompt.fill('白色背景上的折纸猫')
  await unapproved()
  await prompt.fill('合成敏感测试')
  await consent.check()
  await submit.click()
  await panel.getByText(/提示词可能含有敏感信息/).waitFor()
  await unapproved()
  assert.equal((await calls('submit')).length,0)
  const description='白色背景上的折纸猫'
  await prompt.fill(description)
  await consent.check()
  await submit.dblclick()
  await page.waitForFunction(()=>!!window.releaseSubmit)
  await unapproved()
  const sent=await calls('submit')
  assert.equal(sent.length,1)
  const id=sent[0].request_id
  assert.match(id,/^[0-9a-f]{32}$/)
  assert.deepEqual(sent[0],{action:'submit',adapter:'pie-image.v1',model:'grok-imagine-image-lite',
    prompt:description,allow_cloud:true,request_id:id})
  await page.evaluate(()=>window.releaseSubmit())
  const preview=panel.getByRole('img',{name:/预览 合成画面/})
  await preview.waitFor()
  assert.deepEqual(await preview.evaluate(async img=>{await img.decode();return [img.naturalWidth,img.naturalHeight]}),[832,1248])
  await panel.locator('.media-canvas').getByText(/832 × 1248/).waitFor()
  await panel.getByText(/供应商返回尺寸与请求的 1024 × 1024 不符/).waitFor()
  assert.equal(await prompt.inputValue(),'')
  await unapproved()
  assert.deepEqual(await calls('preview'),[{action:'preview',id:'media_'+'a'.repeat(64)}])
  assert.equal((await calls('review_image')).length,0)
  await button('本机复核').dblclick()
  await page.waitForFunction(()=>!!window.releaseReview)
  assert(await button('复核中…').isDisabled())
  assert.deepEqual(await calls('review_image'),[{action:'review_image',id}])
  await page.evaluate(()=>window.releaseReview())
  await panel.getByText(/本机 Qwen4 · 有明显差异。实际为矩形色块。/).waitFor()
  await unapproved()
  assert.deepEqual(await calls('submit'),sent)
  for(const width of [640,760,1260]){
    await page.setViewportSize({width,height:width===1260?820:650})
    for(const sel of ['dialog.resource','.media-layout','.media-layout .res-pane','.media-jobs']){
      const over=await page.locator(sel).evaluateAll(nodes=>nodes.filter(n=>!n.clientWidth||n.scrollWidth>n.clientWidth+1)
        .map(n=>[n.className,n.scrollWidth,n.clientWidth]))
      if(over.length)errors.push('overflow at '+width+' '+JSON.stringify(over))
    }
  }
  await prompt.fill('模拟未确认回执')
  await consent.check()
  await submit.click()
  await panel.getByText(/提交结果未知/).waitFor()
  await unapproved()
  await button('刷新工作台').click()
  const attempts=await calls('submit')
  assert.equal(attempts.length,2)
  assert.notEqual(attempts[1].request_id,id)
  assert.deepEqual(await calls('review_image'),[{action:'review_image',id}])
  assert.deepEqual(await page.evaluate(()=>window.unexpected),[])
  assert.deepEqual(errors,[])
  console.log('PASS image UI · model, changed prompt, single consent, duplicate prevention, preview, size, local review and uncertain receipt')
}finally{
  await browser.close()
}
