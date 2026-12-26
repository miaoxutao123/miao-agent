// Synthetic Beta 9 memory. No production IPC, native windows, recordings, files or model calls.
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
    import './src/conversation.css'
    import {Workspaces} from './src/workspaces'
    import {Timeline} from './src/timeline'
    import {createRoot} from 'react-dom/client'
    import {useState} from 'react'
    function Example(){
      const [panel,show]=useState(true)
      const [mode,setMode]=useState('single')
      const run={id:'run42',text:'报告复核的流程是什么？',answer:'先核对设备标签。[R1]',
         mode,state:'completed',selector:'model:qwen4',
         recall:{sources:[{kind:'memory',label:'R1',key:'报告复核',sha256:'a'.repeat(64),revision:3},
                          {kind:'knowledge',label:'R2',key:'资料页',sha256:'b'.repeat(64),page:1}]}}
      return <>
        <button onClick={()=>setMode('team')}>模拟团队模式</button>
        <Timeline run={run} events={[]} busy={false} act={()=>{}} loaded={()=>{}} visit={()=>{}} remember={()=>show(true)}/>
        {panel&&<Workspaces initial="recall" close={()=>show(false)}/>}
      </>
    }
    createRoot(document.querySelector('#app')).render(<Example/>)
  `},bundle:true,write:false,jsx:'automatic',outfile:'fixture.js',define:{'process.env.NODE_ENV':'"production"'}
})
const browser=await chromium.launch({channel:'msedge',headless:true})
try{
  const page=await browser.newPage({viewport:{width:1260,height:820}})
  page.setDefaultTimeout(5000)
  const failures=[]
  page.on('pageerror',e=>failures.push(e.message))
  await page.route('**/*',route=>{failures.push('unexpected network access');return route.abort()})
  await page.setContent('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><div id="app" style="height:100vh;overflow:auto;margin:0 auto;max-width:940px"></div></html>')
  await page.evaluate(()=>{
    const head={key:'报告复核',text:'先核对设备标签。',updated_at:1800000000,origin:'chat',revision:3,
      versions:2,uses:5,helpful:2,wrong:0,pinned:false,session:'模拟运行',sha256:'a'.repeat(64)}
    const past={...head,revision:1,origin:'verified',text:'只看报告页数。',sha256:'c'.repeat(64)}
    const pending={key:'报告复核交接',text:'再核对操作日期。',sha256:'d'.repeat(64),id:'suggestion',
      origin:'plugin_success',previous_sha256:null,previous_revision:null,conflict:false,overlap:head}
    const lab=window.fixture={versions:[head,past],pending:[pending],calls:[],errors:[],stale:false}
    const snapshot=()=>structuredClone({enabled:true,knowledge:true,suggest:true,items:lab.versions.slice(0,1),
      pending:lab.pending,total:1,pending_total:lab.pending.length})
    const ok=data=>({status:200,data})
    const stale=()=>({status:409,data:{error:'changed'}})
    window.__TAURI_INTERNALS__={invoke:async(cmd,{path,body})=>{
      if(cmd!=='agent'||path!=='recall'){lab.errors.push([cmd,path]);throw Error('unexpected command')}
      const row=lab.versions[0]
      lab.calls.push(JSON.parse(JSON.stringify(body)))
      switch(body.action){
        case 'status': break
        case 'pin':
          if(row.revision!==body.revision)return stale()
          row.pinned=body.pinned
          break
        case 'history':return ok({key:row.key,versions:lab.versions.map((r,i)=>({...r,current:i===0}))})
        case 'restore':{
          if(row.revision!==body.current_revision||lab.rejectRestore){lab.rejectRestore=false;return stale()}
          const older=lab.versions.find(v=>v.revision===body.revision)
          const next={...older,versions:row.versions+1,revision:row.revision+1,restored_from:older.revision,pinned:row.pinned}
          lab.versions.unshift(next)
          lab.pending[0].overlap=next
          break
        }
        case 'merge':
          if(row.revision!==body.revision||lab.pending[0]?.id!==body.id)return stale()
          lab.versions.unshift({...row,revision:row.revision+1,text:body.text,restored_from:null,origin:'merge'})
          lab.pending=[]
          break
        case 'resolve':
          if(lab.stale)return stale()
          if(body.label==='R2')return ok({source:{text:'模拟资料',sha256:'b'.repeat(64)}})
          return ok({source:{...head,text:'先核对设备标签。',sha256:'a'.repeat(64)}})
        case 'feedback':
          if(lab.stale)return stale()
          if(body.correction)lab.pending.push({id:'correction',text:body.correction,origin:'correction',key:head.key,
              previous_sha256:row.sha256,previous_revision:row.revision,previous_text:row.text,conflict:true})
          break
        case 'lesson':
          lab.pending.push({id:'lesson',key:body.key,text:body.text,origin:body.outcome,conflict:false,
            previous_sha256:null,previous_revision:null})
          break
        default:lab.errors.push(body);throw Error(body.action)
      }
      return ok(snapshot())
    }}
  })
  for(const f of bundle.outputFiles){
    if(f.path.endsWith('.css'))await page.addStyleTag({content:f.text})
    else await page.addScriptTag({content:f.text})
  }
  const panel=page.getByRole('dialog',{name:'工作台'})
  const button=(name,area=page)=>area.getByRole('button',{name,exact:true})
  const click=(name,area)=>button(name,area).click()
  const text=(value,area=page)=>area.getByText(value,{exact:true})
  const calls=action=>page.evaluate(a=>fixture.calls.filter(row=>row.action===a),action)
  const field=name=>page.getByRole('textbox',{name,exact:true})
  async function layout(key,selectors){
    for(const width of [390,640,760,986,1260]){
      await page.setViewportSize({width,height:width===1260?820:660})
      for(const selector of selectors){
        const results=await page.locator(selector).evaluateAll(nodes=>nodes.map(n=>[n.scrollWidth,n.clientWidth]))
        assert.ok(results.length,selector)
        if(!results.every(([a,b])=>b>0&&a<=b+1))failures.push([key,selector,width,results])
      }
      if(process.env.MIAO_RECALL_SHOTS&&[640,1260].includes(width)){
        await page.screenshot({path:join(process.env.MIAO_RECALL_SHOTS,'learning-'+key+'-'+width+'.png')})
      }
    }
  }
  const grids=['dialog.resource','.recall-grid','.recall-grid .res-pane']
  await text('插件经验',panel).waitFor()
  await text('版本 3 · 引用 5 次 · 有用 2 · 有误 0',panel).waitFor()
  await click('固定记忆',panel)
  await button('取消固定',panel).waitFor()
  assert.deepEqual(await calls('pin'),[{action:'pin',key:'报告复核',revision:3,pinned:true}])
  await click('历史版本 · 2',panel)
  await button('恢复此版',panel).waitFor()
  assert.deepEqual(await calls('history'),[{action:'history',key:'报告复核'}])
  await click('恢复此版',panel)
  assert.equal((await calls('restore')).length,0)
  await click('收起版本',panel)
  await click('历史版本 · 2',panel)
  assert.equal(await button('确认恢复为新版本',panel).count(),0)
  await click('恢复此版',panel)
  await layout('history',[...grids,'.lr-history'])
  await click('确认恢复为新版本',panel)
  await button('历史版本 · 3',panel).waitFor()
  assert.deepEqual(await calls('restore'),[{action:'restore',key:'报告复核',revision:1,current_revision:3}])
  assert.match(await panel.locator('.r-fact').innerText(),/恢复自版本 1/)
  await click('编辑合并内容',panel)
  const edit=panel.locator('.lr-related textarea')
  assert.equal(await edit.inputValue(),'只看报告页数。\n再核对操作日期。')
  await edit.fill('   ')
  assert(await button('确认合并',panel).isDisabled())
  await click('取消合并',panel)
  assert.equal((await calls('merge')).length,0)
  await click('编辑合并内容',panel)
  await edit.fill('  先检查页数，再核对操作日期。 ')
  await layout('merge',[...grids,'.lr-related'])
  await click('确认合并',panel)
  await text('先检查页数，再核对操作日期。',panel).waitFor()
  assert.deepEqual(await calls('merge'),[{action:'merge',id:'suggestion',key:'报告复核',revision:4,text:'先检查页数，再核对操作日期。'}])
  console.log('PASS versions, explicit pin, cancel, overlap and merge')
  assert.equal(await page.locator('.r-resolve').count(),2)
  await click('关闭工作台',panel)
  assert.equal(await page.locator('.r-resolve').count(),2,'duplicate evidence after rerender')
  await text('使用了 2 条本机依据').click()
  await page.locator('.r-resolve').nth(1).click()
  await text('模拟资料').waitFor()
  assert.equal(await button('有用').count(),0)
  await page.evaluate(()=>fixture.stale=true)
  await page.locator('.r-resolve').first().click()
  await text('来源已变更、被移除或暂时无法读取。').waitFor()
  assert.equal(await button('有用').count(),0)
  await page.evaluate(()=>fixture.stale=false)
  await page.locator('.r-resolve').first().click()
  await click('有用')
  await text('已记录有用反馈。').waitFor()
  await click('有误')
  await field('更正记忆').fill('  核对设备标签与日期  ')
  assert.equal((await calls('feedback')).length,1)
  await layout('correct',['#app','.chat','.lr-vote'])
  await click('暂停此版并提交更正')
  await text('本版已暂停引用，更正内容等待核对。').waitFor()
  await click('撤销反馈')
  await text('已撤销本轮反馈。待核对建议需单独处理。').waitFor()
  const link={action:'feedback',run_id:'run42',label:'R1'}
  assert.deepEqual(await calls('feedback'),[
    {...link,vote:'helpful'},{...link,vote:'wrong',correction:'核对设备标签与日期'},{...link,vote:'neutral'}])
  console.log('PASS citation binding, stale source, correction and neutral vote')
  await text('从本轮记录经验').click()
  assert(await button('提交经验建议').isDisabled())
  await page.getByLabel('经验分类').selectOption('correction')
  await field('经验主题').fill(' 检查清单 ')
  await field('经验正文').fill(' 保留设备标签和交接日期。 ')
  await layout('lesson',['#app','.chat','.lr-lesson'])
  await click('提交经验建议')
  await text('请在项目记忆中核对建议。').waitFor()
  assert.deepEqual(await calls('lesson'),[{action:'lesson',run_id:'run42',key:'检查清单',text:'保留设备标签和交接日期。',outcome:'correction'}])
  await click('打开项目记忆')
  await text('错误纠正',panel).or(text('更正',panel)).first().waitFor()
  await text('保留设备标签和交接日期。',panel).waitFor()
  await click('关闭工作台',panel)
  await click('模拟团队模式')
  await page.locator('.lr-lesson').waitFor({state:'hidden'})
  assert.deepEqual(await calls('accept'),[])
  assert.deepEqual(await page.evaluate(()=>fixture.errors),[])
  assert.deepEqual(failures,[])
  console.log('PASS lesson suggestion, mode and widths 390/640/760/986/1260')
}finally{await browser.close()}
