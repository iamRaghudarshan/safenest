// Pinch / double-tap / wheel zoom with panning, for full-screen image viewers.
// Kept dependency-free and touch-first: phones are the primary way this app is used.
import { useCallback, useEffect, useRef, useState } from 'react'

interface T { s: number; x: number; y: number }
const IDENT: T = { s: 1, x: 0, y: 0 }
const MAX_SCALE = 6
const DOUBLE_TAP_SCALE = 2.5

/** Buttons outside the picture drive the zoom through this handle. */
export interface ZoomControls { zoomIn(): void; zoomOut(): void; reset(): void }

export function Zoomable({ src, alt, onZoomChange, onSingleTap, fill, onSwipe, controls, onScale }: {
  src: string
  alt?: string
  /** Fires when zoom enters/leaves 1x — lets the parent disable swipe-to-dismiss. */
  onZoomChange?: (zoomed: boolean) => void
  /** A confirmed single tap (double-taps are swallowed by the zoom toggle). */
  onSingleTap?: () => void
  /** Stretch to fill the parent instead of sitting in a capped box. */
  fill?: boolean
  /** A sideways swipe at 1x: 'next' for right-to-left, 'prev' for left-to-right. */
  onSwipe?: (dir: 'next' | 'prev') => void
  controls?: React.MutableRefObject<ZoomControls | null>
  /** The current scale, for a percentage read-out beside the buttons. */
  onScale?: (s: number) => void
}) {
  const wrap = useRef<HTMLDivElement>(null)
  const img = useRef<HTMLImageElement>(null)
  const [t, setT] = useState<T>(IDENT)
  const tRef = useRef(t)
  tRef.current = t

  const g = useRef({
    mode: '' as '' | 'pan' | 'pinch',
    px: 0, py: 0, x0: 0, y0: 0,   // pointer start + transform at gesture start
    dist0: 0, s0: 1, fx: 0, fy: 0, // pinch baseline + focal point
    lastTap: 0, moved: false, swipe: false,
  })

  // Reset when the picture changes.
  useEffect(() => { setT(IDENT) }, [src])
  useEffect(() => { onZoomChange?.(t.s > 1.01) }, [t.s, onZoomChange])
  useEffect(() => { onScale?.(t.s) }, [t.s, onScale])

  /** Keep scale in range and stop the image being dragged off-screen. */
  const clamp = useCallback((n: T): T => {
    const s = Math.min(MAX_SCALE, Math.max(1, n.s))
    const box = wrap.current?.getBoundingClientRect()
    const el = img.current
    if (!box || !el || s <= 1) return { s, x: 0, y: 0 }
    // Pan range is however much the scaled PICTURE overflows its container.
    // In fill mode the <img> box is the whole stage and object-fit draws the
    // photo inside it, so the visible size comes from the natural size.
    let w = el.offsetWidth, h = el.offsetHeight
    if (fill && el.naturalWidth && el.naturalHeight) {
      const r = Math.min(w / el.naturalWidth, h / el.naturalHeight)
      w = el.naturalWidth * r; h = el.naturalHeight * r
    }
    const ox = Math.max(0, (w * s - box.width) / 2)
    const oy = Math.max(0, (h * s - box.height) / 2)
    return { s, x: Math.max(-ox, Math.min(ox, n.x)), y: Math.max(-oy, Math.min(oy, n.y)) }
  }, [fill])

  /** Scale about a focal point so the pixel under the fingers stays put. */
  const zoomAt = useCallback((nextScale: number, fx: number, fy: number, base: T) => {
    const box = wrap.current?.getBoundingClientRect()
    if (!box) return
    const cx = fx - box.left - box.width / 2
    const cy = fy - box.top - box.height / 2
    const k = nextScale / base.s
    setT(clamp({ s: nextScale, x: cx - (cx - base.x) * k, y: cy - (cy - base.y) * k }))
  }, [clamp])

  const toggleZoom = useCallback((fx: number, fy: number) => {
    const cur = tRef.current
    if (cur.s > 1.01) setT(IDENT)
    else zoomAt(DOUBLE_TAP_SCALE, fx, fy, cur)
  }, [zoomAt])

  // Zoom buttons scale about the middle of the picture.
  useEffect(() => {
    if (!controls) return
    const mid = (k: number) => {
      const b = wrap.current?.getBoundingClientRect()
      if (b) zoomAt(tRef.current.s * k, b.left + b.width / 2, b.top + b.height / 2, tRef.current)
    }
    controls.current = { zoomIn: () => mid(1.5), zoomOut: () => mid(1 / 1.5), reset: () => setT(IDENT) }
    return () => { controls.current = null }
  }, [controls, zoomAt])

  type Pt = { clientX: number; clientY: number }
  const dist = (a: Pt, b: Pt) => Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)

  function onTouchStart(e: React.TouchEvent) {
    const st = g.current
    if (e.touches.length === 2) {
      const [a, b] = [e.touches[0], e.touches[1]]
      st.mode = 'pinch'
      st.dist0 = dist(a, b)
      st.s0 = tRef.current.s
      st.fx = (a.clientX + b.clientX) / 2
      st.fy = (a.clientY + b.clientY) / 2
      st.moved = true
    } else if (e.touches.length === 1) {
      const p = e.touches[0]
      st.mode = tRef.current.s > 1.01 ? 'pan' : ''
      st.px = p.clientX; st.py = p.clientY
      st.x0 = tRef.current.x; st.y0 = tRef.current.y
      st.moved = false
      st.swipe = tRef.current.s <= 1.01
    }
  }

  function onTouchMove(e: React.TouchEvent) {
    const st = g.current
    if (st.mode === 'pinch' && e.touches.length === 2) {
      e.preventDefault()
      const d = dist(e.touches[0], e.touches[1])
      if (st.dist0 > 0) zoomAt(st.s0 * (d / st.dist0), st.fx, st.fy, { ...tRef.current, s: st.s0, x: st.x0, y: st.y0 })
    } else if (st.swipe && e.touches.length === 1) {
      const p = e.touches[0]
      if (Math.abs(p.clientX - st.px) > 10 || Math.abs(p.clientY - st.py) > 10) st.moved = true
    } else if (st.mode === 'pan' && e.touches.length === 1) {
      e.preventDefault()
      const p = e.touches[0]
      const dx = p.clientX - st.px, dy = p.clientY - st.py
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) st.moved = true
      setT(clamp({ s: tRef.current.s, x: st.x0 + dx, y: st.y0 + dy }))
    }
  }

  // A single tap must wait to see whether a second one follows, otherwise every
  // double-tap-to-zoom would also fire the single-tap action.
  const tapTimer = useRef<number | null>(null)
  useEffect(() => () => { if (tapTimer.current) clearTimeout(tapTimer.current) }, [])

  function registerTap(x: number, y: number) {
    const st = g.current
    const now = Date.now()
    if (now - st.lastTap < 300) {
      if (tapTimer.current) { clearTimeout(tapTimer.current); tapTimer.current = null }
      st.lastTap = 0
      toggleZoom(x, y)
      return
    }
    st.lastTap = now
    if (onSingleTap) {
      tapTimer.current = window.setTimeout(() => { tapTimer.current = null; onSingleTap() }, 300)
    }
  }

  function onTouchEnd(e: React.TouchEvent) {
    const st = g.current
    // A sideways flick at 1x moves to the neighbouring photo.
    if (st.swipe && onSwipe && e.changedTouches.length === 1 && e.touches.length === 0) {
      const p = e.changedTouches[0]
      const dx = p.clientX - st.px, dy = p.clientY - st.py
      st.swipe = false
      if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.5) { onSwipe(dx < 0 ? 'next' : 'prev'); return }
    }
    // Only a tap that didn't travel counts — anything else was a pan.
    if (!st.moved && e.changedTouches.length === 1 && st.mode !== 'pinch') {
      const p = e.changedTouches[0]
      registerTap(p.clientX, p.clientY)
    }
    if (e.touches.length === 0) st.mode = ''
  }

  // Wheel zoom. Attached natively, not as onWheel: React registers wheel as a
  // PASSIVE listener, so preventDefault() there is ignored (with a console
  // warning) and the page behind the viewer scrolled along with the zoom.
  useEffect(() => {
    const el = wrap.current
    if (!el) return
    // Scaled by how far the wheel moved, not a fixed step per event: a laptop
    // touchpad sends dozens of tiny wheel events for one light scroll, and a
    // fixed x1.15 each blew the photo up to the 6x limit at the first touch.
    // A touchpad pinch arrives as ctrl+wheel with small deltas, so it is
    // geared higher to feel the same.
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const cur = tRef.current
      const lines = e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? 400 : 1
      const k = Math.exp(-e.deltaY * lines * (e.ctrlKey ? 0.01 : 0.0015))
      zoomAt(cur.s * Math.min(1.25, Math.max(0.8, k)), e.clientX, e.clientY, cur)
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [zoomAt])

  // A drag still in progress when the viewer closes must not leave its window
  // listeners behind, calling setT on an unmounted component.
  const dragEnd = useRef<(() => void) | null>(null)
  useEffect(() => () => dragEnd.current?.(), [])

  // Desktop drag-to-pan.
  function onMouseDown(e: React.MouseEvent) {
    if (tRef.current.s <= 1.01) return
    e.preventDefault()
    const sx = e.clientX, sy = e.clientY
    const { x: bx, y: by, s } = tRef.current
    g.current.moved = false
    const move = (m: MouseEvent) => {
      if (Math.abs(m.clientX - sx) > 3 || Math.abs(m.clientY - sy) > 3) g.current.moved = true
      setT(clamp({ s, x: bx + (m.clientX - sx), y: by + (m.clientY - sy) }))
    }
    const up = () => {
      window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up)
      dragEnd.current = null
    }
    dragEnd.current?.()
    dragEnd.current = up
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
  }

  const zoomed = t.s > 1.01
  return (
    <div
      ref={wrap}
      className={`zoomwrap${fill ? ' fill' : ''}`}
      style={{ touchAction: zoomed ? 'none' : 'pan-y', cursor: zoomed ? 'grab' : 'zoom-in' }}
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onTouchEnd={onTouchEnd}
      onMouseDown={onMouseDown}
      onClick={(e) => {
        // The release of a drag-to-pan is also a click; it must not count as
        // a tap, or every pan of a zoomed photo hid the viewer's buttons.
        if (g.current.moved) { g.current.moved = false; return }
        if (e.detail === 1) registerTap(e.clientX, e.clientY)
      }}
      onDoubleClick={(e) => {
        // The first click of the pair already queued a single tap (which hides
        // the viewer's buttons). A double-click is a zoom, nothing else.
        if (tapTimer.current) { clearTimeout(tapTimer.current); tapTimer.current = null }
        g.current.lastTap = 0
        toggleZoom(e.clientX, e.clientY)
      }}
    >
      <img
        ref={img}
        src={src}
        alt={alt || ''}
        draggable={false}
        style={{
          transform: `translate3d(${t.x}px, ${t.y}px, 0) scale(${t.s})`,
          transition: g.current.mode ? 'none' : 'transform .22s cubic-bezier(.2,.8,.3,1)',
        }}
      />
      {/* The viewer's own zoom buttons carry a reset already. */}
      {zoomed && !controls && (
        <button className="zoom-badge" onClick={(e) => { e.stopPropagation(); setT(IDENT) }}>
          {t.s.toFixed(1)}× · Reset
        </button>
      )}
    </div>
  )
}
