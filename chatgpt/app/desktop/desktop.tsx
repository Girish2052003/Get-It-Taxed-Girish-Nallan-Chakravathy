"use client"

import {useEffect,useRef,useState} from "react"
import {ShieldCheck} from "lucide-react"
import {desktopTransport,LinkError} from "./transport"
import catalog from "../../worker/catalog.json"

type Host={
  addEventListener:(name:"message",fn:(e:MessageEvent)=>void)=>void
  removeEventListener:(name:"message",fn:(e:MessageEvent)=>void)=>void
  postMessage:(message:unknown)=>void
}
type State="standalone"|"waiting"|"approve"|"online"|"offline"|"reauth"|"stopped"
type Payload={ok:boolean,version?:string,error?:string,result?:unknown}
export default function Desktop({account,email,signIn}:{account:string,email:string,signIn:string}){
  const [state,setState]=useState<State>("standalone")
  const approve=useRef(()=>{})
  useEffect(()=>{
    const host=(window as Window & {chrome?:{webview?:Host}}).chrome?.webview
    if(!host||window.self!==window.top)return
    let disposed=false,allowed=false
    const requests=new Map<string,(result?:Payload)=>void>()
    // A non-authorizing queue identifier survives an embedded page refresh.
    // The host checks the signed-in identity again on every document load.
    const key="get-it-taxed.queue."+account
    let session=crypto.randomUUID() as string
    try {
      session=sessionStorage.getItem(key)||session
      sessionStorage.setItem(key,session)
    } catch { /* Private profiles can disable session storage. */ }
    const identity=btoa(account.match(/../g)!.map(x=>String.fromCharCode(parseInt(x,16))).join(""))
    const bridge=desktopTransport({
      now:()=>Date.now(),tools:catalog.map(t=>t.name),
      async cloud(action,extra){
        const res=await fetch("/api/link",{method:"POST",credentials:"same-origin",mode:"same-origin",redirect:"manual",
          cache:"no-store",headers:{"Content-Type":"application/json"},keepalive:action==="stop",
          body:JSON.stringify({account:identity,session,action,...extra}),signal:AbortSignal.timeout(10000)})
        if(res.type==="opaqueredirect"||res.headers.get("content-type")?.includes("text/html"))throw new LinkError(401)
        if(!res.ok)throw new LinkError(res.status)
        return res.json()
      },
      local(route,data){
        return new Promise<Payload>((resolve,reject)=>{
          const id=crypto.randomUUID()
          // The native host owns call cancellation. Failure of an individual
          // ping ends its wait, never the saved pairing or the current audit.
          const timeout=route==="ping"?setTimeout(()=>requests.get(id)?.(),30000):undefined
          requests.set(id,result=>{
            clearTimeout(timeout)
            requests.delete(id)
            if(result)resolve(result);else reject(new Error("Desktop unavailable"))
          })
          host.postMessage({type:"desktop-call",id,route,data})
        })
      },
      signal(type){
        if(!disposed){setState(type);host.postMessage({type})}
      }
    })
    function message(e:MessageEvent){
      if(disposed||!e.data||typeof e.data!=="object")return
      const {type,id,ok,payload,autoReconnect}=e.data
      if(type==="approve"&&!allowed)setState("approve")
      if(type==="start"&&!allowed){allowed=true;setState("waiting");void bridge.start(autoReconnect!==false)}
      if(type==="policy")bridge.policy(autoReconnect!==false)
      if(type==="tick"&&allowed)void bridge.tick()
      if(type==="desktop-result"&&allowed)requests.get(id)?.(ok===true?payload:undefined)
      if(type==="stop"){
        allowed=false
        bridge.stop("stopped",true)
        try{sessionStorage.removeItem(key)}catch{}
      }
    }
    approve.current=()=>{setState("waiting");host.postMessage({type:"approved",account})}
    setState("waiting")
    host.addEventListener("message",message)
    host.postMessage({type:"ready",account,email})
    return ()=>{
      disposed=true
      host.removeEventListener("message",message)
      bridge.stop()
      for(const finish of requests.values())finish()
    }
  },[account,email])
  return <main className="desktop" aria-live="polite">
    <div className="account"><ShieldCheck size={21}/><strong>{email}</strong></div>
    {state==="approve"&&<><p>This account can control the app and receive private results within your approved access. You can pause or disconnect in Connections.</p>
      <button onClick={()=>approve.current()}>Connect this account</button></>}
    {state==="standalone"&&<p>Open Connections in Get It Taxed on Windows to link this PC.</p>}
    {state==="waiting"&&<p>Checking this PC and your private plugin…</p>}
    {state==="online"&&<p>Connected. You can close Chrome and use Get It Taxed Chat on this account.</p>}
    {state==="offline"&&<p>The connection was interrupted. Check your network and the connection settings in Windows.</p>}
    {state==="stopped"&&<p>This session ended or another PC is connected. Reconnect from Connections in Windows.</p>}
    {state==="reauth"&&<a href={signIn} target="_top" className="button">Sign in again with ChatGPT</a>}
  </main>
}
