import {useMemo,useState} from 'react'
import {Columns2,Rows2} from 'lucide-react'
import {CopyText} from './markdown'

type Line={source:string;side:'plus'|'minus'|'hunk'|'context';left?:number;right?:number}

function parse(text:string){
  let l:number|undefined,r:number|undefined,remaining=0,added=0,removed=0
  const lines=text.split('\n').map((source):Line=>{
    const hunk=source.match(/^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/)
    if(hunk){
      l=Number(hunk[1]);r=Number(hunk[3])
      remaining=Number(hunk[2]??1)+Number(hunk[4]??1)
      return {source,side:'hunk'}
    }
    if(source.startsWith('diff ')||(!remaining&&(source.startsWith('--- ')||source.startsWith('+++ ')))){
      l=r=undefined;remaining=0
      return {source,side:'hunk'}
    }
    if(remaining)remaining-=source.startsWith(' ')?2:/^[+-]/.test(source)?1:0
    if(source.startsWith('-')){removed++;return {source,side:'minus',left:l!==undefined?l++:undefined}}
    if(source.startsWith('+')){added++;return {source,side:'plus',right:r!==undefined?r++:undefined}}
    if(l!==undefined&&r!==undefined&&source.startsWith(' '))return {source,side:'context',left:l++,right:r++}
    return {source,side:'hunk'}
  })
  return {lines,added,removed}
}

function Split({lines}:{lines:Line[]}){
  const rows=[]
  function cell(line:Line|undefined,left:boolean){
    return <span className={line?.side||'gap'} data-number={left?line?.left:line?.right}>{line?.source||' '}</span>
  }
  for(let i=0;i<lines.length;){
    const row=lines[i]
    if(row.side==='hunk'){rows.push(<span className="hunk" key={i++}>{row.source}</span>);continue}
    if(row.side==='context'){
      rows.push(<div key={i++}>{cell(row,true)}{cell(row,false)}</div>)
      continue
    }
    const minus=[],plus=[]
    while(lines[i]?.side==='minus')minus.push(lines[i++])
    while(lines[i]?.side==='plus')plus.push(lines[i++])
    for(let j=0;j<Math.max(minus.length,plus.length);j++){
      rows.push(<div key={i+'-'+j}>{cell(minus[j],true)}{cell(plus[j],false)}</div>)
    }
  }
  return <div className="patch split-patch" aria-label="左右对照">{rows}</div>
}

export function Patch({text}:{text:string}){
  const [split,set]=useState(false)
  const {lines,added,removed}=useMemo(()=>parse(text),[text])
  return <div className="patch-view">
    <div className="patch-tools">
      <b>+{added}</b><b>−{removed}</b>
      <button aria-pressed={!split} onClick={()=>set(false)}><Rows2/>统一</button>
      <button aria-pressed={split} onClick={()=>set(true)}><Columns2/>并排</button>
      <CopyText text={text} label="复制原始差异"/>
    </div>
    {split?<Split lines={lines}/>:<pre className="patch">{lines.map((line,i)=>
      <span className={line.side} key={i}>{line.source||' '}</span>)}</pre>}
  </div>
}
