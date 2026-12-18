import {getChatGPTUser,chatGPTSignInPath} from "./chatgpt-auth"
import Panel from "./panel"
export const dynamic = "force-dynamic"

export default async function Home(){
  const user=await getChatGPTUser()
  const account=user ? btoa(String.fromCharCode(...new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(user.userId))))) : ""
  return <main>
    <header><img src="/favicon.svg" width="38" height="38" alt=""/>Get It Taxed <span>Chat</span></header>
    <Panel account={account} email={user?.email??""} signIn={chatGPTSignInPath("/")}/>
  </main>
}
