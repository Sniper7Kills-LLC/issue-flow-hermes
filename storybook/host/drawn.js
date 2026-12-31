import { useEffect } from 'react'

const counts = new Map() // the name of a view -> how many of it are on the page now
const noted = new WeakMap()

// The names of the views that are on the page now. A view that gives `null` draws nothing, so it is not here.
export const drawnViews = () => [...counts].filter(([, count]) => count > 0).map(([name]) => name).sort()

// The same view, with a note of its name while it is on the page. React compares the function of an element with the one
// before, so each view has one noted function.
export function note(view) {
  if (typeof view !== 'function' || !/^[A-Z]/.test(view.name)) return view
  if (!noted.has(view)) {
    const Noted = props => {
      const drawing = view(props)
      const shows = drawing !== null && drawing !== undefined && drawing !== false
      useEffect(() => {
        if (!shows) return undefined
        counts.set(view.name, (counts.get(view.name) || 0) + 1)
        return () => { counts.set(view.name, counts.get(view.name) - 1) }
      }, [shows])
      return drawing
    }
    Noted.displayName = view.name
    noted.set(view, Noted)
  }
  return noted.get(view)
}
