import {createElement,Fragment,memo,useEffect,useState,type ReactNode} from 'react'
import {Check,Copy} from 'lucide-react'
import {marked,type Token,type MarkedToken} from 'marked'
import {common,createLowlight} from 'lowlight'
import type {RootContent} from 'hast'

const highlighter=createLowlight(common)

function spans(nodes:RootContent[]):ReactNode{
  return nodes.map((node,i)=>{
    if(node.type==='text')return node.value
    if(node.type==='element')return <span className={String(node.properties.className||'').replaceAll(',',' ')} key={i}>
      {spans(node.children)}
    </span>
    return null
  })
}

export const SourceCode=memo(function SourceCode({text,lang}:{text:string;lang:string}){
  return <code>{lang&&highlighter.registered(lang)?spans(highlighter.highlight(lang,text).children):text}</code>
})

export function CopyText({text,label}:{text:string;label:string}){
  const [notice,setNotice]=useState('')
  useEffect(()=>{
    if(!notice)return
    const reset=setTimeout(()=>setNotice(''),2000)
    return()=>clearTimeout(reset)
  },[notice])
  async function copy(){
    try{await navigator.clipboard.writeText(text);setNotice('已复制')}
    catch{setNotice('请手动复制')}
  }
  return <button type="button" aria-label={label} title={label} onClick={copy}>
    {notice==='已复制'?<Check/>:<Copy/>}{notice&&<small role="status">{notice}</small>}
  </button>
}

// Render only text and inert Markdown elements. No model-generated HTML, navigation or network loads.
function nodes(tokens:Token[]):ReactNode{
  return tokens.map((raw,key)=>{
    const t=raw as MarkedToken
    switch(t.type){
      case 'code':{
        const lang=t.lang?.split(/\s+/)[0].toLowerCase()||''
        return <div className="listing" key={key}>
          <div className="row spread"><span>{lang||'文本'}</span><CopyText text={t.text} label="复制代码"/></div>
          <pre><SourceCode lang={lang} text={t.text}/></pre>
        </div>
      }
      case 'heading':return createElement('h'+t.depth,{key},nodes(t.tokens))
      case 'paragraph':return <p key={key}>{nodes(t.tokens)}</p>
      case 'codespan':return <code key={key}>{t.text}</code>
      case 'strong':return <strong key={key}>{nodes(t.tokens)}</strong>
      case 'em':return <em key={key}>{nodes(t.tokens)}</em>
      case 'del':return <del key={key}>{nodes(t.tokens)}</del>
      case 'hr':return <hr key={key}/>
      case 'br':return <br key={key}/>
      case 'blockquote':return <blockquote key={key}>{nodes(t.tokens)}</blockquote>
      case 'list':{
        const items=t.items.map((item,i)=><li key={i}>
          {item.task&&(item.checked?'☑ ':'☐ ')}{nodes(item.tokens)}
        </li>)
        return t.ordered?<ol key={key} start={Number(t.start)}>{items}</ol>:<ul key={key}>{items}</ul>
      }
      case 'table':return <div className="md-table" key={key}><table>
        <thead><tr>{t.header.map((cell,i)=><th key={i} style={{textAlign:t.align[i]||'left'}}>{nodes(cell.tokens)}</th>)}</tr></thead>
        <tbody>{t.rows.map((row,r)=><tr key={r}>{row.map((cell,i)=>
          <td key={i} style={{textAlign:t.align[i]||'left'}}>{nodes(cell.tokens)}</td>)}</tr>)}</tbody>
      </table></div>
      case 'text':return t.tokens?<Fragment key={key}>{nodes(t.tokens)}</Fragment>:t.text
      case 'link':return <span key={key} className="md-ref">{nodes(t.tokens)}{t.text!==t.href&&' ('+t.href+')'}</span>
      case 'image':return t.raw
      case 'escape':return t.text
      case 'space':case 'def':return null
      default:return raw.raw
    }
  })
}

export const Formatted=memo(function Formatted({text}:{text:string}){
  return <div className="answer">{nodes(marked.lexer(text,{gfm:true,breaks:true}))}</div>
})
