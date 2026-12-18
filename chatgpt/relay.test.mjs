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
const version="0.9.1"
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
