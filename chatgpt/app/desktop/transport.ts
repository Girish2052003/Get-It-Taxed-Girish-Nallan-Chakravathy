// The private Site supplies identity. Windows holds the local credential.
// No request to the Site carries the loopback address, bearer or audit paths
// outside the existing encrypted tool request/reply protocol.
type Fields = Record<string,unknown>
type Job = {id:string,name:string,arguments:Fields}
type Reply = {job?:Job}
type Payload = {ok:boolean,version?:string,error?:string,result?:unknown}
type Signal = "online"|"offline"|"reauth"|"stopped"
type Options = {
  cloud:(action:string,extra?:Fields)=>Promise<Reply>
  local:(route:"ping"|"call",data:Fields)=>Promise<Payload>
  signal:(state:Signal)=>void
  tools:readonly string[]
  now:()=>number
}
export class LinkError extends Error {
  readonly status:number
  constructor(status:number){super("Private session unavailable"); this.status=status}
}
export function desktopTransport({cloud,local,signal,tools,now}:Options){
  // Transport liveness and retries do not measure grant lifetime or usage.
  let running=false,connected=false,opened=false,starting=false,working=false
  let nextAttempt=0, backoff=2000, nextProbe=0, auto=true
  let pending:{id:string,payload:Payload}|undefined
  let last:Signal|undefined
  function notify(s:Signal){if(s!==last||s==="online"){last=s;signal(s)}}
  function stop(reason:Signal="stopped",release=false){
    running=false
    connected=false
    pending=undefined
    if(release) void cloud("stop").catch(()=>{})
    notify(reason)
  }
  function failed(e:unknown,phase:"probe"|"work"){
    if(!running)return
    if(e instanceof LinkError){
      if(e.status===401||e.status===403){stop("reauth");return}
      // A poll can cross the relay's freshness limit during standby.
      // Recheck the same session after backoff. Only a failed refresh
      // establishes that this desktop has lost its slot.
      if(e.status===410&&phase==="probe"){stop();return}
    }
    connected=false
    nextAttempt=now()+backoff
    backoff=Math.min(backoff*2,30000)
    notify("offline")
  }
  async function send(){
    const message=pending
    if(!message||!running||!connected)return
    try {await cloud("reply",message)}
    catch(e){
      // A reply already delivered, collected or expired never warrants
      // executing the command again. Other failures retry only the reply.
      if(!(e instanceof LinkError && e.status===410))throw e
    }
    if(message===pending)pending=undefined
  }
  async function work(){
    if(!running||!connected||working)return
    working=true
    try {
      if(pending){await send();return}
      const requested=now()
      const {job}=await cloud("poll")
      if(!running||!connected||!job)return
      if(!tools.includes(job.name)||typeof job.id!=="string"){stop("stopped",true);return}
      // WebView can suspend a fetch timeout while Windows sleeps. Once a
      // poll exceeds the relay's online window the slot may have changed.
      // Refuse that job, even if it arrived with a successful HTTP status.
      const age=now()-requested
      if(age<0||age>=25000){
        pending={id:job.id,payload:{ok:false,error:"The connection went stale before execution. Check desktop activity."}}
        await send()
        return
      }
      let payload:Payload
      try {payload=await local("call",{id:job.id,name:job.name,arguments:job.arguments})}
      catch {payload={ok:false,error:"Check desktop activity before repeating a change."}}
      if(!running)return
      if(new TextEncoder().encode(JSON.stringify(payload)).length>380000)
        payload={ok:false,error:"Result too large. Check desktop activity before repeating a change."}
      pending={id:job.id,payload}
      await send()
    } catch(e){failed(e,"work")}
    finally{working=false}
  }
  async function tick(){
    if(!running||starting)return
    if(!connected&&last==="offline"&&(!auto||now()<nextAttempt))return
    if(!connected||now()>=nextProbe){
      starting=true
      try {
        if(!connected)await cloud("check")
        if(!running)return
        const localPC=await local("ping",{})
        if(!running)return
        if(!localPC.version)throw Error()
        // Only the first attach can establish a slot. Recovery has to prove
        // the existing session is still current for this exact Site user.
        await cloud(opened?"refresh":"attach",{version:localPC.version})
        if(!running){void cloud("stop").catch(()=>{});return}
        opened=connected=true
        nextProbe=now()+10000
        backoff=2000
        notify("online")
      } catch(e){failed(e,"probe");return}
      finally{starting=false}
    }
    await work()
  }
  return {
    start(reconnect=true){if(running)return;auto=reconnect;running=true;return tick()},
    policy(reconnect:boolean){auto=reconnect},
    tick,stop
  }
}
