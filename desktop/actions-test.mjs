// Offline UI tests with a private IPC stub. No physical window, keyboard or screenshot calls.
import {build} from 'esbuild'
import {chromium} from 'playwright-core'
import assert from 'node:assert/strict'
import {fileURLToPath} from 'node:url'
import {join} from 'node:path'

const root=fileURLToPath(new URL('.',import.meta.url))
const out=await build({
  absWorkingDir:root,stdin:{resolveDir:root,loader:'tsx',contents:`
    import './src/style.css'
    import './src/studio.css'
    import {Workspaces} from './src/workspaces'
    import {createRoot} from 'react-dom/client'
    createRoot(document.querySelector('main')).render(<Workspaces initial="perception" close={()=>{}}/>)
  `},
  bundle:true,write:false,jsx:'automatic',outfile:'fixture.js',define:{'process.env.NODE_ENV':'"production"'}
})
const browser=await chromium.launch({channel:'msedge',headless:true})
try{
  const page=await browser.newPage({viewport:{width:1260,height:820}})
  page.setDefaultTimeout(4000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',route=>{errors.push('network access');return route.abort()})
  await page.setContent('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><main></main></html>')
  await page.evaluate(()=>{
    window.events=[]
    window.hold=''
    let sequence=0
    const controls=[
      ['沿岸观测站','复选框','off','check'],
      ['河道水位','复选框','off','check'],
      ['地形图','单选按钮','unselected','select'],
      ['缺测站点','复选框','on','uncheck'],
      ['观测记录','树节点','collapsed','expand'],
      ['历史资料','树节点','expanded','collapse'],
      ['仅供预览','按钮',null,null],
      ['未启用','复选框','off','check']
    ].map(([name,role,state,action],i)=>({id:i+1,name,role,state,action,enabled:i!==7,
        rect:[130*(i%3)+16,30+Math.floor(i/3)*100,108,34],parent:null}))
    window.want=[{id:1,action:'check'},{id:2,action:'check'},{id:3,action:'select'}]
    window.__TAURI_INTERNALS__={invoke:async(cmd,body)=>{
      window.events.push({cmd,body})
      if(cmd==='perceive_window'){
        sequence++
        const fields=[{id:10,name:'Part number',role:'输入框',state:'empty',action:'fill',enabled:true,rect:[25,34,240,45],parent:null},
          {id:11,name:'Preview',role:'按钮',state:'ready',action:'preview',enabled:true,rect:[25,105,115,45],parent:null}]
        return {ticket:'ticket-'+sequence,controls:window.form?fields:controls,width:420,height:315,dpi:96,elapsed_ms:57,
          preview:body.pixels?'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=':null}
      }
      if(cmd==='stop_perception')return null
      if(cmd==='agent'){
        if(body.path==='media')return {status:200,data:{adapters:[],jobs:[],assets:[]}}
        if(body.path!=='desktop/plan')throw Error('unexpected owner path')
        if(window.hold==='plan')return new Promise(resolve=>{window.finish=()=>resolve({status:200,data:{steps:window.want}})})
        return {status:200,data:{reason:'proposed',steps:window.want}}
      }
      if(cmd!=='execute_desktop')throw Error('unexpected desktop call')
      const make=status=>({status,note:'模拟执行回执',results:body.steps.slice(0,status==='stopped'?1:status==='completed'?body.steps.length:0)
        .map(s=>({...s,state:'verified',after:s.action==='check'?'on':'selected'}))})
      if(window.hold==='execute')return new Promise(resolve=>{window.finish=status=>resolve(make(status))})
      if(window.hold==='failure')throw Error('lost reply')
      if(window.hold==='fresh'){
        const results=body.steps.map(s=>({id:s.id,action:s.action,state:'verified',after:s.action==='fill'?'filled':'visible'}))
        return {status:'completed',results,refreshed:{ticket:'fresh-'+sequence,width:420,height:315,dpi:96,
          controls:[{name:'Show guides',role:'复选框',state:'off',action:'check',rect:[24,181,240,24],parent:null,id:26,enabled:true}]}}
      }
      return make(window.hold||'completed')
    }}
  })
  for(const part of out.outputFiles){
    if(part.path.endsWith('.css'))await page.addStyleTag({content:part.text})
    else await page.addScriptTag({content:part.text})
  }
  const btn=name=>page.getByRole('button',{name,exact:true})
  const click=name=>btn(name).click()
  const pick=name=>page.locator('.sense-side .res-entry').filter({hasText:name}).click()
  const calls=cmd=>page.evaluate(cmd=>window.events.filter(e=>e.cmd===cmd).map(e=>e.body),cmd)
  const waitText=async value=>page.locator('.d8').getByText(value).first().waitFor()
  const plan=async()=>{
    await page.getByLabel('操作目标').fill('勾选沿岸观测站和河道水位，选择地形图。')
    await click('本机规划')
  }
  const mode=value=>page.evaluate(value=>window.hold=value,value)
  const next=async()=>{
    await click(await btn('继续到下一窗口').count()?'继续到下一窗口':'重新选择窗口')
    await page.locator('.d8-goal').waitFor()
  }
  const noReplay=async()=>{
    assert.equal(await btn('核对并执行').count(),0)
    assert.equal(await page.getByLabel('操作目标').count(),0)
    assert.equal(await page.locator('.d8-step [aria-label^="移除"]').count(),0)
  }
  await page.locator('.sense-guide').waitFor()
  await page.getByRole('checkbox').check()
  await click('选择窗口')
  await page.locator('.d8-goal').waitFor()
  assert.equal((await calls('agent')).length,0)
  await pick('未启用')
  assert.equal(await page.locator('.d8-add').count(),0)
  await pick('仅供预览')
  assert.equal(await page.locator('.d8-add').count(),0)
  await plan()
  await btn('核对并执行').waitFor()
  const proposal=(await calls('agent'))[0]
  assert.equal(proposal.path,'desktop/plan')
  assert.equal(proposal.body.action,'plan')
  assert.equal(proposal.body.controls.length,6)
  for(const c of proposal.body.controls)assert.deepEqual(Object.keys(c).sort(),['action','id','name','role','state'])
  assert(!JSON.stringify(proposal).match(/data:image|ticket-|仅供预览|未启用/))
  assert.deepEqual(await calls('execute_desktop'),[])
  await click('上移第 2 步')
  await click('移除第 3 步')
  await pick('观测记录')
  await click('展开「观测记录」')
  assert.equal(await page.locator('.d8-step').count(),3)
  for(const width of [1260,760,640]){
    await page.setViewportSize({width,height:760})
    for(const sel of ['dialog.resource','.sense-layout','.sense-side','.sense-output','.d8'])
      assert(await page.locator(sel).evaluate(n=>n.scrollWidth<=n.clientWidth+1),sel+' overflow at '+width)
    if(process.argv.includes('--shots'))await page.screenshot({path:join(root,'../.runtime/b8-actions-'+width+'.png')})
  }
  await page.setViewportSize({width:1260,height:820})
  await mode('execute')
  await btn('核对并执行').evaluate(b=>{b.click();b.click()})
  await btn('停止操作 · Ctrl + Alt + F9').waitFor()
  assert.deepEqual(await calls('execute_desktop'),[{ticket:'ticket-1',steps:[{id:2,action:'check'},{id:1,action:'check'},{id:5,action:'expand'}]}])
  assert(await btn('重新选择窗口').isDisabled())
  await click('停止操作 · Ctrl + Alt + F9')
  await page.evaluate(()=>window.finish('stopped'))
  await waitText(/已停止.*1\/3/)
  await noReplay()
  for(const [result,label] of [['cancelled',/已取消/],['stale',/有变化/],['uncertain',/未确认/],['completed',/操作结束/],['failure',/不会自动重试/]]){
    await next()
    await mode(result)
    await pick('地形图')
    await click('选中「地形图」')
    await click('核对并执行')
    await waitText(label)
    await noReplay()
  }
  assert.equal(new Set((await calls('execute_desktop')).map(c=>c.ticket)).size,6)
  await next()
  await mode('plan')
  await plan()
  await btn('规划中…').waitFor()
  await click('清除')
  await page.evaluate(()=>window.finish())
  await page.locator('.sense-guide').waitFor()
  assert.equal(await page.locator('.d8').count(),0)
  await click('选择窗口')
  await mode('execute')
  await plan()
  await click('核对并执行')
  await btn('停止操作 · Ctrl + Alt + F9').waitFor()
  const stopCount=(await calls('stop_perception')).length
  await click('媒体工作台')
  await page.evaluate(()=>window.finish('completed'))
  await click('桌面感知')
  await page.locator('.sense-guide').waitFor()
  assert.equal((await calls('stop_perception')).length,stopCount+1)
  assert.equal(await page.locator('.d8').count(),0)
  await mode('')
  await click('选择窗口')
  await page.evaluate(()=>window.want=[{id:7,action:'check'}])
  await plan()
  await waitText(/未生成计划/)
  assert.equal(await btn('核对并执行').count(),0)
  assert.equal((await calls('execute_desktop')).length,7)
  await click('清除')
  await page.evaluate(()=>{
    window.form=true
    window.want=[{id:10,action:'fill',value:'invalid model text'},{id:11,action:'preview'}]
  })
  await click('选择窗口')
  await pick('Preview')
  assert(await btn('点击预览「Preview」').isDisabled())
  await pick('Part number')
  await click('填写「Part number」')
  const field=page.getByLabel('填写内容 Part number')
  await field.fill('TEMPORARY')
  await pick('Preview')
  await click('点击预览「Preview」')
  await click('上移第 2 步')
  assert(await btn('核对并执行').isDisabled())
  await page.getByLabel('操作目标').fill('填写零件编号，然后预览')
  await click('本机规划')
  await field.waitFor()
  assert.equal(await field.inputValue(),'')
  assert(!JSON.stringify(await calls('agent')).includes('TEMPORARY'))
  for(const invalid of ['','sk-test','https://invalid/','ABC ', 'one@two']){
    await field.fill(invalid)
    assert(await btn('核对并执行').isDisabled())
  }
  const value='PANEL-120x80-P90x50-T4'
  await field.fill(value)
  assert(await btn('核对并执行').isEnabled())
  for(const width of [1260,760,640]){
    await page.setViewportSize({width,height:820})
    await page.locator('.sense-side').evaluate(el=>el.scrollTop=0)
    await page.locator('.sense-output').evaluate(el=>el.scrollTop=0)
    for(const sel of ['dialog.resource','.sense-layout','.sense-side','.sense-output','.d8']){
      assert(await page.locator(sel).evaluate(n=>n.scrollWidth<=n.clientWidth+1),sel+' overflow at '+width)
    }
    if(process.argv.includes('--shots'))await page.screenshot({path:join(root,'../.runtime/b9-actions-'+width+'.png')})
  }
  await mode('fresh')
  await click('核对并执行')
  await waitText(/操作结束.*2\/2/)
  assert(!JSON.stringify(await calls('agent')).includes(value))
  assert.deepEqual((await calls('execute_desktop')).at(-1).steps,[{id:10,action:'fill',value},{id:11,action:'preview'}])
  assert.equal(await field.count(),0)
  await click('采用最新快照')
  await pick('Show guides')
  assert.equal(await btn('核对并执行').count(),0)
  assert.equal(await page.getByLabel('操作目标').inputValue(),'')
  assert.equal((await calls('execute_desktop')).length,8)
  await click('勾选「Show guides」')
  await mode('uncertain')
  await click('核对并执行')
  await waitText(/未确认/)
  assert.match((await calls('execute_desktop')).at(-1).ticket,/^fresh-/)
  const beforeSwitch=(await calls('stop_perception')).length
  await click('继续到下一窗口')
  await page.getByLabel('操作目标').waitFor()
  assert.equal((await calls('stop_perception')).length,beforeSwitch+1)
  assert.equal(await page.locator('.d9-progress').count(),1)
  assert(!(await page.locator('.sense-layout').innerText()).includes('Show guides'))
  assert(!(await page.locator('.sense-layout').innerText()).includes(value))
  assert.equal((await calls('execute_desktop')).length,9)
  await click('清除')
  assert.equal(await page.locator('.d9-progress').count(),0)
  assert.deepEqual(errors,[])
  console.log('PASS desktop actions UI · scoped proposal, edit, manual, denied, stop, stale, unknown, late, no replay, explicit input, preview, reobserve and window handoff')
}finally{
  await browser.close()
}
