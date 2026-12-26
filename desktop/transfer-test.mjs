// Offline owner UI. No access to user applications, model providers or IPC.
import {chromium} from 'playwright-core'
import {build} from 'esbuild'
import {fileURLToPath} from 'node:url'
import assert from 'node:assert/strict'
const root=fileURLToPath(new URL('.',import.meta.url))
const bundle=await build({absWorkingDir:root,stdin:{loader:'tsx',resolveDir:root,contents:`
  import './src/style.css'
  import './src/studio.css'
  import './src/workbench.css'
  import {Workspaces} from './src/workspaces'
  import {createRoot} from 'react-dom/client'
  createRoot(document.querySelector('main')).render(<Workspaces initial="recall" close={()=>{}}/>)
`},bundle:true,write:false,jsx:'automatic',outfile:'transfer.js',define:{'process.env.NODE_ENV':'"production"'}})
const browser=await chromium.launch({channel:'msedge',headless:true})
try{
  const page=await browser.newPage({viewport:{width:1260,height:820}})
  page.setDefaultTimeout(5000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',route=>{errors.push('unexpected network request');return route.abort()})
  await page.setContent('<!doctype html><html lang="zh"><meta charset="utf-8"><main></main></html>')
  await page.evaluate(()=>{
    const row={key:'型面核对',text:'重开图纸核对长度。',updated_at:1800000000,origin:'workflow_recovery',
               revision:12,versions:1,uses:1,helpful:1,wrong:0,sha256:'c'.repeat(64),
               evidence:{id:'synthetic',sha256:'a'.repeat(64),tool:'visio_write',code:'layout',verify:'visio_inspect'}}
    const data=window.mem={enabled:true,suggest:true,knowledge:true,items:[row],pending:[],total:1,pending_total:0,imports:[]}
    const bundle={schema:'miao.transfer.v1',source:'b'.repeat(32),sha256:'d'.repeat(64),
                  items:[{key:'外观要求',text:'面板为银色。',revision:3},{key:'型面核对',text:'先核对四个安装孔。',revision:5}]}
    window.calls=[]
    const respond=async (cmd,input)=>{
      if(cmd!=='agent'||input.path!=='recall')throw Error('unexpected owner call')
      const r=input.body
      window.calls.push(r)
      if(r.action==='export_selected')return {bundle:{...bundle,items:[row]},sha256:bundle.sha256}
      if(r.action==='aliases')row.aliases=r.aliases
      if(r.action==='preview_import'){
        if(r.bundle.schema!==bundle.schema)throw Error('invalid proposal')
        return {...bundle,items:bundle.items.map(x=>({...x,conflict:x.key===row.key,previous_text:row.text}))}
      }
      if(r.action==='import_selected'){
        data.pending=[{...bundle.items[0],id:'candidate',origin:'transfer',transfer_source:bundle.source,
                       transfer_sha256:bundle.sha256,previous_sha256:null,conflict:false}]
        data.pending_total=1
        data.imports=[{source:bundle.source,sha256:bundle.sha256,pending:1,active:0,archived:0}]
      }
      if(r.action==='revoke_import'){data.pending=[];data.pending_total=0;data.imports=[]}
      return structuredClone(data)
    }
    window.__TAURI_INTERNALS__={invoke:async(cmd,input)=>({status:200,data:await respond(cmd,input)})}
  })
  for(const output of bundle.outputFiles){
    if(output.path.endsWith('.css'))await page.addStyleTag({content:output.text})
    else await page.addScriptTag({content:output.text})
  }
  const name=s=>page.getByText(s,{exact:true})
  const btn=s=>page.getByRole('button',{name:s,exact:true})
  const calls=async action=>page.evaluate(action=>window.calls.filter(c=>c.action===action),action)
  await name('核对工作流依据').click()
  await page.getByText(/synthetic.*visio_write.*layout.*visio_inspect/).waitFor()
  await btn('编辑别名').click()
  await page.locator('.rc-alias input').fill('几何验收，配合校对')
  await btn('保存别名').click()
  await name('同义名称 · 几何验收、配合校对').waitFor()
  assert.deepEqual(await calls('aliases'),[{action:'aliases',revision:12,key:'型面核对',aliases:['几何验收','配合校对']}])
  await name('导出已确认记忆').click()
  await page.locator('.rc-transfer .rc-choice input').first().check()
  await btn('生成迁移包 · 1/12').click()
  const code=await page.getByLabel('导出内容').inputValue()
  assert.deepEqual(await calls('export_selected'),[{action:'export_selected',picks:[{key:'型面核对',revision:12}]}])
  await name('导出已确认记忆').click()
  await name('预览并导入').click()
  const text=page.getByLabel('迁移包 JSON')
  await text.fill('not valid')
  await btn('核对迁移包').click()
  assert.equal((await calls('preview_import')).length,0)
  await text.fill(code)
  await btn('核对迁移包').click()
  await page.getByText(/同名冲突，当前内容为/).waitFor()
  await page.locator('.rc-transfer .rc-choice input').first().check()
  assert.equal((await calls('import_selected')).length,0)
  for(const width of [390,640,980,1260]){
    await page.setViewportSize({width,height:760})
    assert(await page.locator('.rc-transfer').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  }
  await btn('所选加入待核对 · 1').click()
  await page.getByText(/迁入 · d+/).click()
  assert.deepEqual((await calls('import_selected'))[0].keys,['外观要求'])
  assert.equal((await calls('accept')).length,0)
  await btn('撤回迁移包').click()
  assert.equal((await calls('revoke_import')).length,0)
  await btn('确认撤回该包').click()
  await name('已撤回该迁移包。').waitFor()
  assert.deepEqual(await calls('revoke_import'),[{action:'revoke_import',sha256:'d'.repeat(64)}])
  assert.deepEqual(errors,[])
  console.log('PASS workflow provenance, alias editor, export scope, import selection, revocation, four widths')
}finally{
  await browser.close()
}
