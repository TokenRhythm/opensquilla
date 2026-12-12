import { describe, expect, it } from 'vitest'

import {
  computePickerPlacement,
  PICKER_GAP,
  PICKER_MARGIN,
  PICKER_MAX_HEIGHT,
  PICKER_MIN_USABLE_HEIGHT,
  PICKER_WIDTH,
  pickerPanelStyle,
} from '@/components/chat/expertPickerPosition'

// Pure geometry for the anchored expert picker. The old picker was centered by
// its overlay's `display: grid; place-items: center`; these cases pin the new
// contract: an explicit fixed position derived from the trigger rect, clamped
// inside the viewport, flipping above the composer when the space below is too
// tight.

const viewport = { width: 1024, height: 768 }

function anchorAt(top: number, left: number, width = 120, height = 36) {
  return { top, left, right: left + width, bottom: top + height, width, height }
}

describe('computePickerPlacement', () => {
  it('anchors below the trigger, aligned to its left edge', () => {
    const placement = computePickerPlacement(anchorAt(300, 40), viewport)
    expect(placement.placement).toBe('below')
    expect(placement.left).toBe(40)
    expect(placement.top).toBe(300 + 36 + PICKER_GAP)
    expect(placement.width).toBe(PICKER_WIDTH)
    expect(placement.maxHeight).toBeLessThanOrEqual(PICKER_MAX_HEIGHT)
  })

  it('flips above the trigger when the space below cannot fit a usable list', () => {
    const anchorTop = viewport.height - 60
    const placement = computePickerPlacement(anchorAt(anchorTop, 40), viewport)
    expect(placement.placement).toBe('above')
    expect(placement.top).toBe(anchorTop - PICKER_GAP - PICKER_MAX_HEIGHT)
    expect(placement.top + placement.maxHeight).toBe(anchorTop - PICKER_GAP)
  })

  it('sits flush above the trigger using the measured panel height', () => {
    const anchorTop = viewport.height - 60
    const placement = computePickerPlacement(anchorAt(anchorTop, 40), viewport, 180)
    expect(placement.placement).toBe('above')
    expect(placement.top).toBe(anchorTop - PICKER_GAP - 180)
    expect(placement.maxHeight).toBeGreaterThanOrEqual(180)
  })

  it('clamps a right-edge trigger so the panel stays inside the viewport', () => {
    const placement = computePickerPlacement(anchorAt(120, viewport.width - 30), viewport)
    expect(placement.left + placement.width).toBeLessThanOrEqual(viewport.width - PICKER_MARGIN)
    expect(placement.left).toBe(viewport.width - PICKER_WIDTH - PICKER_MARGIN)
  })

  it('narrows the panel on a narrow window instead of overflowing', () => {
    const narrow = { width: 360, height: 640 }
    const placement = computePickerPlacement(anchorAt(200, 10), narrow)
    expect(placement.width).toBe(360 - PICKER_MARGIN * 2)
    expect(placement.left + placement.width).toBeLessThanOrEqual(narrow.width - PICKER_MARGIN)
  })

  it('still returns a viewport-fixed placement without a trigger rect', () => {
    const placement = computePickerPlacement(null, viewport)
    expect(placement.placement).toBe('below')
    expect(placement.left).toBeGreaterThanOrEqual(PICKER_MARGIN)
    expect(placement.top).toBeGreaterThanOrEqual(PICKER_MARGIN)
    expect(placement.top + placement.maxHeight).toBeLessThanOrEqual(viewport.height - PICKER_MARGIN)
  })

  it('keeps the panel inside the viewport for every anchor position', () => {
    const heights = [320, 640, 768, 900]
    const tops = [0, 40, 300, 600, 860]
    for (const height of heights) {
      const vp = { width: 1024, height }
      for (const top of tops) {
        const placement = computePickerPlacement(anchorAt(top, 60), vp)
        expect(placement.left).toBeGreaterThanOrEqual(PICKER_MARGIN)
        expect(placement.top).toBeGreaterThanOrEqual(PICKER_MARGIN)
        expect(placement.left + placement.width).toBeLessThanOrEqual(vp.width - PICKER_MARGIN)
        expect(placement.top + placement.maxHeight).toBeLessThanOrEqual(vp.height - PICKER_MARGIN)
        expect(placement.maxHeight).toBeGreaterThanOrEqual(1)
      }
    }
  })

  it('prefers below while the room below stays usable', () => {
    const anchorTop = viewport.height - PICKER_MIN_USABLE_HEIGHT - 100
    const placement = computePickerPlacement(anchorAt(anchorTop, 60), viewport)
    expect(placement.placement).toBe('below')
  })
})

describe('pickerPanelStyle', () => {
  it('renders the placement as a fixed, pixel-valued inline style', () => {
    const style = pickerPanelStyle(computePickerPlacement(anchorAt(300, 40), viewport))
    expect(style.position).toBe('fixed')
    expect(style.left).toBe('40px')
    expect(style.top).toBe('344px')
    expect(style.width).toBe('400px')
    expect(style.maxHeight?.endsWith('px')).toBe(true)
  })
})
