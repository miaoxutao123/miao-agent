import {useEffect,useRef,useState} from 'react'
import {invoke} from '@tauri-apps/api/core'
import {ArrowDownToLine,Check,ChevronRight,Layers3,LoaderCircle,PlugZap,Plus,RotateCw,Search,SlidersHorizontal,Trash2,X} from 'lucide-react'
import {defaultBridge,type HTTPBridge} from './bridge'
import './gateway-setup.css'

const protocols={
  auto:'自动识别',
  openai_chat:'Chat Completions',
  openai_responses:'Responses',
  anthropic_messages:'Messages 兼容',
  gemini_generate:'Gemini GenerateContent',
  ollama_chat:'Ollama Chat',
  custom:'自定义 HTTP JSON'
}
type Protocol=keyof typeof protocols
type Profile={
  alias:string;base_url:string;model:string;protocol:Protocol;bridge?:HTTPBridge
  tools:boolean;vision:boolean;proxy:string;window_tokens:number;max_inflight:number
}
type Saved=Profile&{has_key:boolean}
type Result={
  ok:boolean;message?:string;active:string;profiles:Saved[];models?:string[];added?:string[]
  active_session?:string;can_relaunch?:boolean;protocol?:Protocol;base_url?:string
}
type Action='list'|'save'|'add_models'|'delete'|'disable'|'activate'|'test'|'models'
type Confirmation='delete'|'relaunch'
const empty:Profile={alias:'',base_url:'',model:'',protocol:'auto',tools:true,vision:false,window_tokens:65536,max_inflight:1,proxy:''}
const notices:Partial<Record<Action,string>>={save:'已保存配置',activate:'已切换默认模型',disable:'已取消默认模型',delete:'已删除配置'}
const base=(s:string)=>s.trim().replace(/\/+$/,'')
function validURL(value:string){
  if(!URL.canParse(value))return false
  const u=new URL(value)
  return ['http:','https:'].includes(u.protocol)&&!u.username&&!u.password&&!/[?#]/.test(value)
}

function BridgeFields({value,update}:{value:HTTPBridge;update:(next:HTTPBridge)=>void}){
  function input(key:keyof HTTPBridge,title:string){
    return <label>{title}<input autoComplete="off" spellCheck={false} value={value[key]} onChange={e=>update({...value,[key]:e.target.value})}/></label>
  }
  return <details className="gw-more" open>
    <summary>自定义请求模板</summary>
    <p>仅支持文字。路径相对于 API Base。密钥只填在 API Key 栏。</p>
    {input('path','请求路径')}
    <div className="row">{input('auth_header','认证头')}{input('auth_prefix','认证前缀')}</div>
    <label>请求体 JSON<textarea value={value.body} spellCheck={false} autoComplete="off" rows={5}
      onChange={e=>update({...value,body:e.target.value})}/></label>
    <p>可用占位符为 "$model"、"$messages"、"$prompt"（最后一条用户消息）和 "$max_tokens"。</p>
    {input('result_path','回复字段路径')}
    {input('models_path','模型列表路径（手动输入时可留空）')}
    {input('models_field','模型 ID 字段路径')}
  </details>
}

export function GatewaySetup({demo,close}:{demo:boolean;close:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null),password=useRef<HTMLInputElement>(null)
  const [data,snapshot]=useState<Result>()
  const [current,select]=useState<Saved>(),[adding,append]=useState(false)
  const [draft,setDraft]=useState(empty)
  const [clear,clearKey]=useState(false),[activate,asDefault]=useState(true)
  const [models,catalog]=useState<string[]>([]),[ask,confirm]=useState<Confirmation>()
  const [picked,pick]=useState<string[]>([]),[query,search]=useState('')
  const [busy,run]=useState<Action|'relaunch'>(),[error,fail]=useState(''),[note,tell]=useState('')
  const rows=data?.profiles||[]
  const editing=!!current&&!adding
  const isActive=editing&&current.alias===data?.active
  const moved=!!current?.has_key&&(base(current.base_url)!==base(draft.base_url)||current.proxy!==draft.proxy.trim()||
    current.protocol!==draft.protocol||JSON.stringify(current.bridge)!==JSON.stringify(draft.bridge))
  const custom=draft.protocol==='custom'
  const term=query.trim()
  const available=Array.from(new Set([...models,...picked]))
  const matches=term?available.filter(name=>name.toLowerCase().includes(term.toLowerCase())):available
  const manual=term&&!available.includes(term)
  const chosen=(!picked.length&&manual)?[term]:picked
  const model=chosen[0]||''
  function clearStatus(){tell('');fail('');confirm(undefined)}
  function resetSecret(){
    if(password.current)password.current.value=''
    clearKey(false);catalog([])
  }
  function edit(item?:Saved){
    resetSecret();clearStatus();select(item);append(false);asDefault(!item);search('')
    if(item){
      const {has_key,...fields}=item
      setDraft(fields);pick([fields.model])
    }else{setDraft(empty);pick([])}
  }
  function change(fields:Partial<Profile>){
    if(fields.base_url!==undefined||fields.proxy!==undefined)resetSecret()
    if(fields.protocol!==undefined||fields.bridge!==undefined)catalog([])
    if(fields.protocol==='custom')Object.assign(fields,{tools:false,vision:false,bridge:defaultBridge})
    else if(fields.protocol&&custom)Object.assign(fields,{tools:true,bridge:undefined})
    setDraft(prev=>({...prev,...fields}))
    clearStatus()
  }
  function choose(name:string){
    if(!name)return
    clearStatus();search('')
    pick(prev=>editing?[name]:prev.includes(name)?prev.filter(n=>n!==name):[...prev,name])
  }
  function profile(action:Action){
    const p={...draft,alias:draft.alias.trim(),base_url:base(draft.base_url),model,proxy:draft.proxy.trim()}
    if(!validURL(p.base_url))return fail('请输入完整的 HTTP 或 HTTPS 服务地址。密钥请单独填到 API Key 栏。')
    if(p.proxy&&!validURL(p.proxy))return fail('请检查代理地址。地址不能包含凭据、参数或片段。')
    if(action!=='models'&&!model)return fail('请选择模型，或手动输入模型名称。')
    if(p.alias&&!/^[a-z0-9][a-z0-9_.-]{0,63}$/i.test(p.alias))return fail('别名需以字母或数字开头，最多 64 位，可用英文、数字和 - _ .')
    if(!current&&rows.some(row=>row.alias===p.alias))return fail('这个别名已被使用。请从已保存的配置继续添加，或换一个别名。')
    if(!Number.isInteger(p.window_tokens)||p.window_tokens<1024||p.window_tokens>2097152)return fail('上下文窗口可设为 1024 至 2097152 个 Token。')
    if(!Number.isInteger(p.max_inflight)||p.max_inflight<1||p.max_inflight>32)return fail('并发上限可设为 1 至 32。')
    const key=password.current?.value.trim()
    if(moved&&!clear&&!key)return fail('地址、代理或协议已变更，请重新输入密钥或取消密钥复用。')
    if(custom&&action==='models'&&!p.bridge?.models_path)return fail('请填写模型列表路径，或直接输入模型名称。')
    return {...p,...(clear?{api_key:''}:key?{api_key:key}:{})}
  }
  async function request(action:Action){
    if(busy)return
    clearStatus()
    const form=['test','models','save','add_models'].includes(action)
    const fields=form?profile(action):undefined
    if(form&&!fields)return
    const request=form?{action,profile:fields,...(action==='save'?{activate:isActive||activate}:action==='add_models'?{models:chosen,activate}:{})}:
      action==='list'?{action}:{action,alias:current?.alias}
    run(action)
    try{
      const result=await invoke<Result>('gateway_setup',{request})
      if(!result.ok){fail(result.message||'未完成，请检查配置后重试。');return}
      if(action==='models'){
        const names=result.models||[]
        catalog(names);search('')
        if(draft.protocol==='auto'&&result.protocol){
          const detected=result.base_url
          const sameHost=detected&&validURL(detected)&&new URL(detected).origin===new URL(draft.base_url).origin
          setDraft({...draft,protocol:result.protocol,base_url:sameHost?detected:draft.base_url})
        }
        if(names.length&&matchMedia('(max-width:690px)').matches)
          requestAnimationFrame(()=>dialog.current?.querySelector('.gw-choices')?.scrollIntoView({block:'start'}))
        tell(names.length?'已获取 '+names.length+' 个模型。':'没有可用的模型列表，可手动输入模型名称。')
      }else if(action==='test'){
        tell(result.message||'连接测试通过。')
      }else{
        snapshot(result)
        const available=result.profiles
        const selected=action==='add_models'?result.added?.[0]:action==='list'||action==='delete'?result.active:current?.alias
        edit(available.find(row=>row.alias===selected)||available[0])
        const message=action==='add_models'?(result.message||'已添加 '+(result.added?.length??chosen.length)+' 个模型'):notices[action]
        if(message)tell(message+'。重启后生效，当前窗口保持原配置。')
      }
    }catch(e){fail(typeof e==='string'?e:'无法连接本机模型网关。请检查桌面应用是否完整。')}
    finally{run(undefined)}
  }
  async function relaunch(){
    if(busy)return
    run('relaunch');clearStatus()
    try{
      await invoke('gateway_relaunch')
      tell('正在重启 Miao…')
    }catch(e){
      fail(typeof e==='string'?e:'重启未完成。请保存草稿，关闭窗口后重新启动。')
      run(undefined)
    }
  }
  useEffect(()=>{dialog.current?.showModal();void request('list')},[])
  function dismiss(){
    if(ask){confirm(undefined);return}
    if(password.current)password.current.value=''
    close()
  }
  const active=data?.active_session||(demo?'离线演示':'启动配置')
  return <dialog className="gateway" aria-label="模型与 API" ref={dialog} onCancel={e=>{e.preventDefault();dismiss()}}>
    <div className="gateway-head row">
      <SlidersHorizontal/><h2 className="grow">模型与 API</h2>
      {!!rows.length&&<>
        <select aria-label="已保存的模型" value={current?.alias||''} disabled={!!busy}
          onChange={e=>edit(rows.find(r=>r.alias===e.target.value))}>
          <option value="">新建连接</option>
          {rows.map(r=><option key={r.alias} value={r.alias}>{r.alias} · {r.model}{data?.active===r.alias?'（默认）':''}</option>)}
        </select>
        <button aria-label="新建连接" title="新建连接" disabled={!!busy} onClick={()=>edit()}><Plus/></button>
      </>}
      <button aria-label="关闭模型设置" onClick={dismiss}><X/></button>
    </div>
    {!data?<div className="gw-empty" role="status">{error||'正在读取配置…'}
      {error&&<button className="outline" onClick={()=>request('list')}>重新读取</button>}</div>:
    <>
      <div className="gw-state row">
        <span className="cut" title={active}>当前 <b>{active}</b></span><ChevronRight/>
        <span className="cut" title={data.active}>下次启动 <b>{data.active||'自动选择'}</b></span>
        {data.can_relaunch&&<button disabled={!!busy} onClick={()=>confirm('relaunch')}><RotateCw/>重启应用</button>}
      </div>
      <div className="gw-layout" key={current?.alias||''}>
        <fieldset className="gw-form" disabled={!!busy}>
          <h3>服务连接</h3>
          <label>API Base<input type="url" value={draft.base_url} autoComplete="off" spellCheck={false} placeholder="https://api.example.com/v1" onChange={e=>change({base_url:e.target.value})}/></label>
          <label>代理地址（选填）<input aria-label="代理地址" value={draft.proxy} autoComplete="off" spellCheck={false} onChange={e=>change({proxy:e.target.value})} placeholder="留空直连"/></label>
          <div className="gw-credentials">
            <label htmlFor="gw-password">API Key</label>
            {current?.has_key&&<label className="gw-check">
              <input type="checkbox" checked={clear} onChange={e=>{resetSecret();clearKey(e.target.checked);clearStatus()}}/>{editing?'清除原密钥':'不使用原密钥'}
            </label>}
          </div>
          <input id="gw-password" type="password" ref={password} disabled={clear} autoComplete="new-password" spellCheck={false}
            onChange={()=>{clearStatus();catalog([])}} placeholder={clear?'不使用密钥':moved?'连接已变更，请重新输入':current?.has_key?'已保存，留空保留原密钥':'无需认证时可留空'}/>
          <label>协议<select aria-label="协议" value={draft.protocol} onChange={e=>change({protocol:e.target.value as Protocol})}>
            {Object.entries(protocols).map(([key,name])=><option key={key} value={key}>{name}</option>)}
          </select></label>
          {custom&&<BridgeFields value={draft.bridge||defaultBridge} update={bridge=>change({bridge})}/>}
          <button className="gw-pull outline" onClick={()=>request('models')}>
            {busy==='models'?<LoaderCircle/>:<ArrowDownToLine/>}{busy==='models'?'拉取中…':'拉取模型列表'}
          </button>
          <details className="gw-more">
            <summary>高级设置</summary>
            <div className="row">
              <label>上下文窗口<input type="number" min={1024} max={2097152} value={draft.window_tokens||''} onChange={e=>change({window_tokens:Number(e.target.value)})}/></label>
              <label>并发上限<input type="number" min={1} max={32} value={draft.max_inflight||''} onChange={e=>change({max_inflight:Number(e.target.value)})}/></label>
            </div>
            <div className="row">
              <label className="gw-check"><input type="checkbox" disabled={custom} checked={draft.tools} onChange={e=>change({tools:e.target.checked})}/>工具调用</label>
              <label className="gw-check"><input type="checkbox" disabled={custom} checked={draft.vision} onChange={e=>change({vision:e.target.checked})}/>图像输入</label>
            </div>
          </details>
        </fieldset>
        <fieldset className="gw-choices" disabled={!!busy}>
          <div className="row gw-heading">
            <h3 className="grow">{editing?'编辑模型':'选择模型'}</h3>
            {editing?<button onClick={()=>{append(true);pick([]);search('');asDefault(false);clearStatus()}}><Plus/>继续添加</button>:
              adding&&<button onClick={()=>edit(current)}>返回编辑</button>}
          </div>
          <div className="gw-search row">
            <Search/><input className="grow" aria-label="模型名称" placeholder="搜索或输入模型名称" autoComplete="off" spellCheck={false}
              value={query} onChange={e=>{search(e.target.value);clearStatus()}}
              onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing&&term)choose(term)}}/>
            {term&&<button aria-label="清空模型搜索" onClick={()=>search('')}><X/></button>}
          </div>
          {manual&&<button className="gw-new" onClick={()=>choose(term)}><Plus/><span className="cut">{editing?'使用':'选中'}「{term}」</span></button>}
          {available.length>0?<div className="gw-options">
            {!editing&&<div className="gw-count row"><span className="grow">已选 {picked.length} / {available.length}</span>
              <button disabled={!matches.length} onClick={()=>{pick(Array.from(new Set([...picked,...matches])));search('');clearStatus()}}>全选{term?'匹配项':''}</button>
              <button disabled={!picked.length} onClick={()=>{pick([]);clearStatus()}}>清空</button>
            </div>}
            <div className="gw-scroll">
              {matches.map(name=><label key={name} className="gw-option">
                <input type={editing?'radio':'checkbox'} name={editing?'gw-current':undefined} aria-label={name} checked={picked.includes(name)} onChange={()=>choose(name)}/>
                <span className="grow cut" title={name}>{name}</span>
                {!editing&&name===model&&activate&&<small>默认</small>}
                {editing&&picked.includes(name)&&<Check/>}
              </label>)}
              {!matches.length&&<p>列表中未找到匹配项，可以直接输入完整的模型名称。</p>}
            </div>
          </div>:<div className="gw-empty">
            <Layers3/><b>从服务获取模型</b>
            <p>填写连接信息并拉取列表，可一次添加多个模型。也可以在上方手动输入名称。</p>
          </div>}
          {editing&&<div className="row gw-edit">
            <button onClick={()=>request(isActive?'disable':'activate')}>{isActive?'取消默认':'设为默认'}</button>
            <button className="gw-remove" onClick={()=>confirm('delete')}><Trash2/>删除配置</button>
          </div>}
          <p className="gw-hint">密钥由本机网关管理。测试仅向所填服务发送简短示例，可能收费。</p>
        </fieldset>
      </div>
      {ask?<div className="gw-confirm row">
        <span className="grow">{ask==='delete'?'删除配置「'+current?.alias+'」及其密钥？':'重启将关闭当前窗口，未发送的草稿会丢失。'}</span>
        <button onClick={()=>confirm(undefined)}>取消</button>
        {ask==='delete'?<button className="gw-remove" onClick={()=>request('delete')}>确认删除</button>:
          <button className="primary" onClick={relaunch}>确认重启</button>}
      </div>:<>
        {(error||note)&&<div className={'gw-result'+(error?' gw-error':'')} role={error?'alert':'status'}>{error||note}</div>}
        <div className="gw-controls row">
          <div className="grow">{!editing&&<label className="gw-check"><input type="checkbox" disabled={!!busy} checked={activate} onChange={e=>asDefault(e.target.checked)}/>首选模型设为默认</label>}</div>
          <button className="outline" title={model?'测试 '+model:'请先选择一个模型'} disabled={!!busy||!model} onClick={()=>request('test')}>{busy==='test'?<LoaderCircle/>:<PlugZap/>}测试连接</button>
          <button className="primary" disabled={!!busy||!model} onClick={()=>request(editing?'save':'add_models')}>
            {busy==='save'||busy==='add_models'?'保存中…':editing?'保存配置':chosen.length>1?'添加 '+chosen.length+' 个模型':'添加模型'}
          </button>
        </div>
      </>}
    </>}
  </dialog>
}
