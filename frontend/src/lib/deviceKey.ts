import { Capacitor, registerPlugin } from '@capacitor/core'

/**
 * The Android app's own clock-in key (native plugin `DeviceKey`): an EC P-256 key kept in the phone's secure hardware that can
 * sign only after the person unlocks the phone (fingerprint, face, or the phone's PIN or pattern). The server gets the public
 * half once, the Master approves it, and every clock-in and clock-out is a signature made with it.
 *
 * On the website, on an iPhone, or in an older app without the plugin, there is no such key: `deviceKeyAvailable()` is false.
 */
export interface DeviceKeyStatus {
  hasKey: boolean
  /** A fingerprint or face was added after the key was made, so Android killed it: the phone must make a new key. */
  invalidated: boolean
  /** A PIN, pattern, password, fingerprint or face is set on the phone. Without one the key cannot be made. */
  deviceSecure: boolean
  canAuthenticate: boolean
  deviceId: string
  publicKey: string
  /** The phone itself (a hash of its Android id): the same after the app is uninstalled and put on again. Missing in older apps. */
  hardwareId?: string
}

interface DeviceKeyPlugin {
  status(): Promise<DeviceKeyStatus>
  createKey(): Promise<{ publicKey: string; deviceId: string; strongBox: boolean }>
  sign(opts: { text: string }): Promise<{ signature: string }>
}

const plugin = registerPlugin<DeviceKeyPlugin>('DeviceKey')

/** Only the Android app, and only a build that has the plugin. */
export function deviceKeyAvailable(): boolean {
  return Capacitor.getPlatform() === 'android' && Capacitor.isNativePlatform() && Capacitor.isPluginAvailable('DeviceKey')
}

/** The phone is the Android app, but an older one that cannot make the key: the person must update the app. */
export function androidAppNeedsUpdate(): boolean {
  return Capacitor.getPlatform() === 'android' && Capacitor.isNativePlatform() && !Capacitor.isPluginAvailable('DeviceKey')
}

export const keyStatus = () => plugin.status()
export const makeKey = () => plugin.createKey()

/** The exact text the server expects for a punch: it is built from what the server said when it gave the one-time code. */
export function clockText(p: { purpose: 'in' | 'out'; client_id: number; employee_id: number; device_id: string; nonce: string; lat: string; lng: string }, signedAt: string): string {
  return `yerp-clock|${p.purpose}|${p.client_id}|${p.employee_id}|${p.device_id}|${p.nonce}|${p.lat}|${p.lng}|${signedAt}`
}

/** Sign with the phone's key: this is where the phone asks for the fingerprint, face, or PIN. */
export async function signText(text: string): Promise<string> {
  return (await plugin.sign({ text })).signature
}

/** What the person should be told when the phone's unlock did not go through. */
export function unlockMessage(e: unknown): string {
  const err = e as { code?: string; message?: string }
  if (err?.code === 'CANCELLED') return 'You did not confirm. Clock-in needs your fingerprint, face or phone PIN.'
  if (err?.code === 'NO_LOCK') return 'Set a PIN or pattern on your phone first.'
  return err?.message || 'The phone could not confirm it is you.'
}
