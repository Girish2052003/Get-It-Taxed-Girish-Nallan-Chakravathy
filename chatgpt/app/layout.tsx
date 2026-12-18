import type {Metadata} from "next"
import "./globals.css"

export const metadata:Metadata={
  title:"Get It Taxed Chat",
  description:"Connect Get It Taxed on a Windows PC to your private ChatGPT plugin.",
  icons:{icon:"/favicon.svg"},
  referrer:"no-referrer"
}

export default function Layout({children}:{children:React.ReactNode}) {
  return <html lang="en"><body>{children}</body></html>
}
