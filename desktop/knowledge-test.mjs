// Synthetic component fixture. There is no native file picker, desktop capture or network backend.
import {chromium} from 'playwright-core'
import {build} from 'esbuild'
import assert from 'node:assert/strict'
import {fileURLToPath} from 'node:url'
import {join} from 'node:path'
const root=fileURLToPath(new URL('.',import.meta.url))
const output=await build({
  absWorkingDir:root,stdin:{resolveDir:root,loader:'tsx',contents:`
    import './src/style.css'
    import './src/studio.css'
    import './src/workbench.css'
    import {Workspaces} from './src/workspaces'
    import {createRoot} from 'react-dom/client'
    createRoot(document.querySelector('main')).render(<Workspaces initial="knowledge" close={()=>{}}/>)
  `},
  bundle:true,write:false,jsx:'automatic',outfile:'fixture.js',define:{'process.env.NODE_ENV':'"production"'}
})
const browser=await chromium.launch({channel:'msedge',headless:true})
try{
  const page=await browser.newPage({viewport:{width:1260,height:820}})
  page.setDefaultTimeout(5000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',route=>{errors.push('Unexpected network request');return route.abort()})
  await page.setContent('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><main></main></html>')
  await page.evaluate(()=>{
    const image='media_'+'1'.repeat(64), sound='media_'+'2'.repeat(64), video='media_'+'3'.repeat(64)
    const local={model:'embed-local',version:'local-v1',space:'synthetic',dimensions:768}
    const remote={model:'embed-gemini',version:'native-v1',space:'gemini-embedding-2',dimensions:3072}
    const doc={...local,source_id:'doc:tidal',title:'潮汐笔记',kind:'document',entries:2,modalities:['text']}
    const photo={...remote,source_id:'asset:'+image,title:'红色灯塔',kind:'media',entries:1,modalities:['image']}
    const note={id:'segment-2',source_id:doc.source_id,source:{title:doc.title,index:2,page:2},
      score:0.88,rerank_score:1.27,text:'第二页 · 台风过后复核潮位记录器和供电。'}
    const pic={id:'picture',source_id:photo.source_id,source:{asset_id:image},score:.917,text:''}
    const assets=[{id:image,mime:'image/png',size:960,label:'灯塔测试图'},
      {id:sound,mime:'audio/wav',size:1024,label:'海浪样本'},
      {id:video,mime:'video/mp4',size:8388608,label:'最大短片'}]
    let sources=[]
    window.knowledgeTrace=[]
    window.__TAURI_INTERNALS__={invoke:async(cmd,payload)=>{
      const {path,body}=payload
      window.knowledgeTrace.push({cmd,...payload})
      if(cmd==='import_asset'&&payload.target==='document')
        return {title:doc.title,text:'第一页 · 沿海工作站\f'+note.text}
      if(cmd!=='agent')throw Error('Unexpected IPC')
      const reply=data=>({status:200,data})
      const models={'embed-local':['text','image','audio','video'],'embed-gemini':['text','image','audio','video']}
      if(path==='model-capabilities')return reply({operations:{embedding:{available:true,models},
        rerank:{available:true,models:{'rerank-local':['text']}}}})
      if(path==='variables/inspect')return reply({matches:body.text==='合成敏感输入'?[{kind:'fixture'}]:[]})
      if(path==='media'){
        if(body?.action==='preview'&&body.id===image)return reply({id:image,mime:'image/png',
          data_url:'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='})
        return reply({assets})
      }
      if(path!=='vectors')throw Error('Unexpected endpoint')
      switch(body.action){
        case 'sources':return reply({total:sources.length,sources:sources.slice(body.offset,body.offset+body.limit)})
        case 'index_document':sources=[{...doc,version:'legacy'}];return reply({indexed:2,embedded:2,reused:0})
        case 'index_assets':sources.push(photo);return reply({indexed:1,embedded:1,reused:0})
        case 'search':return body.model===remote.model?reply({...remote,hits:[pic]}):reply({...local,hits:[note]})
        case 'read_source':return body.source_id===doc.source_id?
          reply({total:2,items:[note]}):reply({total:1,items:[pic]})
        case 'delete_source':sources=sources.filter(s=>s.source_id!==body.source_id);return reply({deleted:1})
        default:throw Error('Unexpected vector action')
      }
    }}
  })
  for(const f of output.outputFiles){
    if(f.path.endsWith('.css'))await page.addStyleTag({content:f.text})
    else await page.addScriptTag({content:f.text})
  }
  const panel=page.getByRole('dialog',{name:'工作台'})
  const btn=name=>panel.getByRole('button',{name,exact:true})
  const label=name=>panel.getByLabel(name,{exact:true})
  const consent=panel.getByRole('checkbox',{name:/pie-xian/})
  async function noConsent(){
    await page.waitForFunction(()=>[...document.querySelectorAll('.kb-check')].some(el=>
      el.textContent.includes('pie-xian')&&el.querySelector('input')?.checked===false))
    assert(!await consent.isChecked())
  }
  const calls=action=>page.evaluate(action=>window.knowledgeTrace.filter(t=>t.body?.action===action).map(t=>t.body),action)
  async function widths(state){
    for(const width of [640,760,1260]){
      await page.setViewportSize({width,height:width===1260?820:650})
      for(const sel of ['dialog.resource','.kb-grid','.kb-center','.kb-grid .res-pane']){
        const widths=await page.locator(sel).evaluateAll(nodes=>nodes.map(n=>[n.scrollWidth,n.clientWidth]))
        assert(widths.length>0,sel)
        if(!widths.every(([s,c])=>c>0&&s<=c+1)){
          const bad=await page.locator(sel).evaluateAll(nodes=>nodes.flatMap(n=>[...n.querySelectorAll('*')]
            .filter(x=>x.getBoundingClientRect().right>n.getBoundingClientRect().right+1)
            .map(x=>[x.tagName,String(x.className),Math.round(x.getBoundingClientRect().right-n.getBoundingClientRect().right)])))
          errors.push(state+' '+sel+' overflow at '+width+' '+JSON.stringify({widths,bad:bad.slice(0,8)}))
        }
      }
      if(process.env.MIAO_KB_SHOTS&&width!==760)
        await page.screenshot({path:join(process.env.MIAO_KB_SHOTS,'knowledge-'+state+'-'+width+'.png')})
    }
  }
  await label('嵌入模型').locator('option[value="embed-local"]').waitFor({state:'attached'})
  assert.equal(await label('嵌入模型').inputValue(),'embed-local')
  await btn('文档').click()
  await btn('选择本机文档').click()
  await label('文档编号').fill('../illegal')
  assert(await btn('建立文档索引').isDisabled())
  await label('文档编号').fill('tidal')
  await widths('document')
  await btn('建立文档索引').click()
  await panel.getByText('潮汐笔记',{exact:true}).waitFor()
  const [doc]=await calls('index_document')
  assert.equal(doc.model,'embed-local')
  assert.equal(doc.allow_cloud,undefined)
  assert.equal(doc.title,'潮汐笔记')
  assert.equal(doc.id,'tidal')
  assert.equal(doc.pages.length,2)
  await label('检索资料').fill('台风巡检')
  await label('本机重排').check()
  await label('筛选模态').selectOption('text')
  await btn('检索').click()
  await panel.getByText('重排 1.270',{exact:true}).waitFor()
  assert.deepEqual((await calls('search'))[0],{action:'search',query:'台风巡检',model:'embed-local',
    modalities:['text'],rerank:true,limit:12})
  await widths('results')
  await btn('回看来源').click()
  await panel.getByText('第 2 页 · 第 2 段',{exact:true}).waitFor()
  assert.equal((await calls('read_source'))[0].offset,1)
  assert.equal((await calls('read_source'))[0].version,'local-v1')
  await btn('返回检索').click()
  await btn('素材').click()
  await label('嵌入模型').selectOption('embed-gemini')
  const asset=name=>panel.getByRole('checkbox',{name})
  await asset(/灯塔测试图/).check()
  const write=panel.getByRole('button',{name:/索引所选素材/})
  assert(await write.isDisabled())
  await consent.check()
  await asset(/最大短片/).check()
  await noConsent()
  await consent.check()
  assert(await write.isDisabled())
  await asset(/最大短片/).uncheck()
  await noConsent()
  assert.equal((await calls('index_assets')).length,0)
  await consent.check()
  await widths('assets')
  await write.click()
  await panel.getByText('红色灯塔',{exact:true}).waitFor()
  const image='media_'+'1'.repeat(64)
  assert.deepEqual(await calls('index_assets'),[{action:'index_assets',asset_ids:[image],model:'embed-gemini',allow_cloud:true}])
  assert(!await consent.isChecked())
  await label('检索资料').fill('合成敏感输入')
  await consent.check()
  await btn('检索').click()
  await panel.getByText(/未完成/).waitFor()
  assert.equal((await calls('search')).length,1)
  assert(!await consent.isChecked())
  await label('检索资料').fill('灯塔')
  await label('筛选模态').selectOption('image')
  await consent.check()
  await label('查询素材').selectOption(image)
  await noConsent()
  assert(await btn('检索').isDisabled())
  await consent.check()
  await btn('检索').click()
  await btn('预览').waitFor()
  assert.deepEqual((await calls('search'))[1],{action:'search',query:{asset_id:image,text:'灯塔'},
    modalities:['image'],rerank:false,limit:12,model:'embed-gemini',allow_cloud:true})
  assert(!await consent.isChecked())
  assert.equal((await calls('preview')).length,0)
  await btn('预览').click()
  await panel.locator('.kb-preview img').evaluate(img=>img.decode())
  await btn('回看来源').click()
  await btn('移除索引').click()
  assert.equal((await calls('delete_source')).length,0)
  await btn('确认清除此来源的向量').click()
  await panel.getByText(/已移除 1 条索引/).waitFor()
  assert.deepEqual(await calls('delete_source'),[{action:'delete_source',source_id:'asset:'+image,
    model:'embed-gemini',version:'native-v1',space:'gemini-embedding-2',dimensions:3072}])
  assert.deepEqual(errors,[])
  console.log('PASS knowledge UI · document, search, consent, media limits, retrieval, removal, widths 640/760/1260')
}finally{
  await browser.close()
}
