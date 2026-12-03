'use client'

import { useEffect, useRef, useState } from 'react'
import type { AdText } from './ad-text'

export const AD_IMAGE_TYPES = ['image/jpeg', 'image/png', 'image/webp']
export const AD_UPLOAD_MAX_BYTES = 8 * 1024 * 1024
export const AD_MIN_SIDE = 300
const OUTPUT_MAX_SIDE = 2000

export type CropRatio = 'original' | '1:1' | '4:5' | '6:5'
const RATIO_VALUE: Record<Exclude<CropRatio, 'original'>, number> = { '1:1': 1, '4:5': 0.8, '6:5': 1.2 }

/** The crop rectangle (source pixels) for a ratio, a zoom (1 = largest fitting rectangle) and a focus point
 * (0-100 % across the free space). Never distorts: the rectangle keeps the target ratio exactly. */
export function cropRect(width: number, height: number, ratio: CropRatio, zoom: number, focusX: number, focusY: number) {
  let w = width
  let h = height
  if (ratio !== 'original') {
    const r = RATIO_VALUE[ratio]
    if (width / height > r) {
      w = height * r
    } else {
      h = width / r
    }
  }
  const z = Math.min(Math.max(zoom, 1), 4)
  w /= z
  h /= z
  const x = (width - w) * Math.min(Math.max(focusX, 0), 100) / 100
  const y = (height - h) * Math.min(Math.max(focusY, 0), 100) / 100
  return { x: Math.round(x), y: Math.round(y), w: Math.round(w), h: Math.round(h) }
}

/** Output size: the crop, scaled down (never up) so the longest side is at most 2,000 px. */
export function outputSize(w: number, h: number) {
  const scale = Math.min(1, OUTPUT_MAX_SIDE / Math.max(w, h))
  return { w: Math.max(1, Math.round(w * scale)), h: Math.max(1, Math.round(h * scale)) }
}

/** Crop / position an advertising image before upload. "Original" with no zoom sends the file unchanged
 * (the server still resizes large images); any other choice is drawn on a canvas and exported in the same
 * format. Nothing is uploaded here. */
