import { fileURLToPath } from 'node:url'

const here = path => fileURLToPath(new URL(path, import.meta.url))
const PLUGIN = here('../../plugins/issue-flow-projects/')

// The page files import names that Hermes gives them. The names lead to the stand-ins, and only for these files.
// The files are outside this folder, so `react` is looked up from here.
const standIns = {
  name: 'stand-ins-of-the-host',
  enforce: 'pre',
  resolveId(source, importer) {
    if (!importer?.startsWith(PLUGIN)) return null
    if (source === '@hermes/plugin-sdk') return here('../host/plugin-sdk.js')
    if (source === 'react/jsx-runtime') return here('../host/jsx-runtime.js')
    if (source === 'react') return this.resolve(source, here('../host/jsx-runtime.js'), { skipSelf: true })
    return null
  }
}

export default {
  framework: '@storybook/react-vite',
  stories: ['../stories/*.stories.js'],
  core: { disableTelemetry: true, disableWhatsNewNotifications: true, enableCrashReports: false },
  viteFinal: async config => {
    const { mergeConfig } = await import('vite')
    return mergeConfig(config, {
      base: './',
      plugins: [standIns],
      server: { fs: { allow: [here('..'), PLUGIN] } },
      // The check compares the names of functions, so the build must keep them.
      build: { minify: false, chunkSizeWarningLimit: 4000, rolldownOptions: { output: { keepNames: true } } }
    })
  }
}
