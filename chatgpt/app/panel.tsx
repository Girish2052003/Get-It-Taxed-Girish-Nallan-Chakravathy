"use client"
import {useEffect,useRef,useState} from "react"
import {Monitor,MessageSquare,Check,LockKeyhole,Copy,ShieldCheck,ArrowRight,Power,LoaderCircle} from "lucide-react"
import catalog from "../worker/catalog.json"

const promptText="Use Get It Taxed Chat to check my connected app version and list my audit modes. Don’t change anything."
const pause=(ms:number)=>new Promise(resolve=>setTimeout(resolve,ms))
type Phase="setup"|"ready"|"connecting"|"linked"|"error"|"ended"
type PC={port:number,bearer:string,session:string}
async function local(pc:PC,route:"ping"|"call"|"stop",data:unknown={}){
  const res=await fetch("http://127.0.0.1:"+pc.port+"/v1/"+route,{
    method:"POST",headers:{"Content-Type":"application/json","Authorization":"Bearer "+pc.bearer},
    body:JSON.stringify(data),credentials:"omit",redirect:"error",referrerPolicy:"no-referrer",
    cache:"no-store",signal:AbortSignal.timeout(route==="call"?305000:route==="ping"?30000:4000)
  })
  if(!res.ok) throw Error()
  return res.json() as Promise<{version:string,ok:boolean,error?:string,result?:unknown}>
}
export default function Panel({account,email,signIn}:{account:string,email:string,signIn:string}){
  const [phase,setPhase]=useState<Phase>("setup")
  const [status,setStatus]=useState("")
  const [copied,setCopied]=useState(false)
  const [host,setHost]=useState("")
  const [version,setVersion]=useState("")
  const [count,setCount]=useState(0)
  const target=useRef<PC|null>(null)
  const live=useRef<PC|null>(null)
  async function cloud(pc:PC,action:string,extra:Record<string,unknown>={}){
    // Never include the local bearer or port in the cloud payload.
    const res=await fetch("/api/link",{method:"POST",credentials:"same-origin",mode:"same-origin",redirect:"error",
      cache:"no-store",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({account,session:pc.session,action,...extra}),
      keepalive:action==="stop",signal:AbortSignal.timeout(10000)})
    if(!res.ok) throw Error()
    return res.json() as Promise<{job?:{id:string,name:string,arguments:Record<string,unknown>}}>
  }
  useEffect(()=>{
    setHost(location.origin)
    const parts=/^#bridge=(\d{1,5})\.([A-Za-z0-9_-]{43})$/.exec(location.hash)
    if(location.hash) history.replaceState(null,"",location.pathname)
    if(parts && Number(parts[1])>=1024 && Number(parts[1])<=65535 && window.self===window.top && account){
      target.current={port:Number(parts[1]),bearer:parts[2],session:crypto.randomUUID()}
      setPhase("ready")
    }
    const leave=()=>{
      const pc=live.current
      live.current=target.current=null
      if(pc) {void cloud(pc,"stop").catch(()=>{}); void local(pc,"stop").catch(()=>{})}
      setPhase("ended")
    }
    window.addEventListener("pagehide",leave)
    return ()=>window.removeEventListener("pagehide",leave)
  },[account])
  function stop(error=false){
    const pc=live.current
    live.current=target.current=null
    if(pc){void cloud(pc,"stop").catch(()=>{}); void local(pc,"stop").catch(()=>{})}
    setPhase(error?"error":"ended")
  }
  async function connect(){
    const pc=target.current
    if(!pc || live.current || !account) return
    live.current=pc
    setPhase("connecting")
    let timer:ReturnType<typeof setInterval>|undefined
    try {
      await cloud(pc,"check")
      if(live.current!==pc)return
      const first=await local(pc,"ping")
      if(live.current!==pc)return
      await cloud(pc,"open",{version:first.version})
      if(live.current!==pc){void cloud(pc,"stop").catch(()=>{});return}
      setVersion(first.version)
      setPhase("linked")
      setStatus("Waiting for your first request")
      // Heartbeats run even while the desktop is waiting for a local approval.
      let busy=false
      timer=setInterval(async()=>{
        if(live.current!==pc){clearInterval(timer);return}
        if(busy)return
        busy=true
        try {
          await cloud(pc,"heartbeat")
          if(live.current===pc) await local(pc,"ping")
        } catch {if(live.current===pc) stop(true)}
        finally{busy=false}
      },12000)
      while(live.current===pc){
        const {job}=await cloud(pc,"poll")
        if(live.current!==pc)break
        if(!job){await pause(2200); continue}
        if(!catalog.some(t=>t.name===job.name))throw Error()
        setStatus("Running "+job.name.replace("get_it_taxed_","")+" on your PC")
        let payload
        try {payload=await local(pc,"call",{id:job.id,name:job.name,arguments:job.arguments})}
        catch {payload={ok:false,error:"Check desktop activity before repeating a change."}}
        if(live.current!==pc)break
        if(new TextEncoder().encode(JSON.stringify(payload)).length>380000) payload={ok:false,error:"Response too large. Check desktop activity before repeating any change."}
        await cloud(pc,"reply",{id:job.id,payload})
        setCount(c=>c+1)
        setStatus(payload.ok?"Latest request completed":"Latest request needs attention on your PC")
      }
    } catch {if(live.current===pc)stop(true)}
    finally{clearInterval(timer)}
  }
  const linked=phase==="linked"
  const connecting=phase==="connecting"
  const invite=phase==="ready"||connecting
  return <>
    <section>
      <div className="left">
        <div className={"diagram "+(linked?"active":"")} aria-hidden>
          <div><Monitor/></div><i/><span><ShieldCheck size={19}/></span><i/><div><MessageSquare/></div>
        </div>
        <div aria-live="polite">
          <div className={"badge "+phase}><b/>{({setup:"Setup",ready:"Ready to connect",connecting:"Connecting",linked:"Connected",ended:"Session ended",error:"Connection lost"})[phase]}</div>
          <h1>{linked?"Your PC is connected":invite?"Connect this PC?":phase==="error"?"Reconnect your PC":phase==="ended"?"Session closed":"Connect your Windows PC"}</h1>
          {linked ? <><p>Keep this tab and Get It Taxed open. You can now use a regular ChatGPT conversation on a supported device.</p>
            <div className="activity"><strong>Get It Taxed {version} · {count} {count===1?"request":"requests"}</strong>{status}</div></>
            :invite ? <p>This account can read private results and make changes through the access you approved in Get It Taxed. Check the email below before connecting.</p>
            :<p>{phase==="error"?"Check that Get It Taxed is running. Allow local network access in this PC’s browser if asked. Check activity before repeating a change.":phase==="ended"?"To use ChatGPT again, start another session in the Windows app.":"Start a session in Get It Taxed on the PC that holds your files. The app opens a secure tab for this account."}</p>}
        </div>
        {email ? <div className="identity"><LockKeyhole size={15}/><span>{email}</span></div> : <a className="button" href={signIn} target="_top">Sign in with ChatGPT <ArrowRight size={17}/></a>}
        {email && host && !linked && !invite && <div className="accountUrl"><strong>Your plugin site</strong><span>{host}</span><button className="copy" onClick={async()=>{try{await navigator.clipboard.writeText(host);setCopied(true);setTimeout(()=>setCopied(false),2200)}catch{setCopied(false)}}}>{copied?<Check size={16}/>:<Copy size={16}/>}{copied?"Copied":"Copy site URL for Windows"}</button></div>}
        {invite && <button onClick={connect} disabled={connecting}>{connecting?<><LoaderCircle className="spin" size={18}/>Connecting…</>:<>Connect this PC <ArrowRight size={18}/></>}</button>}
        {(linked||connecting) && <button className="stop" onClick={()=>stop()}><Power size={17}/>Stop session</button>}
      </div>
      <div className="right">
        <h2>{linked?"Try it in ChatGPT":"How to get connected"}</h2>
        <ol>
          {!linked && <li><div><strong>Open Get It Taxed 0.9.1 or later</strong><p>On Windows, choose <em>Connect to ChatGPT</em>. If you haven’t paired yet, choose <em>Allow app access</em>.</p></div></li>}
          {!linked && <li><div><strong>Start ChatGPT session</strong><p>Choose <em>Connect this PC</em> in the tab that opens. Allow local network access if asked. If sign-in interrupted setup, choose <em>Reopen chat tab</em> in the app.</p></div></li>}
          <li><div><strong>Select Get It Taxed Chat</strong><p>In a new chat on this account, select the private plugin. If needed, install it under Plugins → Personal → Created by you.</p></div></li>
          {linked && <li><div><strong>Send this first message</strong><p className="prompt">{promptText}</p><button className="copy" onClick={async()=>{try{await navigator.clipboard.writeText(promptText);setCopied(true);setTimeout(()=>setCopied(false),2200)}catch{setCopied(false)}}}>{copied?<Check size={16}/>:<Copy size={16}/>}{copied?"Copied":"Copy message"}</button></div></li>}
        </ol>
      </div>
    </section>
    <footer><ShieldCheck size={18}/><span>Requests and replies pass through your private ChatGPT site and are encrypted while queued. Sessions end after 15 minutes without a desktop tool call or 4 hours in total. You can stop access in the Windows app at any time.</span></footer>
  </>
}
