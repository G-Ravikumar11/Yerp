import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { App } from '@capacitor/app'
import { Capacitor } from '@capacitor/core'
import { startAuthentication, startRegistration } from '@simplewebauthn/browser'
import type { PublicKeyCredentialCreationOptionsJSON, PublicKeyCredentialRequestOptionsJSON } from '@simplewebauthn/browser'
import { ApiError, get, post, put } from '@/lib/api'
import { androidAppNeedsUpdate, clockText, deviceKeyAvailable, keyStatus, makeKey, signText, unlockMessage } from '@/lib/deviceKey'
import { reportsMockLocation } from '@/lib/mockLocation'

/**
 * Device-locked clock-in, the phone's side. Everyone who is paid clocks in from one phone the Master has approved, and every
 * clock-in and clock-out carries that phone's own unlock (fingerprint, face, or the phone's PIN, pattern or passcode):
 *  - Android: the Y ERP app, with a key kept in the phone's secure hardware (lib/deviceKey.ts);
 *  - iPhone: the website (yalavartiinfra.com), with a passkey (WebAuthn).
 * The server sends a one-time code with the position it saved for it; the phone signs it; the server checks.
 */

export type PhoneStatus = 'none' | 'PENDING' | 'APPROVED' | 'REJECTED' | 'REVOKED'
export interface MyPhone {
  status: PhoneStatus
  /** The Master's switch "Only phone-signed clock-ins count". Off: the ordinary clock still works for anybody. */
  signed_only?: boolean
  /** This person clocks in and out wherever they are (they travel, or HR said so): the plain buttons, nothing checked. */
  anywhere?: boolean
  id?: number
  kind?: 'android_key' | 'passkey'
  kind_label?: string
  model?: string
  browser?: string
  os_version?: string
  app_version?: string
  device_id?: string
  requested_at?: string
  approved_at?: string
  approved_by_name?: string
  revoked_at?: string
  revoke_reason?: string
  /** Why the person is changing their phone, in their own words. */
  note?: string
  last_used_at?: string
}

/** What a person is asked before their request goes to the Master: a changed phone, or a phone the Master turned down. */
export const WHY_CHANGED = 'Why is your phone changing?'
export const WHY_AGAIN = 'Why should the Master approve this phone?'

export const phoneKeys = { me: ['staff', 'phone'] as const, key: ['staff', 'phone', 'key'] as const }

// Always read fresh when the screen opens, and keep reading while the app is open: the Master's decision must show without a restart.
export const useMyPhone = () => useQuery({ queryKey: phoneKeys.me, queryFn: () => get<MyPhone>('/api/employee/device'), staleTime: 0, refetchOnMount: 'always', refetchOnWindowFocus: true, refetchInterval: 20_000 })

/** Whether this is an iPhone or iPad (the website's passkey is for them). */
export const isApplePhone = () => /iPhone|iPad|iPod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)

/** "Pixel 8" from "Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/...)". */
function modelFromAgent(): { model: string; os: string } {
  const m = /Android ([\d.]+); ([^;)]+)/.exec(navigator.userAgent)
  return m ? { model: m[2].replace(/ Build.*/, '').trim().slice(0, 80), os: m[1] } : { model: '', os: '' }
}

async function appVersion() {
  try { return (await App.getInfo()).version } catch { return '' }
}

/** A message for the person that the screens show as it is (an ApiError for a mistake they can fix, so no error page and no code). */
const say = (message: string) => new ApiError(400, message)

/** Asks the phone to make its key (if it has none) and sends the public half to the server, where it waits for the Master. */
export async function registerThisAndroid(note?: string): Promise<MyPhone> {
  let status = await keyStatus()
  if (!status.deviceSecure) throw say('Set a PIN or pattern on your phone first.')
  if (!status.hasKey || status.invalidated) {
    await makeKey()
    status = await keyStatus()
  }
  const { model, os } = modelFromAgent()
  return post<MyPhone>('/api/employee/device/register', { device_id: status.deviceId, public_key: status.publicKey, model, os_version: os, app_version: await appVersion(), ...(status.hardwareId ? { hardware_id: status.hardwareId } : {}), ...(note ? { note } : {}) })
}

/* --- the position, as the phone says it ---------------------------------------------------------------- */

export interface Where { latitude: number; longitude: number; accuracy: number }