export function AdImageCropper({ file, tx, onDone, onCancel, suggested = 'original' }: {
  file: File
  tx: AdText
  onDone: (blob: Blob, filename: string, size: { w: number; h: number }) => void
  onCancel: () => void
  suggested?: CropRatio
}) {
  const [img, setImg] = useState<HTMLImageElement | null>(null)
  const [error, setError] = useState('')
  const [ratio, setRatio] = useState<CropRatio>(suggested)
  const [zoom, setZoom] = useState(1)
  const [fx, setFx] = useState(50)
  const [fy, setFy] = useState(50)
  const canvas = useRef<HTMLCanvasElement | null>(null)
  useEffect(() => {
    // The object URL lives and dies with this effect run: creating it outside (e.g. in useMemo) would
    // leave a revoked URL behind when React re-runs the effect (StrictMode, remounts).
    const url = URL.createObjectURL(file)
    let live = true
    const image = new Image()
    image.onload = () => { if (live) { setError(''); setImg(image) } }
    image.onerror = () => { if (live) setError(tx('image.error_unreadable')) }
    image.src = url
    return () => {
      live = false
      URL.revokeObjectURL(url)
    }
  }, [file, tx])

  const rect = img ? cropRect(img.naturalWidth, img.naturalHeight, ratio, zoom, fx, fy) : null
  const out = rect ? outputSize(rect.w, rect.h) : null
  const tooSmall = !!out && Math.min(out.w, out.h) < AD_MIN_SIDE

  useEffect(() => {
    if (!img || !rect || !canvas.current) return
    const c = canvas.current
    const preview = outputSize(rect.w, rect.h)
    const scale = Math.min(1, 320 / Math.max(preview.w, preview.h))
    c.width = Math.round(preview.w * scale)
    c.height = Math.round(preview.h * scale)
    c.getContext('2d')?.drawImage(img, rect.x, rect.y, rect.w, rect.h, 0, 0, c.width, c.height)
  }, [img, rect])

  const apply = () => {
    if (!img || !rect || !out) return
    if (ratio === 'original' && zoom === 1 && file.size <= AD_UPLOAD_MAX_BYTES) {
      onDone(file, file.name, { w: img.naturalWidth, h: img.naturalHeight })
      return
    }
    const c = document.createElement('canvas')
    c.width = out.w
    c.height = out.h
    const ctx = c.getContext('2d')
    if (!ctx) {
      setError(tx('image.error_unreadable'))
      return
    }
    ctx.imageSmoothingQuality = 'high'
    ctx.drawImage(img, rect.x, rect.y, rect.w, rect.h, 0, 0, out.w, out.h)
    const type = AD_IMAGE_TYPES.includes(file.type) ? file.type : 'image/jpeg'
    c.toBlob((blob) => {
      if (!blob) {
        setError(tx('image.error_unreadable'))
        return
      }
      if (blob.size > AD_UPLOAD_MAX_BYTES) {
        setError(tx('image.error_too_large'))
        return
      }
      const ext = type === 'image/png' ? 'png' : type === 'image/webp' ? 'webp' : 'jpg'
      onDone(blob, `ad-image.${ext}`, out)
    }, type, 0.9)
  }

  return (
    <div data-testid="ad-image-cropper" className="space-y-3 rounded-lg border border-blue-200 bg-blue-50/40 p-3 text-sm dark:border-blue-900 dark:bg-blue-950/20">
      <p className="font-medium">{tx('image.crop_title')}</p>
      {error ? <p role="alert" className="text-red-600">{error}</p> : null}
      <div className="flex flex-wrap gap-2" role="radiogroup" aria-label={tx('image.crop_ratio')}>
        {(['original', '1:1', '4:5', '6:5'] as CropRatio[]).map((r) => (
          <button key={r} type="button" role="radio" aria-checked={ratio === r}
            className={`rounded-full border px-3 py-1 text-xs ${ratio === r ? 'border-blue-600 bg-blue-600 text-white' : 'border-gray-300 dark:border-gray-600'}`}
            onClick={() => { setRatio(r); setZoom(1); setFx(50); setFy(50) }}>
            {tx(`image.ratio_${r.replace(':', '_')}`)}
          </button>
        ))}
      </div>
      <div className="flex flex-col gap-3 sm:flex-row">
        <canvas ref={canvas} className="max-h-80 max-w-full rounded border border-gray-200 bg-white dark:border-gray-700" aria-label={tx('image.crop_preview')} />
        <div className="flex-1 space-y-2">
          <label className="block text-xs">{tx('image.zoom')}
            <input type="range" min={1} max={3} step={0.05} value={zoom} onChange={(e) => setZoom(Number(e.target.value))} className="block w-full" />
          </label>
          <label className="block text-xs">{tx('image.position_x')}
            <input type="range" min={0} max={100} value={fx} onChange={(e) => setFx(Number(e.target.value))} className="block w-full" />
          </label>
          <label className="block text-xs">{tx('image.position_y')}
            <input type="range" min={0} max={100} value={fy} onChange={(e) => setFy(Number(e.target.value))} className="block w-full" />
          </label>
          {out ? <p className="text-xs text-gray-500" data-testid="crop-output">{tx('image.output_size', { w: out.w, h: out.h })}</p> : null}
          {tooSmall ? <p className="text-xs text-red-600">{tx('image.error_too_small', { min: AD_MIN_SIDE })}</p> : null}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="rounded bg-blue-600 px-3 py-1.5 text-white disabled:opacity-50" disabled={!img || tooSmall}
          onClick={apply}>{tx('image.use_image')}</button>
        <button type="button" className="rounded border px-3 py-1.5" onClick={onCancel}>{tx('common.cancel')}</button>
      </div>
    </div>
  )
}
