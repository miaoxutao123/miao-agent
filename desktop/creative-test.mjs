// Real React media + creative panel, isolated browser, synthetic rasters and in-memory IPC only.
import {chromium} from 'playwright-core'
import {build} from 'esbuild'
import assert from 'node:assert/strict'
import {fileURLToPath} from 'node:url'
import {join} from 'node:path'

const root=fileURLToPath(new URL('.',import.meta.url))
const bundle=await build({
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
  page.setDefaultTimeout(5000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  const origin='https://miao-creative.invalid/'
  await page.route('**/*',route=>{
    if(route.request().isNavigationRequest()&&route.request().url()===origin){
      return route.fulfill({contentType:'text/html',body:'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><main></main></html>'})
    }
    errors.push('unexpected network request')
    return route.abort()
  })
  await page.goto(origin)
  const ids=await page.evaluate(()=>{
    const canvas=document.createElement('canvas')
    canvas.width=canvas.height=240
    const ctx=canvas.getContext('2d')
    const images={}
    const assets=['深蓝圆形','暖色圆形','深蓝方块','不支持的 GIF','不支持的 WAV'].map((label,i)=>{
      const mime=['image/png','image/jpeg','image/png','image/gif','audio/wav'][i]
      const digest='abcde'[i].repeat(64)
      const id='media_'+digest
      if(i<3){
        ctx.fillStyle='#f9f0df';ctx.fillRect(0,0,240,240)
        ctx.fillStyle=i===1?'#dc703a':'#1a464a'
        if(i===2)ctx.fillRect(45,45,150,150)
        else{ctx.beginPath();ctx.arc(120,120,75,0,2*Math.PI);ctx.fill()}
        images[id]=canvas.toDataURL(mime)
      }
      return {id,label,sha256:digest,mime,size:512,preview:{width:240,height:240}}
    })
    const snap={
      assets,gpu:{available:false},image_budget:{used:1,limit:2,window_hours:24},
      adapters:[
        {id:'pattern.v1',label:'本机图案',available:true,vram_mib:0},
        {id:'qwen-art.v1',label:'本机风景',available:true,vram_mib:0},
        {id:'pie-image.v1',label:'云端图片',available:true,vram_mib:0,cloud:true,models:['gpt-image-2.6','grok-imagine-image-lite']}
      ],
      jobs:[{id:'c'.repeat(32),adapter:'pie-image.v1',model:'gpt-image-2.6',state:'completed',
        prompt:'在浅色纸上绘制一个橙色圆形',output:assets[0].id,progress:100}]
    }
    const s=window.lab={calls:[],errors:[],snap}
    const ok=data=>({status:200,data:structuredClone(data)})
    window.__TAURI_INTERNALS__={invoke:async(cmd,{path,body})=>{
      s.calls.push({cmd,path,body:structuredClone(body)})
      if(cmd==='agent'&&path==='variables/inspect')return ok({matches:[]})
      if(cmd==='agent'&&path==='media'){
        if(!body)return ok(snap)
        switch(body.action){
          case 'preview':return ok({id:body.id,mime:assets.find(x=>x.id===body.id).mime,data_url:images[body.id]})
          case 'prepare_variants':
            if(s.defer)await new Promise(resolve=>s.release=resolve)
            return ok({model:'qwen4',ids:body.ids,note:'保持圆形的色彩和数量，分别调整光照和材质。',
              variants:[{label:'纸张',prompt:'一枚橙色剪纸圆形。'},{label:'木刻',prompt:'居中的橙色圆形木刻版画。'}],
              remaining:snap.image_budget.limit==null?null:Math.max(0,snap.image_budget.limit-snap.image_budget.used)})
          case 'compare_images':
            if(s.defer)await new Promise(resolve=>s.release=resolve)
            if(body.goal==='拒绝比较')return {status:400,data:{error:'invalid_input'}}
            return ok(body.goal==='都不符合'?{model:'qwen4',choice:'none',note:'缺少目标图形。'}:
              {model:'qwen4',choice:'B',note:'B 的色彩符合目标。'})
          case 'refine_image':return ok({model:'qwen4',prompt:'米白纸面中央仅有一枚橙色圆形。',note:'强调色彩与数量。'})
          case 'image_limit':
            if(s.denyLimit)return {status:409,data:{error:'conflict'}}
            snap.image_budget.limit=body.limit
            return ok(snap)
          case 'submit':
            if(snap.image_budget.limit!==null&&snap.image_budget.used>=snap.image_budget.limit)
              s.errors.push('over-limit request')
            snap.image_budget.used++
            snap.jobs.unshift({id:body.request_id,adapter:body.adapter,prompt:body.prompt,state:'unknown',progress:0,
              error:'provider_unconfirmed',model:body.model})
            return ok({...snap,submitted_id:body.request_id})
        }
      }
      s.errors.push([cmd,path,body?.action])
      throw Error('unexpected IPC')
    }}
    return assets.map(x=>x.id)
  })
  for(const f of bundle.outputFiles){
    if(f.path.endsWith('.css'))await page.addStyleTag({content:f.text})
    else await page.addScriptTag({content:f.text})
  }
  const panel=page.getByRole('dialog',{name:'工作台'})
  const btn=name=>panel.getByRole('button',{name,exact:true})
  const field=(role,name)=>panel.getByRole(role,{name,exact:true})
  const details=panel.locator('.creative-panel')
  const calls=action=>page.evaluate(a=>lab.calls.filter(r=>r.path==='media'&&r.body?.action===a).map(r=>r.body),action)
  const check=panel.getByRole('checkbox',{name:/pie-xian/})
  const submit=btn('开始生成'),compare=btn('比较两张图'),refine=btn('建议新提示词')
  const goal=field('textbox','创作目标'),prompt=field('textbox','画面描述')
  const other=field('combobox','候选 B'),budget=panel.getByLabel('项目出图次数上限',{exact:true})
  const limit=btn('保存次数上限')
  const source=name=>panel.locator('.media-files button').filter({hasText:name})
  const widths=async state=>{
    for(const width of [640,760,1000,1260]){
      await page.setViewportSize({width,height:width===1260?820:655})
      for(const selector of ['dialog.resource','.media-layout','.creative-panel','.media-controls']){
        const good=await page.locator(selector).evaluate(n=>n.clientWidth>0&&n.scrollWidth<=n.clientWidth+1)
        if(!good)errors.push('overflow '+selector+' '+width+' '+state)
      }
      if(process.env.MIAO_CREATIVE_SHOTS&&[640,1260].includes(width)){
        await compare.scrollIntoViewIfNeeded()
        await page.screenshot({path:join(process.env.MIAO_CREATIVE_SHOTS,'creative-'+state+'-'+width+'.png')})
      }
    }
  }
  const cap=(used,n)=>details.locator('summary').filter({hasText:'近 24 小时 '+used+' / '+n})
  await cap(1,2).click()
  await details.getByText('本机改写与图片比选',{exact:true}).click()
  assert.equal(await budget.inputValue(),'2')
  const variants=btn('双方案')
  assert(await variants.isDisabled())
  assert(await compare.isDisabled())
  assert(await refine.isDisabled())
  assert.deepEqual(await other.locator('option').evaluateAll(list=>list.map(o=>o.value)),[ids[1],ids[2]])
  await btn('使用原始要求').click()
  assert.equal(await goal.inputValue(),'在浅色纸上绘制一个橙色圆形')
  await compare.click()
  await details.getByText('建议选用 B').waitFor()
  assert.deepEqual(await calls('compare_images'),[{action:'compare_images',ids:ids.slice(0,2),goal:'在浅色纸上绘制一个橙色圆形'}])
  await widths('pair')
  await other.selectOption(ids[2])
  await details.getByText('建议选用 B').waitFor({state:'hidden'})
  await goal.fill('都不符合')
  await compare.click()
  await details.getByText('暂无合适候选').waitFor()
  await goal.fill('拒绝比较')
  await compare.click()
  await details.getByText(/无法完成本机分析/).waitFor()
  assert.equal((await calls('compare_images')).length,3)
  await goal.fill('待核对')
  await page.evaluate(()=>lab.defer=true)
  await compare.click()
  await page.waitForFunction(()=>!!lab.release)
  assert(await compare.isDisabled())
  await source('暖色圆形').click()
  await page.evaluate(()=>{lab.defer=false;lab.release()})
  await details.getByText('正在处理…').waitFor({state:'hidden'})
  assert.equal(await details.getByText('建议选用 B').count(),0)
  assert.equal(await btn('使用原始要求').count(),0)
  assert.equal((await calls('submit')).length,0)
  console.log('PASS candidate filters, pair order, local-only analysis, none, error and stale response')

  await source('深蓝圆形').click()
  await field('combobox','生成方式').selectOption('pie-image.v1')
  await prompt.fill('旧描述')
  await check.check()
  assert(await submit.isEnabled())
  await goal.fill('   只保留一个圆   ')
  await refine.click()
  await btn('填入画面描述').waitFor()
  assert.deepEqual(await calls('refine_image'),[{action:'refine_image',ids:[ids[0]],goal:'只保留一个圆'}])
  await btn('填入画面描述').click()
  assert.equal(await prompt.inputValue(),'米白纸面中央仅有一枚橙色圆形。')
  assert(!await check.isChecked())
  assert(await submit.isDisabled())
  assert.equal((await calls('submit')).length,0)
  await widths('proposal')
  console.log('PASS explicit adoption clears cloud consent without dispatch')

  await check.check()
  await variants.click()
  await btn('采用方案 2').waitFor()
  assert.deepEqual(await calls('prepare_variants'),[{action:'prepare_variants',ids:[ids[0]],goal:'只保留一个圆'}])
  await panel.getByText('近 24 小时还可提交 1 次云端出图').waitFor()
  await widths('variants')
  await btn('采用方案 1').click()
  assert.equal(await prompt.inputValue(),'一枚橙色剪纸圆形。')
  assert(!await check.isChecked())
  await check.check()
  await btn('采用方案 2').click()
  assert.equal(await prompt.inputValue(),'居中的橙色圆形木刻版画。')
  assert(!await check.isChecked())
  assert(await submit.isDisabled())
  assert.equal((await calls('submit')).length,0)
  await goal.fill('另一方案')
  assert.equal(await btn('采用方案 1').count(),0)
  await page.evaluate(()=>{lab.defer=true;lab.release=null})
  await variants.click()
  await page.waitForFunction(()=>!!lab.release)
  await source('暖色圆形').click()
  await page.evaluate(()=>{lab.defer=false;lab.release()})
  await details.getByText('正在处理…').waitFor({state:'hidden'})
  assert.equal(await btn('采用方案 2').count(),0)
  await source('深蓝圆形').click()
  await variants.click()
  await btn('采用方案 2').waitFor()
  console.log('PASS paired local drafts, independent adoption, consent reset and stale reply')

  // An unfinished exponent in a number input has an empty value even when
  // the field visibly contains "1e". It must never release the project limit.
  await budget.fill('')
  await budget.pressSequentially('1e')
  assert(await limit.isDisabled(),'incomplete numeric entry cannot remove the cloud cap')
  for(const invalid of ['-1','0.2','10001']){
    await budget.fill(invalid)
    assert(await limit.isDisabled())
  }
  assert.equal((await calls('image_limit')).length,0)
  await budget.fill('0')
  await check.check()
  await limit.click()
  await cap(1,0).waitFor()
  assert(!await check.isChecked())
  await check.check()
  assert(await submit.isDisabled())
  await panel.getByText(/已达到本项目近 24 小时/).waitFor()
  await panel.getByText('近 24 小时还可提交 0 次云端出图').waitFor()
  await btn('采用方案 1').click()
  assert.equal(await prompt.inputValue(),'一枚橙色剪纸圆形。')
  assert(!await check.isChecked())
  assert(await submit.isDisabled())
  await prompt.fill('米白纸面中央仅有一枚橙色圆形。')
  await field('combobox','生成方式').selectOption('pattern.v1')
  assert(await submit.isEnabled())
  await field('combobox','生成方式').selectOption('pie-image.v1')
  await budget.fill('2')
  await page.evaluate(()=>lab.denyLimit=true)
  await limit.click()
  await details.getByText(/未更新，请刷新后核对/).waitFor()
  assert.equal(await cap(1,0).count(),1)
  await page.evaluate(()=>lab.denyLimit=false)
  await limit.click()
  await cap(1,2).waitFor()
  assert(await submit.isDisabled())
  await check.check()
  await submit.click()
  await cap(2,2).waitFor()
  await prompt.fill('再生成一份')
  await check.check()
  assert(await submit.isDisabled())
  const orders=await calls('submit')
  assert.equal(orders.length,1)
  assert.equal(orders[0].prompt,'米白纸面中央仅有一枚橙色圆形。')
  assert.equal(orders[0].allow_cloud,true)
  assert.match(orders[0].request_id,/^[0-9a-f]{32}$/)
  await budget.fill('')
  await limit.click()
  const release=btn('确认解除上限')
  await release.waitFor()
  assert.equal((await calls('image_limit')).length,3)
  await budget.fill('3')
  await release.waitFor({state:'hidden'})
  await budget.fill('')
  await limit.click()
  await release.waitFor()
  assert.equal((await calls('image_limit')).length,3)
  await release.click()
  await cap(2,'不限').waitFor()
  assert(await limit.isDisabled())
  assert.deepEqual((await calls('image_limit')).map(c=>c.limit),[0,2,2,null])
  assert.equal((await calls('submit')).length,1)
  assert(await submit.isDisabled())
  assert.deepEqual(await page.evaluate(()=>lab.errors),[])
  assert.deepEqual(errors,[])
  console.log('PASS limits, failed save, local generation, unknown receipts, no replay, consent and 640/760/1000/1260 widths')
}finally{await browser.close()}
