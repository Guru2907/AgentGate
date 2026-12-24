import { useEffect, useRef } from 'react'

import heroDotsUrl from '@/assets/hero-dots.bin?url'

/**
 * The Home hero artwork as a dot matrix on a canvas: the dots drift in from noise and settle into the picture
 * once (about 1.5 s), then the canvas holds still. About 60 KB of data instead of a 0.9 MB PNG.
 * Data: scripts/make_hero_dots.py. With prefers-reduced-motion the final picture is drawn at once.
 */

type Dots = { cols: number; rows: number; col: Uint16Array; row: Uint16Array; rgb: Uint8Array; seed: Float32Array }

const ASSEMBLE_MS = 900 // one dot's travel time
const STAGGER_MS = 650 // the centre (the gate) settles first, the edges last

function parse(buffer: ArrayBuffer): Dots {
  const view = new DataView(buffer)
  const magic = String.fromCharCode(view.getUint8(0), view.getUint8(1), view.getUint8(2), view.getUint8(3))
  if (magic !== 'AGD1') throw new Error('not a hero dots file')
  const cols = view.getUint16(4, true)
  const rows = view.getUint16(6, true)
  const count = view.getUint32(8, true)
  const col = new Uint16Array(count)
  const row = new Uint16Array(count)
  const rgb = new Uint8Array(count * 3)
  const seed = new Float32Array(count * 2)
  for (let i = 0; i < count; i++) {
    const at = 12 + i * 5
    const index = view.getUint16(at, true)
    col[i] = index % cols
    row[i] = Math.floor(index / cols)
    rgb[i * 3] = view.getUint8(at + 2)
    rgb[i * 3 + 1] = view.getUint8(at + 3)
    rgb[i * 3 + 2] = view.getUint8(at + 4)
    seed[i * 2] = Math.random()
    seed[i * 2 + 1] = Math.random()
  }
  return { cols, rows, col, row, rgb, seed }
}

const easeOut = (t: number) => 1 - (1 - t) ** 3

/** Dots grouped by a coarse colour so each frame needs a few hundred fills, not thousands. */
function buckets(dots: Dots): Map<string, number[]> {
  const groups = new Map<string, number[]>()
  for (let i = 0; i < dots.col.length; i++) {
    const r = dots.rgb[i * 3] & 0xf0
    const g = dots.rgb[i * 3 + 1] & 0xf0
    const b = dots.rgb[i * 3 + 2] & 0xf0
    const key = `rgb(${r + 8},${g + 8},${b + 8})`
    const list = groups.get(key)
    if (list) list.push(i)
    else groups.set(key, [i])
  }
  return groups
}

export function DotMatrixArt({ className }: { className?: string }) {
  const canvasRef = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const context = canvas.getContext('2d')
    if (!context) return
    const ctx: CanvasRenderingContext2D = context
    let frame = 0
    let cancelled = false
    let dots: Dots | null = null
    let groups: Map<string, number[]> = new Map()
    let started = 0
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches

    function size() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      const { width, height } = canvas!.getBoundingClientRect()
      canvas!.width = Math.max(1, Math.round(width * dpr))
      canvas!.height = Math.max(1, Math.round(height * dpr))
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      return { width, height }
    }

    function draw(now: number) {
      if (!dots) return
      const { width, height } = canvas!.getBoundingClientRect()
      // Cover the canvas, anchored to the bottom centre (like object-cover object-bottom).
      const cell = Math.max(width / dots.cols, height / dots.rows)
      const offsetX = (width - dots.cols * cell) / 2
      const offsetY = height - dots.rows * cell
      const centreX = dots.cols / 2
      const centreY = dots.rows * 0.62
      const maxDistance = Math.hypot(centreX, centreY)
      const elapsed = reduced ? Infinity : now - started
      ctx.clearRect(0, 0, width, height)
      let moving = false
      for (const [colour, list] of groups) {
        ctx.fillStyle = colour
        ctx.beginPath()
        for (const i of list) {
          const c = dots.col[i]
          const r = dots.row[i]
          const delay = (Math.hypot(c - centreX, r - centreY) / maxDistance) * STAGGER_MS
          const t = Math.min(1, Math.max(0, (elapsed - delay) / ASSEMBLE_MS))
          if (t <= 0) continue
          if (t < 1) moving = true
          const p = easeOut(t)
          const tx = offsetX + (c + 0.5) * cell
          const ty = offsetY + (r + 0.5) * cell
          const sx = dots.seed[i * 2] * width
          const sy = dots.seed[i * 2 + 1] * height
          const x = sx + (tx - sx) * p
          const y = sy + (ty - sy) * p
          const light = (0.2126 * dots.rgb[i * 3] + 0.7152 * dots.rgb[i * 3 + 1] + 0.0722 * dots.rgb[i * 3 + 2]) / 255
          const radius = cell * (0.18 + 0.3 * light) * (0.4 + 0.6 * p)
          ctx.moveTo(x + radius, y)
          ctx.arc(x, y, radius, 0, Math.PI * 2)
        }
        ctx.fill()
      }
      if (moving || elapsed < STAGGER_MS) frame = requestAnimationFrame(draw)
    }

    fetch(heroDotsUrl)
      .then((response) => {
        if (!response.ok) throw new Error(`hero dots: HTTP ${response.status}`)
        return response.arrayBuffer()
      })
      .then((buffer) => {
        if (cancelled) return
        dots = parse(buffer)
        groups = buckets(dots)
        size()
        started = performance.now()
        frame = requestAnimationFrame(draw)
      })
      .catch(() => {
        /* decorative: if the data can't load, the hero simply shows no artwork */
      })

    // After a resize, redraw the settled picture (no replay of the animation).
    const observer = new ResizeObserver(() => {
      if (!dots) return
      size()
      cancelAnimationFrame(frame)
      started = performance.now() - ASSEMBLE_MS - STAGGER_MS
      draw(performance.now())
    })
    observer.observe(canvas)

    return () => {
      cancelled = true
      cancelAnimationFrame(frame)
      observer.disconnect()
    }
  }, [])

  return <canvas ref={canvasRef} aria-hidden className={className} />
}
