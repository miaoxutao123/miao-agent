// Offline React + synthetic IPC. Only the disposable headless page can receive data.
import assert from 'node:assert/strict'
import {createHash} from 'node:crypto'
import {fileURLToPath} from 'node:url'
import {join} from 'node:path'
import {build} from 'esbuild'
import {chromium} from 'playwright-core'

const root=fileURLToPath(new URL('.',import.meta.url))
const bundle=await build({
  absWorkingDir:root,stdin:{resolveDir:root,loader:'tsx',contents:`
    import './src/style.css'
    import './src/studio.css'
    import './src/workbench.css'
    import {Workspaces} from './src/workspaces'
    import {createRoot} from 'react-dom/client'
    createRoot(document.querySelector('main')).render(<Workspaces initial="workflows" close={()=>{}}/>)
  `},
  bundle:true,write:false,jsx:'automatic',outfile:'fixture.js',define:{'process.env.NODE_ENV':'"production"'}
})
const browser=await chromium.launch({channel:'msedge',headless:true})
try{
  const page=await browser.newPage({viewport:{width:1250,height:820},offline:true,serviceWorkers:'block'})
  page.setDefaultTimeout(7000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  const origin='https://miao-flow.invalid/'
  await page.route('**/*',route=>{
    if(route.request().isNavigationRequest()&&route.request().url()===origin)
      return route.fulfill({contentType:'text/html',body:'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><main></main></html>'})
    errors.push('unexpected network request')
    return route.abort()
  })
  await page.goto(origin)
  const bytes=Buffer.from('合成内容')
  await page.evaluate(file=>{
    const s=window.fixture={calls:[],errors:[],snapshot:{runs:[],capabilities:['data','browser','visio'],team:false}}
    const ok=data=>({status:200,data:structuredClone(data)})
    window.__TAURI_INTERNALS__={invoke:async(cmd,{path,body})=>{
      if(cmd!=='agent'||path!=='workflows'||!body?.action){
        s.errors.push('unexpected IPC');throw Error()
      }
      const {action,id}=body
      s.calls.push(structuredClone(body))
      if(action==='list')return ok(s.snapshot)
      if(action==='start'){
        if(s.defer)await new Promise(resolve=>s.release=resolve)
        const run={...body,id:'demo-'+s.snapshot.runs.length,created:1700000000,status:'running',steps:[],files:[],input_names:Object.keys(body.inputs),
          plan:['检查数据','撰写报告'],active:'read'}
        s.snapshot.runs.unshift(run)
        return ok(run)
      }
      const run=s.snapshot.runs.find(r=>r.id===id)
      if(run){
        if(action==='get')return ok(run)
        if(action==='stop'){if(!s.pendingStop)run.status='stopped';return ok(run)}
        if(action==='resume'){run.status='running';return ok(run)}
        if(action==='download'&&body.name==='结果.md')
          return ok({name:body.name,data_base64:s.tamper?btoa('x'.repeat(atob(file).length)):file})
      }
      s.errors.push(body)
      throw Error()
    }}
  },bytes.toString('base64'))
  for(const f of bundle.outputFiles){
    if(f.path.endsWith('.css'))await page.addStyleTag({content:f.text})
    else await page.addScriptTag({content:f.text})
  }
  const panel=page.getByRole('dialog',{name:'工作台'})
  const btn=name=>panel.getByRole('button',{name,exact:true})
  const field=name=>panel.getByLabel(name,{exact:true})
  const calls=()=>page.evaluate(()=>fixture.calls.filter(c=>!['list','get'].includes(c.action)))
  const refresh=()=>btn('刷新工作台').click()
  await panel.getByText('新建任务',{exact:true}).waitFor()
  assert.equal(await field('执行模式').inputValue(),'local')
  assert.equal(await field('执行模式').locator('option[value=team]').isDisabled(),true)
  assert.equal(await panel.locator('.flow-apps input:checked').count(),0)
  assert.equal(await panel.locator('.flow-apps input:disabled').count(),1)
  assert.equal(await btn('开始本机任务').isDisabled(),true)
  await field('任务目标').fill('合成计算')
  await field('步数上限').fill('25')
  assert.equal(await btn('开始本机任务').isDisabled(),true)
  await field('步数上限').fill('4')
  await page.evaluate(()=>fixture.defer=true)
  await btn('开始本机任务').click()
  await page.waitForFunction(()=>!!fixture.release)
  assert.equal(await btn('开始本机任务').isDisabled(),true)
  await page.evaluate(()=>{fixture.defer=false;fixture.release()})
  await btn('停止任务').waitFor()
  assert.deepEqual(await calls(),[{action:'start',goal:'合成计算',mode:'local',apps:[],limit:4,allow_cloud:false,inputs:{}}])
  await page.evaluate(()=>fixture.pendingStop=true)
  await btn('停止任务').click()
  await btn('正在停止').waitFor()
  assert.equal(await btn('正在停止').isDisabled(),true)
  await page.evaluate(()=>{fixture.pendingStop=false;fixture.snapshot.runs[0].status='stopped'})
  await refresh()
  await btn('恢复任务').click()
  await btn('确认授权并恢复').click()
  await btn('停止任务').waitFor()
  assert.deepEqual((await calls()).slice(1),[{action:'stop',id:'demo-0'},{action:'resume',id:'demo-0',allow_cloud:false}])
  await page.evaluate(()=>{fixture.snapshot.team=true;fixture.snapshot.runs[0].status='completed'})
  await refresh()
  await field('执行模式').selectOption('team')
  await field('任务目标').fill('撰写合成报告')
  await field('浏览器').check()
  await panel.locator('#flow-input').setInputFiles({name:'列表.csv',mimeType:'text/csv',buffer:Buffer.from('id\n1')})
  await field('材料名 1').waitFor()
  assert.equal(await field('材料正文 1').inputValue(),'id\n1')
  await btn('粘贴文本').click()
  await field('材料名 2').fill('../bad.md')
  assert.equal(await btn('核对外发范围').isDisabled(),true)
  await field('材料名 2').fill('列表.CSV')
  assert.equal(await btn('核对外发范围').isDisabled(),true)
  await field('材料名 2').fill('说明.md')
  await field('材料正文 2').fill('测试')
  await btn('核对外发范围').click()
  await panel.getByText(/Kimi 和 OpenAI/).waitFor()
  await field('材料正文 2').fill('合成示例')
  assert.equal(await btn('仅本次允许外发并开始').count(),0)
  await btn('核对外发范围').click()
  await btn('取消').click()
  assert.equal((await calls()).length,3)
  await btn('核对外发范围').click()
  await btn('仅本次允许外发并开始').click()
  await btn('停止任务').waitFor()
  assert.equal(await field('执行模式').inputValue(),'local')
  assert.equal(await panel.locator('.flow-apps input:checked').count(),0)
  assert.deepEqual((await calls()).at(-1),{action:'start',goal:'撰写合成报告',mode:'team',apps:['browser'],
    limit:4,allow_cloud:true,inputs:{'列表.csv':'id\n1','说明.md':'合成示例'}})
  await btn('停止任务').click()
  await panel.getByText(/输入材料 · 列表.csv、说明.md/).waitFor()
  await btn('恢复任务').click()
  await btn('取消').click()
  assert.equal((await calls()).length,5)
  await btn('恢复任务').click()
  await btn('仅本次允许外发并恢复').click()
  await btn('停止任务').waitFor()
  assert.deepEqual((await calls()).at(-1),{action:'resume',id:'demo-1',allow_cloud:true})
  await page.evaluate(file=>{
    Object.assign(fixture.snapshot.runs[0],{status:'completed',summary:'合成报告已就绪',reviews:[{model:'demo',issues:[]}],steps:[
      {tool:'read',status:'failed',model:'demo',error_code:'not_found'},
      {tool:'write_text',status:'ok',model:'demo',artifact:file.name},
      {tool:'read',status:'verified',model:'demo',artifact:file.name,note:'<img onerror="throw 1">',ms:180}
    ],files:[file]})
  },{name:'结果.md',bytes:bytes.length,verified:true,sha256:createHash('sha256').update(bytes).digest('hex')})
  await btn('下载 结果.md').waitFor()
  await panel.getByText('1 / 1 已核验').waitFor()
  await panel.getByText('团队复核 · 1 条').click()
  await panel.getByText(/未提出问题/).waitFor()
  await panel.getByText('团队复核 · 1 条').click()
  assert.equal(await panel.locator('.flow-events img').count(),0)
  assert.equal(await panel.locator('.flow-events li').count(),3)
  await page.evaluate(()=>fixture.tamper=true)
  await btn('下载 结果.md').click()
  await panel.getByText(/文件下载失败或摘要不符/).waitFor()
  await page.evaluate(()=>fixture.tamper=false)
  const [file]=await Promise.all([page.waitForEvent('download'),btn('下载 结果.md').click()])
  assert.equal(file.suggestedFilename(),'结果.md')
  const saved=[]
  for await(const chunk of await file.createReadStream())saved.push(chunk)
  assert.deepEqual(Buffer.concat(saved),bytes)
  if(process.env.MIAO_FLOW_SHOTS)await page.screenshot({path:join(process.env.MIAO_FLOW_SHOTS,'flow-preview.png')})
  for(const width of [1250,900,640]){
    await page.setViewportSize({width,height:width===640?480:820})
    assert.deepEqual(await panel.locator('.flows, .flows .res-pane').evaluateAll(items=>items.map(el=>el.scrollWidth-el.clientWidth)),[0,0,0])
  }
  await field('选择跨应用任务').selectOption('demo-0')
  await panel.getByText('合成计算',{exact:true}).waitFor()
  assert.deepEqual(await page.evaluate(()=>fixture.errors),[])
  assert.deepEqual(errors,[])
  console.log('跨应用工作台 · 模拟 IPC 通过 · 本机与团队、材料和授权、停止与恢复、核验与下载、窄屏')
}finally{await browser.close()}
