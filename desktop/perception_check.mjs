// Rendering and cancellation only. No privileged UIA command or OS capture is invoked here.
import {chromium} from 'playwright-core'
import {build} from 'esbuild'
import assert from 'node:assert/strict'
import {fileURLToPath} from 'node:url'
const root=fileURLToPath(new URL('.',import.meta.url))
const output=await build({
  absWorkingDir:root,stdin:{resolveDir:root,loader:'tsx',contents:`
    import './src/style.css'
    import {Perception} from './src/Perception'
    import './src/workspaces.css'
    import {createRoot} from 'react-dom/client'
    import {useRef,useEffect,useState} from 'react'
    function Test(){
      const dlg=useRef(null), [open,change]=useState(true)
      useEffect(()=>dlg.current.showModal(),[])
      return <dialog className="resource" ref={dlg}>
        <div className="row resource-top"><button onClick={()=>change(x=>!x)}>切换面板</button></div>
        {open&&<Perception/>}
      </dialog>
    }
    createRoot(document.querySelector('main')).render(<Test/>)
  `},
  bundle:true,write:false,jsx:'automatic',outfile:'fixture.js',define:{'process.env.NODE_ENV':'"production"'}
})
const browser=await chromium.launch({channel:'msedge',headless:true})
try{
  const page=await browser.newPage({viewport:{width:1260,height:820}})
  await page.setContent('<html lang="zh"><meta charset="utf-8"><main></main></html>')
  await page.evaluate(()=>{
    window.seen=[]
    window.__TAURI_INTERNALS__={invoke:(cmd,payload)=>{
      window.seen.push(cmd)
      if(cmd==='stop_perception')return Promise.resolve()
      if(cmd!=='perceive_window')throw new Error('unexpected bridge call')
      if(window.late)return new Promise(resolve=>window.finish=resolve)
      const controls=['保存','保存','清空','导出','<script>example</script>'].map((name,i)=>({
        name,id:i,parent:null,enabled:i!==2,role:'按钮',rect:[20+i*100,125,90,42]}))
      return Promise.resolve({width:560,height:420,dpi:96,elapsed_ms:34,controls,
        preview:payload.pixels?'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=':null})
    }}
  })
  for(const f of output.outputFiles){
    if(f.path.endsWith('.css'))await page.addStyleTag({content:f.text})
    else await page.addScriptTag({content:f.text})
  }
  const click=name=>page.getByRole('button',{name,exact:true}).click({timeout:2500})
  await page.locator('.sense-guide').waitFor({timeout:4000})
  assert.deepEqual(await page.evaluate(()=>window.seen),[])
  await click('选择窗口')
  const search=page.getByRole('textbox',{name:'查找控件'})
  await search.fill('保存')
  assert.equal(await page.locator('.sense-results .res-entry').count(),2)
  assert.equal(await page.locator('.sense-mark').count(),0)
  await page.locator('.sense-results .res-entry').nth(1).click()
  assert.match(await page.locator('.sense-detail').innerText(),/120, 125/)
  await search.fill('清空')
  assert.match(await page.locator('.sense-detail').innerText(),/已禁用/)
  assert.equal(await page.locator('.sense-frame img').count(),0)
  await page.getByRole('checkbox').check()
  await click('重新选择窗口')
  await click('只看结构')
  await click('显示画面')
  await page.locator('.sense-frame img').evaluate(n=>n.decode())
  for(const width of [1260,760,640]){
    await page.setViewportSize({width,height:650})
    for(const sel of ['dialog.resource','.sense-layout','.sense-side','.sense-output'])
      assert(await page.locator(sel).evaluate(n=>n.scrollWidth<=n.clientWidth+1),sel+' overflow at '+width)
  }
  await click('清除')
  assert.equal(await page.locator('.sense-frame').count(),0)
  await page.evaluate(()=>window.late=true)
  await click('选择窗口')
  await click('停止读取')
  await page.evaluate(()=>window.finish({controls:[]}))
  await click('选择窗口')
  await click('切换面板')
  await page.evaluate(()=>window.finish({controls:[]}))
  await click('切换面板')
  assert.deepEqual(await page.evaluate(()=>window.seen),['perceive_window','perceive_window',
    'perceive_window','stop_perception','perceive_window','stop_perception'])
  assert.equal(await page.locator('.sense-frame').count(),0)
  console.log('PASS perception UI · duplicates, disabled, local image toggle, clearing, late results and widths 1260/760/640')
}finally{
  await browser.close()
}