export function currentPosition(): Promise<Where | null> {
  return new Promise((res) => {
    if (!navigator.geolocation) return res(null)
    navigator.geolocation.getCurrentPosition((p) => res({ latitude: p.coords.latitude, longitude: p.coords.longitude, accuracy: p.coords.accuracy }), () => res(null), { timeout: 15000, enableHighAccuracy: true, maximumAge: 0 })
  })
}

interface AndroidCode { kind: 'android_key'; nonce: string; client_id: number; employee_id: number; device_id: string; lat: string; lng: string }
interface PasskeyCode { kind: 'passkey'; nonce: string; options: PublicKeyCredentialRequestOptionsJSON }

/** The server's one-time code for a punch. The position goes with the request and is saved against the code: it is the one that counts. */
export async function askForCode(purpose: 'in' | 'out', where: Where | null, mock = false) {
  return post<AndroidCode | PasskeyCode>('/api/employee/attendance/challenge', {
    purpose, lat: where?.latitude ?? 0, lng: where?.longitude ?? 0, accuracy: where?.accuracy ?? 0, ...(mock ? { mock_location: true } : {}),
  })
}

/** Android: ask for the code, let the phone sign it after the unlock, and send the punch. */
export async function signedAndroidPunch(which: 'in' | 'out', where: Where | null, selfie?: string | null) {
  const status = await keyStatus()
  if (!status.hasKey) throw say('This phone is not set up for clock-in yet. Ask the Master to approve it.')
  const mock = which === 'in' ? await reportsMockLocation() : false
  const code = await askForCode(which, where, mock)
  if (code.kind !== 'android_key') throw say('The Master approved a different kind of phone for you. Clock in from that one.')
  const signedAt = new Date().toISOString()
  let signature: string
  try {
    signature = await signText(clockText({ purpose: which, client_id: code.client_id, employee_id: code.employee_id, device_id: code.device_id, nonce: code.nonce, lat: code.lat, lng: code.lng }, signedAt))
  } catch (e) {
    if ((e as { code?: string })?.code === 'KEY_INVALIDATED') {
      // The key died because a fingerprint or face was added. Make a new one and ask the Master again.
      await registerThisAndroid().catch(() => undefined)
      throw say('A fingerprint or face was added to this phone, so its clock-in key stopped working. A new one was made and the Master has been asked to approve it.')
    }
    throw say(unlockMessage(e))
  }
  const body: Record<string, unknown> = { nonce: code.nonce, device_id: status.deviceId, signed_at: signedAt, signature, device_info: navigator.userAgent.slice(0, 120), ...(status.hardwareId ? { hardware_id: status.hardwareId } : {}) }
  if (selfie && which === 'in') body.selfie = selfie
  return post<{ message?: string }>(`/api/employee/attendance/clock-${which}`, body)
}

/* --- iPhone: a passkey ------------------------------------------------------------------------------- */

const passkeyMessage = (e: unknown) => {
  const name = (e as { name?: string })?.name
  if (name === 'NotAllowedError' || name === 'AbortError') return 'You did not confirm with Face ID, Touch ID or your passcode.'
  if (name === 'InvalidStateError') return 'This iPhone already has a passkey for Y ERP.'
  return (e as Error)?.message || 'The passkey could not be used.'
}

/** Makes a passkey on this iPhone (Face ID, Touch ID or passcode) and sends it to the server to wait for the Master. */
export async function registerPasskey(note?: string): Promise<MyPhone> {
  const options = await post<PublicKeyCredentialCreationOptionsJSON>('/api/employee/device/passkey/options')
  let credential
  try {
    credential = await startRegistration({ optionsJSON: options })
  } catch (e) {
    throw say(passkeyMessage(e))
  }
  return post<MyPhone>('/api/employee/device/passkey/verify', { credential, model: isApplePhone() ? 'iPhone' : '', browser: navigator.userAgent.slice(0, 80), ...(note ? { note } : {}) })
}

/** A passkey punch is two steps, so the passkey prompt is the very next thing after a tap: the code (with the position) first,
 *  then, on the person's tap, the passkey and the punch. */
export interface Ready { which: 'in' | 'out'; code: PasskeyCode; selfie: string | null }

export async function prepareWebPunch(which: 'in' | 'out', selfie: string | null): Promise<Ready> {
  const where = await currentPosition()
  const code = await askForCode(which, where)
  if (code.kind !== 'passkey') throw say('The Master approved the Y ERP app on an Android phone for you. Clock in from the app.')
  return { which, code, selfie }
}

