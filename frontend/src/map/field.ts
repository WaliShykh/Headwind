import type { Heatmap } from '../api/types'
import { LEVELS, RISK_COLOR } from '../lib/risk'

export type FieldLayer = 'risk' | 'wind' | 'rain' | 'snow'

interface Band {
  starts: [number, number, number, number]
  lowAlpha: [number, number]
  soften: number
}

export const BANDS: Record<FieldLayer, Band> = {
  // Levels already include the load rules; round to the nearest level.
  risk: { starts: [0.5, 1.5, 2.5, 3.5], lowAlpha: [0.11, 0.11], soften: 0.12 },
  // Spec: Moderate 25-34, High 35-44, Severe 45-54, No travel 55+ mph.
  wind: { starts: [25, 35, 45, 55], lowAlpha: [0, 0.22], soften: 0.8 },
  // Spec: 0.10-0.24, 0.25-0.49, 0.50-1.00, over 1.00 in/hr.
  rain: { starts: [10, 25, 50, 100.5], lowAlpha: [0, 0.24], soften: 1.2 },
  // Spec: 0.5-0.9, 1.0-1.9, 2.0-3.0, over 3.0 in/hr.
  snow: { starts: [50, 100, 200, 300.5], lowAlpha: [0, 0.24], soften: 4 },
}

const BAND_ALPHA = [0, 0.42, 0.5, 0.58, 0.66]

function rgb(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}
const BAND_RGB = LEVELS.map((l) => rgb(RISK_COLOR[l]))

export function bandOf(layer: FieldLayer, v: number): number {
  const s = BANDS[layer].starts
  let lvl = 0
  while (lvl < 4 && v >= s[lvl]) lvl++
  return lvl
}

function bandAlpha(band: Band, lvl: number, v: number): number {
  if (lvl > 0) return BAND_ALPHA[lvl]
  const [a0, a1] = band.lowAlpha
  return a0 + (a1 - a0) * Math.min(1, Math.max(0, v / band.starts[0]))
}

export function colourOf(layer: FieldLayer, v: number, out: Uint8ClampedArray | number[], o = 0): void {
  const band = BANDS[layer]
  const lvl = bandOf(layer, v)
  let r = BAND_RGB[lvl][0]
  let g = BAND_RGB[lvl][1]
  let b = BAND_RGB[lvl][2]
  let a = bandAlpha(band, lvl, v)
  // Blend with the band below when just above an edge, so contours are smooth.
  if (lvl > 0) {
    const d = v - band.starts[lvl - 1]
    if (d < band.soften) {
      const t = 0.5 + 0.5 * (d / band.soften)
      const lo = BAND_RGB[lvl - 1]
      r = lo[0] + (r - lo[0]) * t
      g = lo[1] + (g - lo[1]) * t
      b = lo[2] + (b - lo[2]) * t
      a = bandAlpha(band, lvl - 1, band.starts[lvl - 1]) + (a - bandAlpha(band, lvl - 1, band.starts[lvl - 1])) * t
    }
  }
  if (lvl < 4) {
    const d = band.starts[lvl] - v
    if (d < band.soften) {
      const t = 0.5 - 0.5 * (d / band.soften)
      const hi = BAND_RGB[lvl + 1]
      r += (hi[0] - r) * t
      g += (hi[1] - g) * t
      b += (hi[2] - b) * t
      a += (BAND_ALPHA[lvl + 1] - a) * t
    }
  }
  out[o] = r
  out[o + 1] = g
  out[o + 2] = b
  out[o + 3] = a * 255
}

export interface FieldGrid {
  nx: number
  ny: number
  west: number
  south: number
  step: number
  hours: number
  values: Record<FieldLayer, Float32Array>
}

export function buildGrid(h: Heatmap): FieldGrid {
  const step = h.spacing_deg
  const lats = h.cells.map((c) => c[0])
  const lons = h.cells.map((c) => c[1])
  const south = Math.min(...lats) - step
  const west = Math.min(...lons) - step
  const ny = Math.round((Math.max(...lats) + step - south) / step) + 1
  const nx = Math.round((Math.max(...lons) + step - west) / step) + 1
  const size = h.hours * nx * ny
  const make = () => new Float32Array(size).fill(NaN)
  const values: Record<FieldLayer, Float32Array> = { risk: make(), wind: make(), rain: make(), snow: make() }
  const plane = nx * ny
  for (const [lat, lon, levels, wind, rain, snow] of h.cells) {
    const k = Math.round((lat - south) / step) * nx + Math.round((lon - west) / step)
    for (let t = 0; t < h.hours; t++) {
      if (levels[t] < 0) continue
      const idx = t * plane + k
      values.risk[idx] = levels[t]
      // Older cached plans carry levels only; leave the weather layers empty.
      if (wind) {
        values.wind[idx] = wind[t]
        values.rain[idx] = rain[t]
        values.snow[idx] = snow[t]
      }
    }
  }
  return { nx, ny, west, south, step, hours: h.hours, values }
}

