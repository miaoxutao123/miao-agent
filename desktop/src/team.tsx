import {X} from 'lucide-react'
import {Models,TeamModels,modelLabel} from './api'

type Props={models:Models;value?:TeamModels;change:(next?:TeamModels)=>void;disabled:boolean}

export function TeamRouting({models,value,change,disabled}:Props){
  const {planner,workers=[]}=value||{}
  function save(next:string|undefined,list:string[]){
    change(next||list.length?{...(next?{planner:next}:{}),...(list.length?{workers:list}:{})}:undefined)
  }
  return <details className="team-routing">
    <summary>团队模型　<small>{value?'规划 '+(planner||'跟随主模型')+' · 成员 '+(workers.join(' → ')||'跟随主模型'):'跟随主模型'}</small></summary>
    <fieldset disabled={disabled}>
      <div className="row">
        <label>规划
          <select aria-label="团队规划模型" value={planner||''} onChange={e=>save(e.target.value,workers)}>
            <option value="">跟随主模型</option>
            {Object.entries(models).filter(([,m])=>m.tools).map(([name,m])=>
              <option value={name} key={name}>{modelLabel(name,m)}</option>)}
          </select>
        </label>
        <label>成员
          <select aria-label="添加团队成员模型" disabled={workers.length>=4} value=""
            onChange={e=>save(planner,[...workers,e.target.value])}>
            <option value="" disabled>{workers.length===4?'已选 4 项':'按顺序添加…'}</option>
            {Object.entries(models).map(([name,m])=>
              <option key={name} value={name}>{modelLabel(name,m)}{m.tools?'':' · 仅文本'}</option>)}
          </select>
        </label>
        {value&&<button onClick={()=>change()}>重置</button>}
      </div>
      {!!workers.length&&<div className="row">{workers.map((name,i)=>
        <button key={i} className="worker-slot" aria-label={'移除成员模型 '+(i+1)}
          onClick={()=>save(planner,workers.filter((_,j)=>i!==j))}>{i+1} · {name}<X/></button>)}
      </div>}
      <small>规划需工具支持。成员按顺序循环分配，纯文本成员无法访问文件。</small>
    </fieldset>
  </details>
}
