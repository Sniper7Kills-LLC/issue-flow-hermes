// `react/jsx-runtime` for desktop/plugin.js: the real one, with a note of each view that is drawn.
import * as runtime from 'react/jsx-runtime'

import { note } from './drawn.js'

export const Fragment = runtime.Fragment
export const jsx = (type, props, key) => runtime.jsx(note('desktop', type), props, key)
export const jsxs = (type, props, key) => runtime.jsxs(note('desktop', type), props, key)
