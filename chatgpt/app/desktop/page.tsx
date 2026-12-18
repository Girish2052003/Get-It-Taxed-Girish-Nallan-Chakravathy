import {requireChatGPTUser,chatGPTSignInPath} from "../chatgpt-auth"
import Desktop from "./desktop"

export const dynamic = "force-dynamic"

export default async function DesktopPage(){
  const user=await requireChatGPTUser("/desktop")
  const digest=new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(user.userId)))
  const account=Array.from(digest,b=>b.toString(16).padStart(2,"0")).join("")
  return <Desktop account={account} email={user.email} signIn={chatGPTSignInPath("/desktop")}/>
}
