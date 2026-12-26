// Synthetic IPC only. Never log credentials or contact a service.
import {chromium} from 'playwright-core'
import {fileURLToPath,pathToFileURL} from 'node:url'
import {resolve} from 'node:path'
import {mkdir} from 'node:fs/promises'
import assert from 'node:assert/strict'
const root=fileURLToPath(new URL('.',import.meta.url))
const output=resolve(root,'../.runtime/gateway-ui')
await mkdir(output,{recursive:true})
const fake='example-token-for-ui-check'
const browser=await chromium.launch({channel:'msedge',headless:true})
const page=await browser.newPage({viewport:{width:1250,height:855},colorScheme:'light'})
const errors=[]
page.setDefaultTimeout(4200)
page.on('pageerror',()=>errors.push('unexpected client exception'))
page.on('console',m=>{if(m.text().includes(fake))errors.push('console leak')})
await page.route(/^https?:/,route=>{errors.push('unexpected network');return route.abort()})
await page.addInitScript(token=>{
  let profiles=[],active=''
  window.calls=[]
  window.leaked=false
  window.restarts=0
  window.menuLoads=0
  window.__TAURI_INTERNALS__={invoke:async(command,{path,body,request}={})=>{
    if(command==='extensions_setup'&&request?.kind==='page'&&request.action==='list'){
      window.menuLoads++
      return {ok:true,pages:[{id:'notes',title:'工具笔记',enabled:true},{id:'old',title:'停用页面',enabled:false}]}
    }
    if(command==='gateway_relaunch'){
      window.restarts++
      if(window.restarts===1)throw '仍有活动任务，暂不能重启。'
      return
    }
    if(command==='agent'){
      if(JSON.stringify({path,body}).includes(token))window.leaked=true
      const workspace={project:'demo',demo:true,demo_reason:'explicit',workspace:'E:/Projects/CoastalLab',tools:5,skills:2}
      return {status:200,data:path==='workspace'?workspace:path==='activity'?{runs:[],local_jobs:[]}:path==='models'?{}:[]}
    }
    if(command!=='gateway_setup')throw Error('unexpected IPC')
    const {action,profile,alias}=request
    const {api_key,...fields}=profile||{}
    if(JSON.stringify({...request,profile:fields}).includes(token))window.leaked=true
    window.calls.push({action,alias,fields,models:request.models,key:api_key===token?'sample':api_key===''?'clear':api_key===undefined?'omitted':'other'})
    const added=[]
    if(action==='add_models'||action==='save'){
      const old=profiles.find(r=>r.alias===fields.alias)
      if(action==='save')profiles=profiles.filter(r=>r!==old)
      for(const model of request.models||[fields.model]){
        const name=action==='save'?fields.alias:'service-'+(profiles.length+1)
        profiles.push({...fields,alias:name,model,has_key:api_key===undefined?!!old?.has_key:!!api_key})
        added.push(name)
      }
      if(request.activate)active=added[0]
    }
    if(action==='delete'){profiles=profiles.filter(r=>r.alias!==alias);if(active===alias)active=''}
    if(action==='activate')active=alias
    if(action==='disable')active=''
    if(action==='test'&&fields.model==='missing')return {ok:false,message:'模型不存在。'}
    return {ok:true,profiles,active,active_session:'',can_relaunch:true,added,
      protocol:action==='models'?'openai_chat':undefined,
      models:action==='models'?['example-small','example-medium','writer-fast','writer-max','vision-demo']:undefined}
  }}
},fake)
const dialog=page.getByRole('dialog',{name:'模型与 API'})
const button=(name,parent=dialog)=>parent.getByRole('button',{name,exact:true})
const click=(name,parent)=>button(name,parent).click()
const field=name=>dialog.getByLabel(name,{exact:true})
const shot=name=>page.screenshot({path:resolve(output,name+'.png'),animations:'disabled'})
const last=()=>page.evaluate(()=>window.calls.at(-1))
const overflow=async width=>{
  assert(await dialog.evaluate(d=>[d,d.querySelector('.gw-layout'),d.querySelector('.gw-form'),d.querySelector('.gw-choices')].every(e=>e.scrollWidth<=e.clientWidth+1)),'gateway overflow at '+width)
}
try{
  await page.goto(pathToFileURL(resolve(root,'dist/index.html')).href)
  await button('工具笔记',page).waitFor()
  assert.equal(await button('停用页面',page).count(),0)
  await click('更多工具',page)
  await button('扩展',page).waitFor()
  await click('更多工具',page)
  await click('模型与 API',page.getByRole('region',{name:'快速上手'}))
  await field('API Base').waitFor()
  for(const name of ['API Base','代理地址','API Key','模型名称'])assert.equal(await field(name).inputValue(),'')
  assert.equal(await field('协议').inputValue(),'auto')
  assert.equal(await field('API Key').getAttribute('type'),'password')
  assert.equal(await field('协议').locator('option').count(),7)
  await shot('new')
  await field('API Base').fill('https://example.invalid/v1')
  await field('代理地址').fill('http://127.0.0.1:10808')
  await field('API Key').fill(fake)
  await click('拉取模型列表')
  await field('example-medium').waitFor()
  assert.equal((await last()).key,'sample')
  assert.equal(await field('协议').inputValue(),'openai_chat')
  await field('模型名称').fill('writer')
  assert.equal(await field('example-medium').count(),0)
  await click('全选匹配项')
  await field('example-small').check()
  await shot('selection')
  await click('测试连接')
  assert.equal((await last()).action,'test')
  assert.equal((await last()).fields.model,'writer-fast')
  await click('添加 3 个模型')
  await button('取消默认').waitFor()
  assert.equal((await last()).key,'sample')
  assert.equal((await last()).action,'add_models')
  assert.deepEqual((await last()).models,['writer-fast','writer-max','example-small'])
  assert.equal(await field('API Key').inputValue(),'')
  await shot('saved')
  await click('测试连接')
  assert.equal((await last()).key,'omitted')
  await click('继续添加')
  await field('模型名称').fill('manual-id')
  await click('添加模型')
  assert.equal((await last()).key,'omitted')
  assert.equal((await last()).fields.alias,'service-1')
  assert.deepEqual((await last()).models,['manual-id'])
  await click('设为默认')
  assert.equal((await last()).action,'activate')
  await field('代理地址').fill('http://127.0.0.1:10809')
  const count=await page.evaluate(()=>window.calls.length)
  await click('拉取模型列表')
  await dialog.getByRole('alert').waitFor()
  assert.equal(await page.evaluate(()=>window.calls.length),count)
  await field('代理地址').fill('http://127.0.0.1:10808')
  await field('API Base').fill('https://another.invalid/v1')
  await click('测试连接')
  await dialog.getByRole('alert').waitFor()
  assert.equal(await page.evaluate(()=>window.calls.length),count)
  await field('清除原密钥').check()
  await click('保存配置')
  assert.equal((await last()).key,'clear')
  await click('取消默认')
  assert.equal((await last()).action,'disable')
  await click('删除配置')
  await click('取消')
  assert.equal((await last()).action,'disable')
  await click('删除配置')
  await click('确认删除')
  assert.equal((await last()).action,'delete')
  await click('新建连接')
  await field('API Base').fill('https://example.invalid/v1')
  await field('协议').selectOption('custom')
  await dialog.getByText('高级设置',{exact:true}).click()
  assert.equal(await field('工具调用').isChecked(),false)
  assert.equal(await field('工具调用').isDisabled(),true)
  assert.equal(await field('图像输入').isDisabled(),true)
  await field('模型名称').fill('missing')
  await click('测试连接')
  await dialog.getByText('模型不存在。').waitFor()
  assert.equal((await last()).fields.bridge.models_field,'data.*.id')
  await click('重启应用')
  await click('确认重启')
  await dialog.getByText(/仍有活动任务/).waitFor()
  await page.keyboard.press('Escape')
  await dialog.waitFor({state:'hidden'})
  await click('跳过指引',page)
  await click('模型与 API',page.locator('.demo-hint'))
  await click('关闭模型设置')
  await click('设置',page)
  await page.getByLabel('主题',{exact:true}).selectOption('dark')
  await button('扩展',page.getByRole('dialog',{name:'设置'})).waitFor()
  await click('模型与 API',page.getByRole('dialog',{name:'设置'}))
  await dialog.locator('summary').click()
  await shot('advanced-dark')
  await click('关闭模型设置')
  await click('配置模型与 API',page)
  await field('API Base').waitFor()
  for(const [width,height] of [[1110,740],[780,660],[640,480],[390,680]]){
    await page.setViewportSize({width,height})
    await overflow(width)
    if(width===390)await shot('narrow-dark')
  }
  await click('新建连接')
  await field('API Base').fill('https://example.invalid/v1?key=sample')
  await field('模型名称').fill('example')
  await click('添加模型')
  await dialog.getByRole('alert').waitFor()
  assert.equal((await last()).action,'list')
  await click('重启应用')
  await click('确认重启')
  await dialog.getByText('正在重启 Miao…').waitFor()
  assert.equal(await page.evaluate(()=>window.restarts),2)
  assert.equal(await page.evaluate(()=>window.menuLoads),1)
  assert.equal(await page.evaluate(t=>window.leaked||JSON.stringify(localStorage).includes(t)||JSON.stringify(sessionStorage).includes(t)||location.href.includes(t)||document.body.innerText.includes(t),fake),false)
  assert.deepEqual(errors,[])
  console.log('PASS auto protocol, search, multi-select, batch add, reuse, manual IDs, custom bridge, extensions, key protection, activation, deletion, relaunch, narrow layouts')
}finally{await browser.close()}
