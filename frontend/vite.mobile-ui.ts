import { loadEnv, type Plugin } from 'vite'

/**
 * Switches the phone app's own layout (src/app-mobile) on or off for a build.
 *
 * It is on for every build: the installed app, the dev server, and the website, where iPhones and iPads get it (see
 * src/app-mobile/gate.ts). Its screens are loaded only when they are drawn, so a computer never downloads them.
 * VITE_MOBILE_UI=false builds a website without it.
 */
export function mobileUi(): Plugin {
  return {
    name: 'yerp-mobile-ui',
    config(_user, { mode }) {
      const env = loadEnv(mode, process.cwd(), '')
      const on = env.VITE_MOBILE_UI !== 'false'
      return { define: { __MOBILE_UI__: JSON.stringify(on) } }
    },
  }
}
