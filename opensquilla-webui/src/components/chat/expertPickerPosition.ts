/**
 * Geometry for the anchored expert picker popover.
 *
 * The picker used to be a centered modal: it owned a full-viewport overlay whose
 * `display: grid; place-items: center` flow laid the panel out in the document
 * flow. The product wants the panel anchored to the composer's "choose expert"
 * affordance instead (search on top, icon + localized title + one-line summary
 * per row, "summon more experts" at the bottom), so the position is computed
 * from the trigger's viewport rect and applied as `position: fixed`.
 *
 * This module is deliberately pure: it takes a plain anchor rect and viewport
 * size and returns plain numbers, so the geometry is unit-testable without a
 * DOM, and a zero-size/absent anchor can never collapse the panel back into
 * static flow (the regression this replaced).
 */

export interface AnchorRect {
  top: number
  left: number
  right: number
  bottom: number
  width: number
  height: number
}

export interface ViewportSize {
  width: number
  height: number
}

export interface PickerPlacement {
  /** Viewport-relative left edge, in CSS pixels. */
  left: number
  /** Viewport-relative top edge, in CSS pixels. */
  top: number
  /** Rendered panel width, in CSS pixels. */
  width: number
  /** Scrollable body cap so the panel stays inside the viewport. */
  maxHeight: number
  /** Which side of the anchor the panel sits on. */
  placement: 'above' | 'below'
}

/** Preferred panel width; clamped down to the viewport on narrow windows. */
export const PICKER_WIDTH = 400
/** Preferred panel height cap; the body scrolls past it. */
export const PICKER_MAX_HEIGHT = 460
/** Distance between the anchor edge and the panel. */
export const PICKER_GAP = 8
/** Minimum distance between the panel and every viewport edge. */
export const PICKER_MARGIN = 8
/**
 * Below this much room the panel prefers the side with more space (usually
 * above the composer). Half the preferred cap keeps a usable list visible.
 */
export const PICKER_MIN_USABLE_HEIGHT = 200

function clamp(value: number, min: number, max: number): number {
  if (max < min) return Math.round(min)
  return Math.round(Math.min(Math.max(value, min), max))
}

function finiteOr(value: number, fallback: number): number {
  return Number.isFinite(value) ? value : fallback
}

/**
 * Place the panel against `anchor` inside `viewport`.
 *
 * - Horizontally the panel aligns with the trigger's left edge and is clamped
 *   into the viewport, so a trigger near the right edge never pushes the panel
 *   off screen.
 * - Vertically the panel prefers below the trigger; when that space cannot fit
 *   a usable list and the trigger leaves more room above, it flips above.
 * - `panelHeight` is the measured panel height (0 before the first paint or in
 *   a zero-layout test DOM); the above-placement uses it so a short panel sits
 *   flush against the trigger instead of leaving a gap.
 * - Without an anchor rect the panel is still viewport-fixed and clamped near
 *   the vertical centre-top; it is never laid out in document flow.
 */
export function computePickerPlacement(
  anchor: AnchorRect | null,
  viewport: ViewportSize,
  panelHeight = 0,
): PickerPlacement {
  const viewportWidth = Math.max(1, finiteOr(viewport.width, 1))
  const viewportHeight = Math.max(1, finiteOr(viewport.height, 1))
  const width = Math.round(
    Math.min(PICKER_WIDTH, Math.max(1, viewportWidth - PICKER_MARGIN * 2)),
  )

  if (!anchor) {
    // Global cap: the panel never grows taller than the viewport allows, even
    // when the space in the preferred direction would permit more.
    const maxHeight = Math.round(
      Math.min(PICKER_MAX_HEIGHT, Math.max(1, viewportHeight - PICKER_MARGIN * 2)),
    )
    const left = clamp((viewportWidth - width) / 2, PICKER_MARGIN, Math.max(PICKER_MARGIN, viewportWidth - width - PICKER_MARGIN))
    const top = clamp(
      viewportHeight * 0.2,
      PICKER_MARGIN,
      Math.max(PICKER_MARGIN, viewportHeight - maxHeight - PICKER_MARGIN),
    )
    return { left, top, width, maxHeight, placement: 'below' }
  }

  const anchorTop = finiteOr(anchor.top, 0)
  const anchorBottom = finiteOr(anchor.bottom, anchorTop)
  const anchorLeft = finiteOr(anchor.left, 0)
  const left = clamp(
    anchorLeft,
    PICKER_MARGIN,
    Math.max(PICKER_MARGIN, viewportWidth - width - PICKER_MARGIN),
  )

  const spaceBelow = viewportHeight - anchorBottom - PICKER_GAP - PICKER_MARGIN
  const spaceAbove = anchorTop - PICKER_GAP - PICKER_MARGIN
  const placement: PickerPlacement['placement'] = (
    spaceBelow < PICKER_MIN_USABLE_HEIGHT && spaceAbove > spaceBelow ? 'above' : 'below'
  )
  const room = Math.max(1, placement === 'above' ? spaceAbove : spaceBelow)
  const maxHeight = Math.round(
    Math.min(PICKER_MAX_HEIGHT, room, Math.max(1, viewportHeight - PICKER_MARGIN * 2)),
  )

  if (placement === 'below') {
    const top = Math.min(
      anchorBottom + PICKER_GAP,
      Math.max(PICKER_MARGIN, viewportHeight - maxHeight - PICKER_MARGIN),
    )
    return { left, top: clamp(top, PICKER_MARGIN, viewportHeight - PICKER_MARGIN), width, maxHeight, placement }
  }

  const measured = panelHeight > 0 ? Math.min(panelHeight, maxHeight) : maxHeight
  // Best effort when the trigger itself is (partly) off screen: keep the panel
  // fully inside the viewport even though it can no longer sit flush.
  const upperTop = Math.max(PICKER_MARGIN, viewportHeight - measured - PICKER_MARGIN)
  const top = clamp(anchorTop - PICKER_GAP - measured, PICKER_MARGIN, upperTop)
  return { left, top, width, maxHeight, placement }
}

/** CSS custom-property-free inline style for the fixed panel. */
export function pickerPanelStyle(placement: PickerPlacement): Record<string, string> {
  return {
    position: 'fixed',
    left: `${placement.left}px`,
    top: `${placement.top}px`,
    width: `${placement.width}px`,
    maxHeight: `${placement.maxHeight}px`,
  }
}
