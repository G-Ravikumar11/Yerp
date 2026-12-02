import { create } from 'zustand'

/**
 * What the phone's check for new screens last did, kept where the Menu can show it. A failed download used to be written
 * to a console nobody reads, so "it never updates" had no answer; now the reason is on screen.
 */
export type OtaStep = 'idle' | 'checking' | 'current' | 'downloading' | 'ready' | 'blocked' | 'failed'

export interface OtaStatus {
  step: OtaStep
  /** In words, for the person: what happened, or why it did not. */
  detail: string
  /** When the last check ended (ms since 1970); 0 before the first. */
  at: number
  /** The app's own version name and build number (from the APK). */
  appVersion: string
  build: number
  /** The screens being used now: the number of the downloaded set, or 0 for the ones built into the APK. */
  running: number
  /** The newest set the server offers; 0 when it could not be asked. */
  latest: number
  /** Each downloaded set on the phone and what the updater made of it, e.g. "189 success". */
  bundles: string[]
}

interface OtaState extends OtaStatus {
  set: (patch: Partial<OtaStatus>) => void
}

export const useOtaStatus = create<OtaState>((set) => ({
  step: 'idle',
  detail: 'Not checked yet.',
  at: 0,
  appVersion: '',
  build: 0,
  running: 0,
  latest: 0,
  bundles: [],
  set: (patch) => set(patch),
}))
