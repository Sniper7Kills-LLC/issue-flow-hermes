// Stub of `react` for the test renderer: the hooks a plugin may use, over the state of
// globalThis.__rt (see driver.mjs). Only the hooks the plugin imports are exported.
const rt = () => globalThis.__rt
export const useState = init => rt().useState(init)
export const useRef = init => rt().useRef(init)
export const useEffect = (fn, deps) => rt().useEffect(fn, deps)
export const useCallback = (fn, deps) => rt().useCallback(fn, deps)
export const useMemo = (fn, deps) => rt().useMemo(fn, deps)
export default {}
