import { useEffect, type RefObject } from 'react'

/** The chart's box moves like a map: drag its empty space with the mouse, or hold Ctrl and turn the wheel to come closer. */
export function useCanvas(box: RefObject<HTMLDivElement | null>, on: boolean, zoomBy: (by: number) => void) {
  useEffect(() => {
    const el = box.current
    if (!el || !on) return
    let from: { x: number; y: number; left: number; top: number } | null = null
    const down = (e: PointerEvent) => {
      // A finger already scrolls it; a card is dragged for itself.
      if (e.pointerType !== 'mouse' || e.button !== 0 || (e.target as HTMLElement).closest('button')) return
      from = { x: e.clientX, y: e.clientY, left: el.scrollLeft, top: el.scrollTop }
      el.classList.add('is-held')
    }
    const move = (e: PointerEvent) => {
      if (!from) return
      el.scrollLeft = from.left - (e.clientX - from.x)
      el.scrollTop = from.top - (e.clientY - from.y)
    }
    const up = () => { from = null; el.classList.remove('is-held') }
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return
      e.preventDefault()
      zoomBy(e.deltaY < 0 ? 0.1 : -0.1)
    }
    el.addEventListener('pointerdown', down)
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    el.addEventListener('wheel', wheel, { passive: false })
    return () => {
      el.removeEventListener('pointerdown', down)
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      el.removeEventListener('wheel', wheel)
    }
  }, [box, on, zoomBy])
}
