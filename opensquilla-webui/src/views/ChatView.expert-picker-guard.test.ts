import { describe, expect, it } from 'vitest'

import chatViewSource from './ChatView.vue?raw'

// Launch-window regression: the expert capability is only announced after the
// session-stream ready gate resolves, so the landing "choose expert" affordance
// and the mounted-expert chip can be clicked while `canChooseExpert` is still
// false. That used to `return` silently; now the click always explains itself.
describe('ChatView expert picker entry', () => {
  function sourceBetween(start: string, end: string): string {
    const from = chatViewSource.indexOf(start)
    expect(from).toBeGreaterThanOrEqual(0)
    const to = chatViewSource.indexOf(end, from + start.length)
    expect(to).toBeGreaterThan(from)
    return chatViewSource.slice(from, to)
  }

  it('toasts instead of returning silently when the picker capability is missing', () => {
    const guard = sourceBetween(
      'function openExpertPicker(anchor: HTMLElement | null = null) {',
      '\n}\n',
    )
    expect(guard).toContain("t('chat.expertPicker.gatewayConnecting')")
    expect(guard).toContain('pushToast')
    // The old silent branch must not come back.
    expect(guard).not.toMatch(/if \(!canChooseExpert\.value\) return/)
    // The dialog opens only once the capability check has passed.
    expect(guard.indexOf('pushToast')).toBeLessThan(guard.indexOf('expertPickerOpen.value = true'))
    // The clicked trigger becomes the popover anchor (anchored, not centered).
    expect(guard).toContain('expertPickerAnchor.value = anchor')
  })

  it('closes an open picker with the same explanation when the gateway drops the capability', () => {
    const watcher = sourceBetween('watch(canChooseExpert, available => {', '\n})\n')
    expect(watcher).toContain('expertPickerOpen.value = false')
    expect(watcher).toContain("t('chat.expertPicker.gatewayConnecting')")
  })

  it('passes the anchor through and routes the footer link to the market expert board', () => {
    expect(chatViewSource).toContain(':anchor="expertPickerAnchor"')
    expect(chatViewSource).toContain('@browse="browseExpertMarket"')
    const browse = sourceBetween('function browseExpertMarket() {', '\n}\n')
    expect(browse).toContain('expertPickerOpen.value = false')
    expect(browse).toContain("path: '/market'")
    expect(browse).toContain("kind: 'expert'")
  })

  it('keeps the r3 single picker entry and draft Back semantics', () => {
    expect(chatViewSource).toContain('@choose-expert="openExpertPicker"')
    expect(chatViewSource).toContain(':enabled="canChooseExpert"')
    expect(chatViewSource).toContain('goToDraft({ agentId, replace: isDraftRoute() })')
  })
})
