import {useId} from 'react'

export type GraphNode={id:string;title:string;caption:string;state?:string;selected?:boolean;open?:()=>void}
export type Edge={from:string;to:string;dim?:boolean}
type Point={x:number;y:number}

// Coordinates span a complete layer so sparse branches stay centred.
export function Flowchart({columns,edges,label,connect}:{columns:GraphNode[][];edges:Edge[];label:string;connect?:(from:string,to:string)=>void}){
  const marker=useId()
  const width=columns.length*180,height=Math.max(...columns.map(c=>c.length))*74
  const positions=new Map<string,Point>()
  columns.forEach((column,i)=>column.forEach((node,j)=>{
    positions.set(node.id,{x:180*i+90,y:(j+.5)*height/column.length})
  }))
  return <div className="flow" aria-label={label} role="group">
    <div className="canvas" style={{height,minWidth:width}}>
      <svg viewBox={'0 0 '+width+' '+height} preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <marker id={marker} viewBox="0 0 8 8" refX={7} refY={4} markerWidth={6} markerHeight={6} orient="auto">
            <path d="M0 0 L8 4 L0 8 Z" fill="currentColor"/>
          </marker>
        </defs>
        {edges.map(({from,to,dim},i)=>{
          const a=positions.get(from)!,b=positions.get(to)!
          const mid=(a.x+b.x)/2
          return <path key={i} opacity={dim ? .13 : 1} d={'M '+(a.x+72)+' '+a.y+' C '+mid+' '+a.y+' '+mid+' '+b.y+' '+(b.x-73)+' '+b.y}
            fill="none" stroke="currentColor" markerEnd={'url(#'+marker+')'}/>
        })}
      </svg>
      {columns.flat().map(node=>{
        const p=positions.get(node.id)!
        return <button type="button" draggable={!!connect} onDragStart={e=>e.dataTransfer.setData('application/x-task',node.id)}
          onDragOver={e=>{if(connect&&e.dataTransfer.types.includes('application/x-task'))e.preventDefault()}}
          onDrop={e=>{e.preventDefault();connect?.(e.dataTransfer.getData('application/x-task'),node.id)}}
          className={'vertex '+(node.state||'')} key={node.id} style={{
          left:100*p.x/width+'%',top:p.y,width:14400/width+'%'
        }} disabled={!node.open} aria-pressed={node.selected} title={node.title+' · '+node.caption} onClick={node.open}>
          <b className="cut">{node.title}</b><small className="cut">{node.caption}</small>
        </button>
      })}
    </div>
  </div>
}