export function valuesAt(
  grid: FieldGrid,
  layer: FieldLayer,
  hour: number,
  out: Float32Array = new Float32Array(grid.nx * grid.ny),
): Float32Array {
  const plane = grid.nx * grid.ny
  const t = Math.min(Math.max(hour, 0), grid.hours - 1)
  const h0 = Math.floor(t)
  const h1 = Math.min(h0 + 1, grid.hours - 1)
  const f = t - h0
  const src = grid.values[layer]
  for (let k = 0; k < plane; k++) {
    const a = src[h0 * plane + k]
    const b = src[h1 * plane + k]
    if (a === a && b === b) out[k] = a + (b - a) * f
    else if (a === a) out[k] = f < 0.5 ? a : NaN
    else out[k] = f >= 0.5 ? b : NaN
  }
  return out
}

const mercY = (lat: number) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360))
const latOf = (y: number) => (Math.atan(Math.sinh(y)) * 180) / Math.PI

export class FieldPainter {
  readonly canvas: HTMLCanvasElement
  readonly corners: [[number, number], [number, number], [number, number], [number, number]]
  private readonly grid: FieldGrid
  private readonly image: ImageData
  private readonly ctx: CanvasRenderingContext2D
  private readonly col: { i: Int32Array; f: Float32Array }
  private readonly row: { j: Int32Array; f: Float32Array }
  private readonly frame: Float32Array

  constructor(grid: FieldGrid, canvas: HTMLCanvasElement, maxSide = 420) {
    this.grid = grid
    this.canvas = canvas
    const east = grid.west + (grid.nx - 1) * grid.step
    const north = grid.south + (grid.ny - 1) * grid.step
    this.corners = [
      [grid.west, north],
      [east, north],
      [east, grid.south],
      [grid.west, grid.south],
    ]
    const spanX = ((east - grid.west) * Math.PI) / 180
    const spanY = mercY(north) - mercY(grid.south)
    const scale = maxSide / Math.max(spanX, spanY)
    const w = Math.max(8, Math.round(spanX * scale))
    const h = Math.max(8, Math.round(spanY * scale))
    canvas.width = w
    canvas.height = h
    this.ctx = canvas.getContext('2d')!
    this.image = this.ctx.createImageData(w, h)
    this.frame = new Float32Array(grid.nx * grid.ny)

    const col = { i: new Int32Array(w), f: new Float32Array(w) }
    for (let x = 0; x < w; x++) {
      const g = ((x + 0.5) / w) * (grid.nx - 1)
      col.i[x] = Math.min(Math.floor(g), grid.nx - 2)
      col.f[x] = g - col.i[x]
    }
    const row = { j: new Int32Array(h), f: new Float32Array(h) }
    const yN = mercY(north)
    for (let y = 0; y < h; y++) {
      const lat = latOf(yN - ((y + 0.5) / h) * spanY)
      const g = (lat - grid.south) / grid.step
      row.j[y] = Math.min(Math.max(Math.floor(g), 0), grid.ny - 2)
      row.f[y] = Math.min(Math.max(g - row.j[y], 0), 1)
    }
    this.col = col
    this.row = row
  }

  paint(layer: FieldLayer, hour: number): void {
    const { nx } = this.grid
    const v = valuesAt(this.grid, layer, hour, this.frame)
    const data = this.image.data
    const { width: w, height: h } = this.canvas
    const px = [0, 0, 0, 0]
    let o = 0
    for (let y = 0; y < h; y++) {
      const j = this.row.j[y]
      const fy = this.row.f[y]
      for (let x = 0; x < w; x++, o += 4) {
        const i = this.col.i[x]
        const fx = this.col.f[x]
        const k = j * nx + i
        let sum = 0
        let wsum = 0
        const c00 = v[k]
        const c10 = v[k + 1]
        const c01 = v[k + nx]
        const c11 = v[k + nx + 1]
        let wt = (1 - fx) * (1 - fy)
        if (c00 === c00) {
          sum += c00 * wt
          wsum += wt
        }
        wt = fx * (1 - fy)
        if (c10 === c10) {
          sum += c10 * wt
          wsum += wt
        }
        wt = (1 - fx) * fy
        if (c01 === c01) {
          sum += c01 * wt
          wsum += wt
        }
        wt = fx * fy
        if (c11 === c11) {
          sum += c11 * wt
          wsum += wt
        }
        if (wsum < 0.2) {
          data[o + 3] = 0
          continue
        }
        colourOf(layer, sum / wsum, px)
        const edge = Math.min(1, (wsum - 0.2) / 0.5)
        data[o] = px[0]
        data[o + 1] = px[1]
        data[o + 2] = px[2]
        data[o + 3] = px[3] * edge
      }
    }
    this.ctx.putImageData(this.image, 0, 0)
  }
}
