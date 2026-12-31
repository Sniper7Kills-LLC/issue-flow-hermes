import { fileURLToPath } from 'node:url'

const here = path => fileURLToPath(new URL(path, import.meta.url))
const PLUGIN = here('../../plugins/issue-flow-projects/')

// The desktop page imports names that Hermes gives it. They lead to the stand-ins, and only for the files of the plugin.
// Storybook has an alias for `react/...`, so the second name can be a whole path here.
const STAND_INS = [
  [/^@hermes\/plugin-sdk$/, here('../host/plugin-sdk.js')],
  [/(^|\/)react\/jsx-runtime$/, here('../host/jsx-runtime.js')]
]
const standIns = {
  name: 'stand-ins-of-the-host',
  enforce: 'pre',
  resolveId: (source, importer) =>
    (importer?.startsWith(PLUGIN) && STAND_INS.find(([name]) => name.test(source))?.[1]) || null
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
