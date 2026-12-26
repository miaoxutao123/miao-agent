// A detached media node can keep playing after switching sources or workspaces.
function stopOnDetach(element:HTMLMediaElement|null){
  if(element)return ()=>element.pause()
}
export function MediaPreview({mime,src,alt}:{mime:string;src:string;alt:string}){
  if(mime==='audio/wav')return <audio ref={stopOnDetach} controls src={src}/>
  if(mime==='video/mp4')return <video ref={stopOnDetach} controls src={src}/>
  return <img src={src} alt={alt}/>
}
