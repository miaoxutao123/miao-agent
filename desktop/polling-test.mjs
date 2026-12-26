// Isolated IPC load, stale answer and visibility checks. No connection to an owner service.
import {chromium} from 'playwright-core'
import {build} from 'esbuild'
import {fileURLToPath} from 'node:url'
import {mkdir,writeFile} from 'node:fs/promises'
import assert from 'node:assert/strict'
const root=fileURLToPath(new URL('.',import.meta.url))
const output=await build({absWorkingDir:root,stdin:{resolveDir:root,loader:'tsx',contents:`
 import {createRoot} from 'react-dom/client'
 import {useState} from 'react'
 import {api,usePoll,useRun} from './src/api'
 window.api=api
 function Probe(){
   const [key,set]=useState('a')
   window.pick=set
   const first=usePoll(key,()=>api('item/'+key),0)
   return <div id="value">{first.value||'waiting'}</div>
 }
 function Panel(){
   window.renders++
   const data=usePoll('workspace',()=>api('workspace'),65)
   return <div id="state">{data.value?.title}</div>
 }
 function Run(){
   const run=useRun('sample',0,true)
   return <div id="run">{run.value?.run.state} {run.value?.events.length}</div>
 }
 const root=createRoot(document.getElementById('root'))
 window.mount=()=>root.render(<><Probe/><Panel/><Run/></>)
`},bundle:true,write:false,jsx:'automatic',define:{'process.env.NODE_ENV':'"production"'}})
const browser=await chromium.launch({channel:'msedge',headless:true})
try{
 const page=await browser.newPage()
 page.setDefaultTimeout(5500)
 const errors=[]
 page.on('pageerror',e=>errors.push(e.message))
 await page.setContent('<!doctype html><div id="root"></div>')
 await page.evaluate(()=>{
   window.log=[];window.renders=0
   window.__TAURI_INTERNALS__={invoke:async(command,{path,body})=>{
     window.log.push({path,write:!!body})
     let data={}
     if(path==='item/a')return new Promise(resolve=>window.late=()=>resolve({status:200,data:'old'}))
     if(path==='item/b')data='chosen'
     if(path==='workspace')data={title:'ready'}
     if(path.startsWith('runs/sample/events?')){
       const next=path.endsWith('after=0&snapshot=1')
       data={run:{id:'sample',state:next?'inferring':'completed'},events:[{seq:next?1:2,kind:'message'}]}
     }
     return {status:200,data}
   }}
 })
 await page.addScriptTag({content:output.outputFiles[0].text})
 const result=await page.evaluate(async()=>{
   await Promise.all(Array.from({length:10},()=>api('same')))
   const reads=log.length
   await api('same')
   const fresh=log.length
   await Promise.all([api('write',{a:1}),api('write',{a:1})])
   return {reads,fresh,writes:log.filter(r=>r.write).length}
 })
 assert.deepEqual(result,{reads:1,fresh:2,writes:2})
 await page.evaluate(()=>mount())
 await page.waitForFunction(()=>!!window.late)
 await page.evaluate(()=>pick('b'))
 await page.waitForFunction(()=>document.querySelector('#value').textContent==='chosen')
 await page.evaluate(()=>late())
 await page.waitForFunction(()=>document.querySelector('#run').textContent==='completed 2'&&log.filter(x=>x.path==='workspace').length>=5)
 assert.equal(await page.locator('#value').textContent(),'chosen')
 const stats=await page.evaluate(()=>({reads:log.filter(x=>x.path==='workspace').length,renders,
   runRequests:log.filter(r=>r.path.startsWith('runs/')).map(r=>r.path)}))
 assert.equal(stats.renders,2)
 assert.deepEqual(stats.runRequests,['runs/sample/events?after=0&snapshot=1','runs/sample/events?after=1&snapshot=1'])
 // Simulate a hidden view, then refocus. The refresh should occur once.
 const count=await page.evaluate(()=>{
   Object.defineProperty(document,'hidden',{value:false,configurable:true})
   const before=log.length
   document.dispatchEvent(new Event('visibilitychange'))
   return log.length-before
 })
 assert.equal(count,1)
 assert.deepEqual(errors,[])
 await mkdir(root+'../.runtime',{recursive:true})
 await writeFile(root+'../.runtime/v1-poll.json',JSON.stringify({...result,...stats,refocusReads:count},null,2))
 console.log('PASS IPC',result,stats)
}finally{await browser.close()}
