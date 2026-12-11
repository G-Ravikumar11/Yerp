import { useEffect } from 'react'
import { Link } from 'react-router-dom'
import { Capacitor } from '@capacitor/core'
import { LegalLink, PRIVACY_PATH, TERMS_PATH, legalUrl } from '@/lib/legal'

/** The Terms of Service is one page, served at /terms (frontend/public/terms.html), the address Google Play is given.
 *  This old address inside the app sends the website there, and offers the link in the phone app. */
export function TermsPage() {
  useEffect(() => {
    document.title = 'Terms of Service - Y ERP'
    if (!Capacitor.isNativePlatform()) window.location.replace(legalUrl(TERMS_PATH))
  }, [])
  return (
    <main className="min-h-screen bg-background px-6 py-12">
      <article className="mx-auto max-w-2xl">
        <Link to="/login" className="text-sm text-muted-foreground hover:underline">Back to sign in</Link>
        <h1 className="mt-6 text-2xl font-semibold text-foreground">Terms of Service</h1>
        <p className="mt-6 text-[15px] leading-relaxed text-body">
          Our terms are here: <LegalLink path={TERMS_PATH} className="text-primary hover:underline">Read the Terms of Service</LegalLink>.
        </p>
      </article>
    </main>
  )
}

/** The Privacy Policy is one page, served at /privacy (frontend/public/privacy.html), the address Google Play is given.
 *  This old address inside the app sends the website there, and offers the link in the phone app. */
export function PrivacyPage() {
  useEffect(() => {
    if (!Capacitor.isNativePlatform()) window.location.replace(legalUrl(PRIVACY_PATH))
  }, [])
  return (
    <main className="min-h-screen bg-background px-6 py-12">
      <article className="mx-auto max-w-2xl">
        <Link to="/login" className="text-sm text-muted-foreground hover:underline">Back to sign in</Link>
        <h1 className="mt-6 text-2xl font-semibold text-foreground">Privacy Policy</h1>
        <p className="mt-6 text-[15px] leading-relaxed text-body">
          Our privacy policy is here: <LegalLink path={PRIVACY_PATH} className="text-primary hover:underline">Read the Privacy Policy</LegalLink>.
        </p>
      </article>
    </main>
  )
}
