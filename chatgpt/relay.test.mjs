import test from "node:test"
import assert from "node:assert/strict"
import {readFileSync} from "node:fs"
import {DatabaseSync} from "node:sqlite"
import {createHash,randomBytes,randomUUID} from "node:crypto"
import {routeChat} from "./worker/relay.ts"
import {spawn} from "node:child_process"
import {createInterface} from "node:readline"

const origin="https://get-it-taxed-chat.opalescentsaffron256.chatgpt.site"
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms))
const hash=s=>createHash("sha256").update(s).digest("base64")
const make=()=>{
  const db=new DatabaseSync(":memory:")
  db.exec(readFileSync(new URL("./drizzle/0000_absent_captain_flint.sql",import.meta.url),"utf8"))
  const env={ENVELOPE_KEY:randomBytes(32).toString("base64"),DB:{
    prepare:q=>({bind:(...args)=>({first:async()=>db.prepare(q).get(...args),run:()=>db.prepare(q).run(...args)})}),
    batch:async statements=>statements.map(s=>s.run())}}
  function send(path,body,user="a",headers={}){
    return routeChat(new Request(origin+path,{method:"POST",headers:{"Content-Type":"application/json",...(user?{"oai-authenticated-user-id":user}:{}),...headers},body:JSON.stringify(body)}),env)
  }
  async function rpc(method,params={},user="a"){
    const response=await send("/mcp",{jsonrpc:"2.0",method,id:22,params},user)
    return (await response.json()).result
  }
  const session=randomUUID()
  const link=(action,body={},user="a",s=session)=>send("/api/link",{action,session:s,account:hash(user),...body},user,{origin})
  async function call(tool,args={},user="a"){
    const result=await rpc("tools/call",{name:"get_it_taxed_"+tool,arguments:args},user)
    return {...JSON.parse(result.content[0].text),error:!!result.isError}
  }
  async function take(){
    for(let i=0;i<50;i++){
      const {job}=await (await link("poll")).json()
      if(job)return job
      await delay(50)
    }
    throw Error("No desktop work delivered")
  }
  return {db,env,session,send,rpc,link,call,take}
}
const versionMatch=readFileSync(new URL("../engine/getittaxed/__init__.py",import.meta.url),"utf8").match(/^__version__\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"\s*$/m)
assert.ok(versionMatch,"Expected an exact engine release version")
const version=versionMatch[1]
test("cloud discovery and account boundaries",async()=>{
  const {send,rpc,link,call,session,db}=make()
  assert.deepEqual((await rpc("server/discover",{},"")).supportedVersions,["2026-07-28"])
  assert.equal((await rpc("tools/list",{},"")).tools.length,8)
  assert.equal((await call("connection",{},"")).error,true)
  assert.equal((await call("connection")).linked,false)
  assert.equal((await send("/api/link",{action:"open",account:hash("a"),version,session},"a",{origin:"https://another.invalid"})).status,403)
  assert.equal((await send("/mcp",{},"a",{origin})).status,403)
  assert.equal((await link("open",{version,account:hash("b")})).status,403)
  assert.equal((await link("check")).status,200)
  assert.equal((await call("connection")).linked,false)
  assert.equal((await link("open",{version})).status,200)
  assert.equal((await link("heartbeat")).status,200)
  assert.equal((await call("connection")).linked,true)
  assert.equal((await call("connection",{},"b")).linked,false)
  assert.equal((await link("poll",{},"b")).status,410)
  assert.equal((await link("poll",{},"a",randomUUID())).status,410)
  assert.equal((await call("execute",{operation:42})).error,true)
  assert.equal((await call("bogus")).error,true)
  assert.equal((await call("info",{private:true})).error,true)
  assert.equal((await call("fragment",{receipt:"x",offset:-1})).error,true)
  db.exec("UPDATE sessions SET seen=0")
  assert.equal((await link("poll")).status,410)
  assert.equal((await call("info")).error,true)
})
test("request and result encryption, single delivery, isolation and collection",async()=>{
  const {db,link,call,take}=make()
  await link("open",{version})
  const result=call("query",{operation:"audit.modes"})
  const job=await take()
  assert.equal(job.arguments.operation,"audit.modes")
  const raw=()=>db.prepare("SELECT body FROM messages").get()?.body
  assert.ok(raw() && !raw().includes("audit.modes"))
  assert.equal((await (await link("poll")).json()).job,null)
  assert.equal((await call("info")).error,true)
  const data={id:job.id,payload:{ok:true,result:{answer:"private-test"}}}
  assert.equal((await link("reply",data,"b")).status,410)
  assert.equal((await link("reply",data)).status,200)
  assert.equal((await link("reply",data)).status,410)
  assert.ok(!raw().includes("private-test"))
  assert.equal((await result).answer,"private-test")
  assert.equal(raw(),undefined)
  assert.equal((await call("reply",{request_id:job.id})).error,true)
})
test("a replacement session cancels pending work, stopped and expired calls stay closed",async()=>{
  const {db,link,call,take}=make()
  await link("open",{version})
  const result=call("info")
  const job=await take()
  const next=randomUUID()
  await link("open",{version},"a",next)
  assert.equal((await link("poll")).status,410)
  assert.equal((await link("reply",{id:job.id,payload:{ok:true}})).status,410)
  assert.equal((await result).error,true)
  await link("stop")
  assert.equal((await call("connection")).linked,true)
  await link("stop",{},"a",next)
  assert.equal((await call("connection")).linked,false)
  assert.equal(db.prepare("SELECT count(*) n FROM messages").get().n,0)
})
test("long-running command returns a private, single-use receipt",async()=>{
  const {link,call,take}=make()
  await link("open",{version})
  const result=call("execute",{operation:"example.setting"})
  const job=await take()
  const pending=await result
  assert.equal(pending.pending,true)
  assert.equal(pending.request_id,job.id)
  await link("reply",{id:job.id,payload:{ok:true,result:{changed:true}}})
  assert.equal((await call("reply",{request_id:job.id},"b")).error,true)
  assert.equal((await call("reply",{request_id:job.id})).changed,true)
  assert.equal((await call("reply",{request_id:job.id})).error,true)
})
test("live synthetic desktop tool calls over the exact loopback protocol",{skip:!process.env.GET_IT_TAXED_SOURCE},async t=>{
  const child=spawn("python",["-B","-u","-c",[
    "from engine.tests.test_chat_bridge import ChatBridgeTests",
    "import json",
    "test=ChatBridgeTests()",
    "test.setUp()",
    "try:",
    " test.connect()",
    " print(json.dumps([test.port,test.secret]))",
    " input()",
    "finally: test.doCleanups()"
  ].join("\n")],{cwd:process.env.GET_IT_TAXED_SOURCE,env:{...process.env,PYTHONPATH:"engine"},stdio:["pipe","pipe","inherit"]})
  t.after(()=>child.stdin.end("\n"))
  const lines=createInterface({input:child.stdout})
  const [port,secret]=JSON.parse((await lines[Symbol.asyncIterator]().next()).value)
  async function local(path,data={}){
    const res=await fetch("http://127.0.0.1:"+port+"/v1/"+path,{method:"POST",headers:{origin,authorization:"Bearer "+secret,"Content-Type":"application/json"},body:JSON.stringify(data)})
    assert.equal(res.status,200)
    return res.json()
  }
  const {link,call,take}=make()
  assert.equal((await local("ping")).version,version)
  await link("open",{version})
  for(const [name,args] of [["info",{}],["search",{query:"audit.modes"}],["describe",{operation:"audit.modes"}],["query",{operation:"audit.modes"}]]){
    const result=call(name,args)
    const job=await take()
    const payload=await local("call",job)
    assert.equal(payload.ok,true)
    assert.equal((await link("reply",{id:job.id,payload})).status,200)
    const answer=await result
    assert.equal(answer.error,false)
    if(name==="info") assert.ok(JSON.stringify(answer).includes(version))
    if(name==="query") assert.ok(JSON.stringify(answer).toLowerCase().includes("determin"))
  }
  await local("stop")
  await link("stop")
  assert.equal((await call("connection")).linked,false)
})

import {desktopTransport,LinkError} from "./app/desktop/transport.ts"

test("embedded reload retains pending receipt, recovers after suspension and cannot reclaim a replaced PC",async()=>{
  const {db,link,call,take}=make()
  assert.equal((await link("attach",{version})).status,200)
  const response=call("query",{operation:"audit.modes"})
  const job=await take()
  assert.equal((await link("attach",{version})).status,200)
  assert.equal((await (await link("poll")).json()).job,null)
  db.exec("UPDATE sessions SET seen=0")
  assert.equal((await call("connection")).linked,false)
  assert.equal((await link("refresh",{version})).status,200)
  assert.equal((await link("reply",{id:job.id,payload:{ok:true,result:{count:5}}})).status,200)
  assert.equal((await response).count,5)
  const another=randomUUID()
  assert.equal((await link("attach",{version},"a",another)).status,409)
  assert.equal((await link("refresh",{version},"b")).status,410)
  db.exec("UPDATE sessions SET seen=0")
  assert.equal((await link("attach",{version},"a",another)).status,200)
  assert.equal((await link("refresh",{version})).status,410)
  await link("stop")
  assert.equal((await call("connection")).linked,true)
  await link("stop",{},"a",another)
  assert.equal((await link("refresh",{version},"a",another)).status,410)
})

test("desktop loop retries replies without repeating writes and respects pause, identity and retry policy",async()=>{
  let now=1, job={name:"tool",id:randomUUID(),arguments:{}}, writes=0, replies=0, trouble=0
  let traffic=[],signals=[]
  const transport=desktopTransport({
    tools:["tool"],now:()=>now,signal:s=>signals.push(s),
    local:async action=>{
      if(action==="ping")return {version}
      writes++
      return {ok:true,result:writes}
    },
    cloud:async (a,data)=>{
      traffic.push(a)
      if(trouble)throw new LinkError(trouble)
      if(a==="poll"){const picked=job;job=null;return {job:picked}}
      if(a==="reply"){assert.equal(data.payload.result,1);if(++replies===1)throw Error("lost reply")}
      return {}
    }
  })
  await transport.start(false)
  assert.deepEqual(signals,["online","offline"])
  now+=365*86400000
  await transport.tick()
  assert.equal(replies,1)
  transport.policy(true)
  await transport.tick()
  assert.equal(replies,2)
  assert.equal(writes,1)
  assert.equal(traffic.filter(a=>a==="attach").length,1)
  assert.equal(traffic.filter(a=>a==="refresh").length,1)
  trouble=403
  await transport.tick()
  assert.equal(signals.at(-1),"reauth")
  const before=traffic.length
  now+=100000
  await transport.tick()
  assert.equal(traffic.length,before)
})

test("stop during an in-flight poll prevents execution",async()=>{
  let finish
  const started=new Promise(resolve=>{finish=resolve})
  let release
  const pending=new Promise(resolve=>{release=resolve})
  const traffic=[]
  const transport=desktopTransport({
    tools:["tool"],now:Date.now,signal:()=>{},
    local:async a=>{traffic.push(a);return {version}},
    cloud:async a=>{if(a==="poll"){finish();return pending}return {}}
  })
  const run=transport.start()
  await started
  transport.stop("stopped",true)
  release({job:{name:"tool",id:randomUUID(),arguments:{}}})
  await run
  assert.deepEqual(traffic,["ping"])
})

test("embedded transport works against private relay and resumes after lost network",async()=>{
  const {link,call,db}=make()
  let now=1,down=false
  const signals=[]
  const transport=desktopTransport({
    tools:["get_it_taxed_info"],now:()=>now,signal:s=>signals.push(s),
    local:async a=>a==="ping"?{version}:{ok:true,result:{version}},
    cloud:async (a,payload)=>{
      if(down)throw Error("offline")
      const r=await link(a,payload)
      if(!r.ok)throw new LinkError(r.status)
      return r.json()
    }
  })
  await transport.start()
  assert.equal((await call("connection")).linked,true)
  down=true
  await transport.tick()
  assert.equal(signals.at(-1),"offline")
  db.exec("UPDATE sessions SET seen=0")
  now+=86400000
  down=false
  await transport.tick()
  assert.equal(signals.at(-1),"online")
  const result=call("info")
  await delay(50)
  await transport.tick()
  assert.equal((await result).version,version)
  transport.stop("stopped",true)
  await delay(30)
  assert.equal((await call("connection")).linked,false)
})

test("poll interrupted by standby refreshes only the original session before taking more work",async()=>{
  for(const replaced of [false,true]){
    const {link,call,db}=make()
    let now=1, suspend=false, writes=0
    const signals=[], actions=[]
    const transport=desktopTransport({
      tools:["get_it_taxed_execute"],now:()=>now,signal:s=>signals.push(s),
      local:async a=>a==="ping"?{version}:{ok:true,result:{writes:++writes}},
      cloud:async (action,payload)=>{
        actions.push(action)
        // Suspend after the freshness probe but before the poll reaches the relay.
        if(suspend&&action==="poll"){
          suspend=false
          now+=120000
          db.exec("UPDATE sessions SET seen=0")
          if(replaced)assert.equal((await link("attach",{version},"a",randomUUID())).status,200)
        }
        const r=await link(action,payload)
        if(!r.ok)throw new LinkError(r.status)
        return r.json()
      }
    })
    await transport.start()
    suspend=true
    await transport.tick()
    assert.equal(signals.at(-1),"offline")
    transport.policy(false)
    now+=120000
    const before=actions.length
    await transport.tick()
    assert.equal(actions.length,before)
    transport.policy(true)
    await transport.tick()
    assert.equal(signals.at(-1),replaced?"stopped":"online")
    assert.equal(actions.filter(a=>a==="attach").length,1)
    assert.equal(actions.filter(a=>a==="refresh").length,1)
    assert.equal(writes,0)
    assert.equal((await call("connection")).linked,true)
    if(replaced){
      const stopped=actions.length
      now+=120000
      await transport.tick()
      assert.equal(actions.length,stopped)
      continue
    }
    const result=call("execute",{operation:"example.setting"})
    await delay(50)
    await transport.tick()
    assert.equal((await result).writes,1)
    await transport.tick()
    assert.equal(writes,1)
  }
})

test("a queued command delivered after the desktop goes stale cannot run on wake",async()=>{
  const {link,call,db}=make()
  let now=1, writes=0
  const transport=desktopTransport({
    tools:["get_it_taxed_execute"],now:()=>now,signal:()=>{},
    local:async a=>a==="ping"?{version}:{ok:true,result:{writes:++writes}},
    cloud:async (action,payload)=>{
      const r=await link(action,payload)
      if(!r.ok)throw new LinkError(r.status)
      const data=await r.json()
      if(data.job){
        // The relay already claimed this job, but the desktop went to sleep
        // before WebView delivered the poll callback to the local controller.
        now+=120000
        db.exec("UPDATE sessions SET seen=0")
      }
      return data
    }
  })
  await transport.start()
  const result=call("execute",{operation:"example.setting"})
  await delay(50)
  await transport.tick()
  await transport.tick()
  assert.equal((await result).error,true)
  assert.equal(writes,0)
  assert.equal((await call("connection")).linked,true)
  assert.equal(db.prepare("SELECT count(*) n FROM messages").get().n,0)
})