export async function sendWebPunch(ready: Ready) {
  let response
  try {
    response = await startAuthentication({ optionsJSON: ready.code.options })
  } catch (e) {
    throw say(passkeyMessage(e))
  }
  const body: Record<string, unknown> = { nonce: ready.code.nonce, webauthn_response: response, device_info: navigator.userAgent.slice(0, 120) }
  if (ready.selfie && ready.which === 'in') body.selfie = ready.selfie
  return post<{ message?: string }>(`/api/employee/attendance/clock-${ready.which}`, body)
}

/* --- what the clock card should show ------------------------------------------------------------------ */

export type Blocked = { state: 'blocked'; title: string; text: string; /** Something the person can do about it. */ action?: { label: string; run: (note?: string) => void; busy: boolean; /** Ask why first (this is the question): the person's note goes to the Master with the request. */ askWhy?: string }; /** The My phone screen, for an iPhone on the website. */ setup?: boolean }

export type ClockGate =
  | { state: 'loading' }
  | { state: 'android' }
  | { state: 'passkey' }
  /** The switch is off and this phone cannot sign: the ordinary clock, with whatever the person can already do about their phone. */
  | { state: 'plain'; offer?: Blocked }
  | Blocked

/** Decides which clock the person gets: the app's signed clock, the website's passkey clock, or an explanation of what is missing. */
export function useClockGate(): ClockGate {
  const me = useMyPhone()
  const gate = useStrictGate(me)
  // Somebody who clocks in anywhere is never held to the phone: the plain buttons, even on a registered phone.
  if (me.data?.anywhere) return { state: 'plain' }
  // The website clocks staff in on an iPhone only (it has no app); a computer or an Android browser shows no clock buttons.
  if (!Capacitor.isNativePlatform() && !isApplePhone()) return { state: 'blocked', title: 'Clock in from your phone', text: 'Clocking in and out is not on the website. Use the Y ERP app on your Android phone, or this website on your iPhone with Face ID.' }
  if (gate.state !== 'blocked') return gate
  // Only the server saying the switch is on holds anybody back. Until it has answered, wait. If it cannot be asked, the
  // ordinary clock stays: the server still takes an unsigned punch while the switch is off, and refuses it when it is on.
  if (me.isPending) return { state: 'loading' }
  if (me.data?.signed_only === true) return gate
  const still = 'Until the Master switches phone-signed clock-in on, you can still clock in as usual.'
  // Asking again, or setting up an iPhone, has to happen before the switch goes on, so it stays beside the buttons.
  // The Master's own words may end without a full stop; one is added before the sentence that follows them.
  if (!me.data) return { state: 'plain' }
  if (gate.action) return { state: 'plain', offer: { ...gate, text: `${gate.text.replace(/([^.!?])$/, '$1.')} ${still}` } }
  if (gate.setup) return { state: 'plain', offer: { state: 'blocked', title: 'Set up this iPhone for clock-in', text: still, setup: true } }
  return { state: 'plain' }
}

