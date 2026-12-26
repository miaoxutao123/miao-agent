// Isolated React fixture. Only the synthetic project is available through the in-memory IPC.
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
    createRoot(document.querySelector('main')).render(<Workspaces initial="recall" close={()=>{}}/>)
  `},
  bundle:true,write:false,jsx:'automatic',outfile:'fixture.js',define:{'process.env.NODE_ENV':'"production"'}
})
const browser=await chromium.launch({channel:'msedge',headless:true})
try{
  const page=await browser.newPage({viewport:{width:1260,height:820}})
  page.setDefaultTimeout(5000)
  const failures=[]
  page.on('pageerror',err=>failures.push(err.message))
  await page.route('**/*',route=>{failures.push('unexpected network request');return route.abort()})
  await page.setContent('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><main></main></html>')
  await page.evaluate(()=>{
    const old={key:'项目主色',text:'主色使用深绿色',sha256:'1'.repeat(64),origin:'chat',session:'春季设计',updated_at:1800000000}
    const proposed={...old,text:'主色改为青蓝色',sha256:'2'.repeat(64),previous_sha256:old.sha256,previous_text:old.text,
      id:'color-a',origin:'plugin',conflict:true}
    const ignored={...old,key:'测试环境',text:'本次仅作临时调试',sha256:'3'.repeat(64),id:'test-a',conflict:false,previous_sha256:null}
    const s=window.lab={settings:{enabled:false,suggest:false,knowledge:false},items:[old],pending:[proposed,ignored],calls:[],faults:[]}
    const snapshot=()=>structuredClone({...s.settings,items:s.items,pending:s.pending,total:s.items.length,pending_total:s.pending.length})
    const ok=data=>({status:200,data})
    window.__TAURI_INTERNALS__={invoke:async(cmd,{path,body})=>{
      if(cmd!=='agent'||path!=='recall'){s.faults.push([cmd,path]);throw Error('unexpected IPC')}
      s.calls.push(structuredClone(body))
      switch(body.action){
        case 'status':break
        case 'configure':s.settings={enabled:body.enabled,suggest:body.suggest,knowledge:body.knowledge};break
        case 'preview':{
          if(body.query==='无匹配')return ok({sources:[],reason:'no_terms'})
          if(body.query==='慢查询')await new Promise(resolve=>{s.finish=resolve})
          return ok({sources:[
            {...s.items[0],kind:'memory'},
            {key:'项目设计手册',kind:'knowledge',page:2,index:5,method:'hybrid',source_id:'doc:theme',
              sha256:'4'.repeat(64),text:'色板与正文规范见第二页。'},
            {key:'离线文档',kind:'knowledge',method:'lexical',source_id:'doc:raw',
              sha256:'5'.repeat(64),text:'这一段仅通过关键词命中。'}
          ]})
        }
        case 'propose':
          if(body.text==='合成受限输入')return {status:400,data:{error:'invalid_input'}}
          s.pending.push({key:body.key,text:body.text,id:'user-1',sha256:'6'.repeat(64),origin:'manual',updated_at:1800000000,
            conflict:false,previous_sha256:null})
          break
        case 'dismiss':s.pending=s.pending.filter(p=>p.id!==body.id);break
        case 'accept':{
          const candidate=s.pending.find(p=>p.id===body.id)
          const previous=s.items.find(p=>p.key===candidate.key)
          if(body.previous_sha256!==(previous?.sha256??null))return {status:409,data:{error:'changed'}}
          s.items=s.items.filter(p=>p.key!==candidate.key).concat(candidate)
          s.pending=s.pending.filter(p=>p.id!==body.id)
          break
        }
        case 'forget':
          if(!s.items.some(p=>p.key===body.key&&p.sha256===body.sha256))return {status:409,data:{error:'changed'}}
          s.items=s.items.filter(p=>p.key!==body.key)
          s.pending=s.pending.filter(p=>p.key!==body.key)
          break
        case 'clear':
          if(body.confirm!==true)throw Error('no confirmation')
          s.items=[];s.pending=[];break
        default:s.faults.push(body);throw Error('unexpected request')
      }
      return ok(snapshot())
    }}
  })
  for(const f of bundle.outputFiles){
    if(f.path.endsWith('.css'))await page.addStyleTag({content:f.text})
    else await page.addScriptTag({content:f.text})
  }
  const panel=page.getByRole('dialog',{name:'工作台'})
  const btn=(name,parent=panel)=>parent.getByRole('button',{name,exact:true})
  const label=name=>panel.getByRole('textbox',{name,exact:true})
  const calls=action=>page.evaluate(action=>lab.calls.filter(item=>item.action===action),action)
  const find=(text,parent=panel)=>parent.getByText(text,{exact:true})
  const cards=panel.locator('.res-card')
  const proposal=key=>cards.filter({hasText:key})
  const fact=key=>panel.locator('.r-fact').filter({hasText:key})
  const problem=msg=>{if(!failures.includes(msg))failures.push(msg)}
  const widths=async state=>{
    for(const width of [390,640,760,986,1260]){
      await page.setViewportSize({width,height:width===1260?820:660})
      for(const selector of ['dialog.resource','.recall-grid','.recall-grid .res-pane']){
        const rows=await page.locator(selector).evaluateAll(nodes=>nodes.map(n=>[n.scrollWidth,n.clientWidth]))
        assert.ok(rows.length)
        if(!rows.every(([s,c])=>c>0&&s<=c+1))problem(state+' '+width+' '+selector+' overflow '+JSON.stringify(rows))
      }
      if(process.env.MIAO_RECALL_SHOTS&&[640,1260].includes(width))
        await page.screenshot({path:join(process.env.MIAO_RECALL_SHOTS,'recall-'+state+'-'+width+'.png')})
    }
  }
  await btn('新增建议').waitFor()
  assert.equal(await page.evaluate(()=>lab.calls.filter(c=>c.action!=='status').length),0)
  await find('插件建议',proposal('主色改为青蓝色')).waitFor()
  await find('会话 春季设计',proposal('本次仅作临时调试')).waitFor()
  const expected={action:'configure',enabled:false,suggest:false,knowledge:false}
  for(const [key,title] of [['enabled','跨会话记忆'],['suggest','收集记忆建议'],['knowledge','引用知识库']]){
    const sw=panel.getByRole('switch',{name:title})
    assert.equal(await sw.getAttribute('aria-checked'),'false')
    await sw.click()
    await panel.getByRole('switch',{name:title,checked:true}).waitFor()
    expected[key]=true
    assert.deepEqual((await calls('configure')).at(-1),expected)
  }
  const query=label('试查问题')
  const preview=btn('预览依据')
  assert(await preview.isDisabled())
  await query.fill('  项目主色是什么？  ')
  await preview.click()
  await find('记忆 · 项目主色 · 会话 春季设计').waitFor()
  await find('资料 · 项目设计手册 · 第 2 页 · 第 5 段 · 混合检索').waitFor()
  await find('资料 · 离线文档 · 关键词').waitFor()
  await find('色板与正文规范见第二页。').waitFor()
  assert.deepEqual(await calls('preview'),[{action:'preview',query:'项目主色是什么？'}])
  await widths('sources')
  await query.fill('无匹配')
  await find('色板与正文规范见第二页。').waitFor({state:'hidden'})
  await preview.click()
  await find('暂无匹配内容。').waitFor()
  await query.fill('慢查询')
  await preview.click()
  await page.waitForFunction(()=>!!lab.finish)
  const changed=await query.isEditable()
  if(changed)await query.fill('刚输入的新问题')
  await page.evaluate(()=>lab.finish())
  await page.waitForFunction(()=>!document.querySelector('.recall-grid section:last-child button').disabled)
  if(changed&&await find('色板与正文规范见第二页。').count())problem('stale preview overwrote new query')
  console.log('PASS settings and preview sources')
  await btn('忽略',proposal('本次仅作临时调试')).click()
  await find('本次仅作临时调试').waitFor({state:'hidden'})
  assert.deepEqual(await calls('dismiss'),[{action:'dismiss',id:'test-a'}])
  assert.equal((await calls('accept')).length,0)
  await btn('新增建议').click()
  await label('主题').fill('  部署地区  ')
  assert(await btn('提交建议').isDisabled())
  await label('记忆内容').fill('合成受限输入')
  await btn('提交建议').click()
  await panel.getByRole('status').filter({hasText:'未保存'}).waitFor()
  assert.equal(await fact('部署地区').count(),0)
  await label('记忆内容').fill('  使用华东测试区  ')
  await widths('manual')
  await btn('提交建议').click()
  await btn('确认记住').waitFor()
  assert.deepEqual((await calls('propose')).at(-1),{action:'propose',key:'部署地区',text:'使用华东测试区'})
  assert.equal(await fact('部署地区').count(),0)
  await btn('确认记住').click()
  await fact('使用华东测试区').waitFor()
  assert.deepEqual(await calls('accept'),[{action:'accept',id:'user-1',previous_sha256:null}])
  await find('主色使用深绿色',panel.locator('.r-old')).waitFor()
  await btn('替换旧记忆').click()
  assert.equal((await calls('accept')).length,1)
  await btn('确认替换').click()
  assert.deepEqual((await calls('accept')).at(-1),{action:'accept',id:'color-a',previous_sha256:'1'.repeat(64)})
  await fact('主色改为青蓝色').waitFor()
  await fact('主色使用深绿色').waitFor({state:'hidden'})
  assert.equal(await fact('使用华东测试区').count(),1)
  console.log('PASS ignore, manual proposal, conflict and SHA binding')
  await btn('忘记',fact('项目主色')).click()
  assert.equal((await calls('forget')).length,0)
  await page.evaluate(()=>{const f=lab.items.find(x=>x.key==='项目主色');f.text='更新后的颜色';f.sha256='9'.repeat(64)})
  await btn('刷新工作台').click()
  await fact('更新后的颜色').waitFor()
  if(await btn('确认忘记').count())problem('forget still armed after revision changed')
  else await btn('忘记',fact('更新后的颜色')).click()
  await btn('确认忘记',fact('更新后的颜色')).click()
  await fact('更新后的颜色').waitFor({state:'hidden'})
  assert.deepEqual(await calls('forget'),[{action:'forget',key:'项目主色',sha256:'9'.repeat(64)}])
  assert.equal(await fact('使用华东测试区').count(),1)
  await btn('清除项目记忆').click()
  assert.equal((await calls('clear')).length,0)
  await btn('确认清除所有记忆及建议').click()
  await fact('使用华东测试区').waitFor({state:'hidden'})
  assert.deepEqual(await calls('clear'),[{action:'clear',confirm:true}])
  assert(await btn('清除项目记忆').isDisabled())
  assert.deepEqual(await page.evaluate(()=>lab.faults),[])
  assert.deepEqual(failures,[])
  console.log('PASS forget, clear, stale responses and widths 390/640/760/986/1260')
}finally{await browser.close()}
