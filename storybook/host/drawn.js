import { useEffect } from 'react'

const counts = new Map() // `<page> <view>` -> how many of it are on the screen now
const noted = new WeakMap()

// The views that are on the screen now: a list of [page, view]. Both pages have views with the same name, so a name alone
// does not say which view it is. A view that gives `null` draws nothing, so it is not here.
export const drawnViews = () => [...counts].filter(([, count]) => count > 0).map(([key]) => key.split(' ')).sort()

// The same view, with a note of its page and its name while it is on the screen. `page` is `desktop` or `dashboard`.
// React compares the function of an element with the one before, so each view has one noted function.
export function note(page, view) {
  if (typeof view !== 'function' || !/^[A-Z]/.test(view.name)) return view
  if (!noted.has(view)) {
    const key = page + ' ' + view.name
    const Noted = props => {
      const drawing = view(props)
      const shows = drawing !== null && drawing !== undefined && drawing !== false
      useEffect(() => {
        if (!shows) return undefined
        counts.set(key, (counts.get(key) || 0) + 1)
        return () => { counts.set(key, counts.get(key) - 1) }
      }, [shows])
      return drawing
    }
    Noted.displayName = view.name
    noted.set(view, Noted)
  }
  return noted.get(view)
}