/** What the phone rule alone would allow, whether or not it is being enforced yet. */
function useStrictGate(me: ReturnType<typeof useMyPhone>): ClockGate {
  const qc = useQueryClient()
  const native = Capacitor.isNativePlatform() && Capacitor.getPlatform() === 'android'
  const available = deviceKeyAvailable()
  const key = useQuery({ queryKey: phoneKeys.key, queryFn: keyStatus, enabled: available, staleTime: 0, refetchOnMount: 'always' })
  const [asked, setAsked] = useState(false)
  const registerNow = useMutation({
    mutationFn: registerThisAndroid,
    onSuccess: () => { setAsked(true); qc.invalidateQueries({ queryKey: phoneKeys.me }); qc.invalidateQueries({ queryKey: phoneKeys.key }) },
  })
  const tried = useRef(false)

  const m = me.data
  const k = key.data
  // The very first phone a person uses (the server has none for them), or this phone's own key that Android killed: make the key
  // and ask the Master, without the person doing anything. A person who already has a phone on record and signs in on another one
  // is NOT asked for behind their back: they are told this is not their registered phone and choose to ask (below).
  const ownKeyDied = !!m && !!k && k.invalidated && m.kind === 'android_key' && !!k.deviceId && m.device_id === k.deviceId
  const mustRegister = available && !!m && !!k && k.deviceSecure && (m.status === 'none' || ownKeyDied) && !asked
  useEffect(() => {
    if (!mustRegister || tried.current || registerNow.isPending) return
    tried.current = true
    registerNow.mutate()
  }, [mustRegister, registerNow])

  if (native) {
    if (androidAppNeedsUpdate()) return { state: 'blocked', title: 'Update the Y ERP app', text: 'The Master has switched on phone-signed clock-in, and this version of the app cannot sign. Install the latest Y ERP app, or ask the Master.' }
    if (me.isPending || key.isPending) return { state: 'loading' }
    if (!m || !k) return { state: 'blocked', title: 'Could not check this phone', text: 'Check your connection and open the app again.' }
    if (!k.deviceSecure) return { state: 'blocked', title: 'Set a PIN or pattern on your phone first', text: 'Clock-in uses your phone\'s unlock (fingerprint, face or PIN), so the phone needs a screen lock. Set one in Settings, then open Y ERP again.' }
    if (registerNow.isError) return { state: 'blocked', title: 'This phone could not be set up', text: (registerNow.error as Error).message, action: { label: 'Try again', run: () => registerNow.mutate(undefined), busy: registerNow.isPending } }
    if (registerNow.isPending || mustRegister) return { state: 'loading' }
    const mine = m.kind === 'android_key' && !!k.deviceId && m.device_id === k.deviceId
    if (m.status === 'APPROVED' && mine) return { state: 'android' }
    if (m.status === 'APPROVED' || (m.status === 'PENDING' && !mine)) {
      return { state: 'blocked', title: 'This is not your registered phone', text: 'Clock in from the phone the Master approved for you. If you have changed your phone (or put the app on again), ask the Master to approve this one instead.', action: { label: asked ? 'Asked: waiting for the Master' : 'I changed my phone', run: (note) => registerNow.mutate(note), busy: registerNow.isPending || asked, askWhy: asked ? undefined : WHY_CHANGED } }
    }
    if (m.status === 'PENDING') return { state: 'blocked', title: 'Waiting for the Master to approve this phone', text: 'You can clock in as soon as it is approved. You will get a notice.' }
    return {
      state: 'blocked',
      title: 'This phone is not approved. Ask the Master.',
      text: m.revoke_reason ? `The Master said: ${m.revoke_reason}` : 'The Master has not approved this phone for clock-in.',
      action: { label: 'Ask again', run: (note) => registerNow.mutate(note), busy: registerNow.isPending, askWhy: asked ? undefined : WHY_AGAIN },
    }
  }

  if (me.isPending) return { state: 'loading' }
  if (m?.status === 'APPROVED' && m.kind === 'passkey') return { state: 'passkey' }
  if (m?.status === 'PENDING' && m.kind === 'passkey') return { state: 'blocked', title: 'Waiting for the Master to approve your iPhone', text: 'You can clock in here as soon as it is approved. You will get a notice.' }
  return { state: 'blocked', title: 'Clock in from the Y ERP app on your phone.', text: isApplePhone() ? 'On an iPhone you can clock in from this website once your passkey is approved.' : 'The website cannot clock you in. Open the Y ERP app on your Android phone.', setup: isApplePhone() && !Capacitor.isNativePlatform() }
}

/* --- the Master's side --------------------------------------------------------------------------------- */

export interface PhoneRow extends MyPhone { id: number; employee_id: number; employee: string }

export const masterPhoneKeys = { list: (employeeId = 0) => ['phones', employeeId] as const, signed: ['phones', 'signed-clock'] as const }

/** The phones of one person (or everyone's). The server refuses anybody but the Master, so a screen shows this only when it loads. */
export const usePhones = (employeeId = 0) => useQuery({
  queryKey: masterPhoneKeys.list(employeeId),
  queryFn: async () => (await get<{ devices: PhoneRow[] }>(`/api/devices${employeeId ? `?employee_id=${employeeId}` : ''}`)).devices,
  retry: false,
})

export const decidePhone = (id: number, what: 'approve' | 'reject' | 'revoke', reason = '') => post<{ message: string }>(`/api/devices/${id}/${what}`, { reason })

export interface SignedClock { on: boolean; without_phone: number; people: string[] }
export const useSignedClock = () => useQuery({ queryKey: masterPhoneKeys.signed, queryFn: () => get<SignedClock>('/api/attendance/signed-clock'), retry: false })
export const setSignedClock = (on: boolean, anyway = false) => put<{ message: string; on: boolean }>('/api/attendance/signed-clock', { on, anyway })
