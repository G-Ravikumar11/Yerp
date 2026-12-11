import type { ReactNode } from 'react'
import { Browser } from '@capacitor/browser'
import { Capacitor } from '@capacitor/core'
import { apiUrl } from '@/lib/api'

/** The privacy policy, the terms of service and the account deletion page: plain pages the server serves at the root of the site
 *  (frontend/public), the same addresses Google Play is given. */
export const PRIVACY_PATH = '/privacy'
export const TERMS_PATH = '/terms'
export const DELETE_ACCOUNT_PATH = '/delete-account'

/** The page's full address. The website links to its own copy; the phone app, whose pages come from inside the app,
 *  needs the server's address, else the company's own domain. */
export function legalUrl(path: string): string {
  const url = apiUrl(path)
  return Capacitor.isNativePlatform() && url.startsWith('/') ? `https://yalavartiinfra.com${url}` : url
}

/** A link to one of the legal pages. In the phone app it opens in the phone's own browser, over the app. */
export function LegalLink({ path, className, children }: { path: string; className?: string; children: ReactNode }) {
  const url = legalUrl(path)
  return (
    <a
      href={url}
      className={className}
      onClick={(e) => {
        if (!Capacitor.isNativePlatform()) return
        e.preventDefault()
        void Browser.open({ url })
      }}
    >
      {children}
    </a>
  )
}
