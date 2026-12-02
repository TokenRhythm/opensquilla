// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import { afterEach, describe, expect, it } from 'vitest'

import MarketCard from '@/components/market/MarketCard.vue'
import en from '@/locales/en.json'
import zhHans from '@/locales/zh-Hans.json'
import type { MarketOutdatedRow, MarketSearchRow } from '@/types/market'

// Q1 (select-to-activate) card state machine: a local expert/team offers
// "enable & chat" instead of a bare install; bundled skills stay built-in;
// non-installable plugins keep the note + details; installed rows keep
// uninstall/chat; outdated rows keep "update". Neutral fixtures only (demo.*).

function row(overrides: Partial<MarketSearchRow>): MarketSearchRow {
  return {
    id: 'expert.demo.code-reviewer',
    kind: 'expert',
    name: 'Code Reviewer',
    summary: 'Reviews code against the team conventions',
    tags: ['demo'],
    version: '1.0.0',
    adapter: 'local',
    installable: true,
    ...overrides,
  }
}

const outdated: MarketOutdatedRow = {
  listingId: 'expert.demo.code-reviewer',
  kind: 'expert',
  name: 'Code Reviewer',
  installId: 'install-demo',
  reason: 'pin-moved',
  installedVersion: '1.0.0',
  indexVersion: '1.1.0',
}

let host: HTMLDivElement | null = null
let app: ReturnType<typeof createApp> | null = null

function mountCard(
  r: MarketSearchRow,
  props: Record<string, unknown> = {},
  locale = 'en',
): HTMLDivElement {
  const i18n = createI18n({
    legacy: false,
    locale,
    fallbackLocale: 'en',
    messages: { en, 'zh-Hans': zhHans, zh: zhHans },
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  app = createApp(MarketCard, { row: r, ...props })
  app.use(i18n)
  app.mount(host)
  return host
}

function actionClasses(root: HTMLElement): string[] {
  return [...root.querySelectorAll('.mk-card__actions button')].map(button =>
    button.className.replace('btn ', '').trim(),
  )
}

function click(el: Element): void {
  el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

afterEach(() => {
  app?.unmount()
  app = null
  host?.remove()
  host = null
  document.body.innerHTML = ''
})

describe('MarketCard local expert/team select-to-activate (Q1)', () => {
  it('local expert, uninstalled: offers activate, never a bare install', async () => {
    const root = mountCard(row({ adapter: 'local' }), { canInstall: true })
    await nextTick()
    const classes = actionClasses(root)
    expect(classes).toContain('btn--primary mk-card__activate')
    expect(classes).not.toContain('btn--primary mk-card__install')
    expect(root.querySelector('.mk-card__activate')?.textContent).toContain('Enable & chat')
  })

  it('local team, uninstalled: offers activate, never a bare install', async () => {
    const root = mountCard(row({ id: 'team.demo.squad', kind: 'team', adapter: 'local' }), { canInstall: true })
    await nextTick()
    const classes = actionClasses(root)
    expect(classes).toContain('btn--primary mk-card__activate')
    expect(classes).not.toContain('btn--primary mk-card__install')
  })

  it('activate click emits activate with the listing id', async () => {
    const r = row({ adapter: 'local' })
    const emitted: string[] = []
    const root = mountCard(r, { canInstall: true, onActivate: (id: string) => emitted.push(id) })
    await nextTick()
    click(root.querySelector('.mk-card__activate')!)
    expect(emitted).toEqual([r.id])
  })

  it('local expert, installed: keeps uninstall + chat, drops activate/install', async () => {
    const root = mountCard(row({ adapter: 'local' }), { canInstall: true, installed: true, canChat: true })
    await nextTick()
    const classes = actionClasses(root)
    expect(classes).toContain('btn--primary mk-card__chat')
    expect(classes).toContain('btn--ghost mk-card__uninstall')
    expect(classes).not.toContain('btn--primary mk-card__activate')
    expect(classes).not.toContain('btn--primary mk-card__install')
  })

  it('local expert, outdated: keeps the update install path, not activate', async () => {
    const root = mountCard(row({ adapter: 'local' }), { canInstall: true, outdated })
    await nextTick()
    const classes = actionClasses(root)
    expect(classes).toContain('btn--primary mk-card__install')
    expect(classes).not.toContain('btn--primary mk-card__activate')
    expect(root.querySelector('.mk-card__install')?.textContent).toContain('Update')
  })

  it('local expert, busy installing: activate shows the busy label and is disabled', async () => {
    const root = mountCard(row({ adapter: 'local' }), { canInstall: true, busy: 'install' })
    await nextTick()
    const activate = root.querySelector('.mk-card__activate') as HTMLButtonElement
    expect(activate.textContent).toContain('Enabling')
    expect(activate.disabled).toBe(true)
    expect(activate.getAttribute('aria-busy')).toBe('true')
  })

  it('local expert, canInstall false: no activate / install / uninstall', async () => {
    const root = mountCard(row({ adapter: 'local' }), { canInstall: false })
    await nextTick()
    const classes = actionClasses(root)
    expect(classes).not.toContain('btn--primary mk-card__activate')
    expect(classes).not.toContain('btn--primary mk-card__install')
    expect(classes).not.toContain('btn--ghost mk-card__uninstall')
  })

  it('local expert, installable false: note + details, no activate', async () => {
    const root = mountCard(row({ adapter: 'local', installable: false }), { canInstall: true })
    await nextTick()
    const classes = actionClasses(root)
    expect(classes).not.toContain('btn--primary mk-card__activate')
    expect(root.querySelector('.mk-card__note')?.textContent).toContain('Not installable')
    expect(classes).toContain('btn--ghost mk-card__details')
  })

  it('non-local (bundled) expert still uses the bare install path', async () => {
    const root = mountCard(row({ adapter: 'bundled' }), { canInstall: true })
    await nextTick()
    const classes = actionClasses(root)
    expect(classes).toContain('btn--primary mk-card__install')
    expect(classes).not.toContain('btn--primary mk-card__activate')
  })

  it('zh-Hans local expert shows the translated activate affordance', async () => {
    const root = mountCard(row({ adapter: 'local' }), { canInstall: true }, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-card__activate')?.textContent).toContain('启用并对话')
  })
})

describe('MarketCard four-kind state machine (Q1 regression)', () => {
  it('bundled skill: built-in note, no install / uninstall / activate', async () => {
    const root = mountCard(row({ id: 'skill.demo.browser', kind: 'skill', adapter: 'bundled' }), { canInstall: true })
    await nextTick()
    const classes = actionClasses(root)
    expect(root.querySelector('[data-testid="market-card-builtin"]')?.textContent).toContain('Built in')
    expect(classes).not.toContain('btn--primary mk-card__install')
    expect(classes).not.toContain('btn--ghost mk-card__uninstall')
    expect(classes).not.toContain('btn--primary mk-card__activate')
  })

  it('plugin installable false: note + details only', async () => {
    const root = mountCard(row({ id: 'plugin.demo.tap', kind: 'plugin', adapter: 'tap', installable: false }), { canInstall: true })
    await nextTick()
    const classes = actionClasses(root)
    expect(root.querySelector('.mk-card__note')?.textContent).toContain('Not installable')
    expect(classes).toContain('btn--ghost mk-card__details')
    expect(classes).not.toContain('btn--primary mk-card__activate')
    expect(classes).not.toContain('btn--primary mk-card__install')
  })

  it('installable plugin (tap): bare install, not activate', async () => {
    const root = mountCard(row({ id: 'plugin.demo.tap', kind: 'plugin', adapter: 'tap', installable: true }), { canInstall: true })
    await nextTick()
    const classes = actionClasses(root)
    expect(classes).toContain('btn--primary mk-card__install')
    expect(classes).not.toContain('btn--primary mk-card__activate')
  })

  it('local skill is not an agent listing: bare install, not activate', async () => {
    const root = mountCard(row({ id: 'skill.demo.local', kind: 'skill', adapter: 'local', installable: true }), { canInstall: true })
    await nextTick()
    const classes = actionClasses(root)
    expect(classes).toContain('btn--primary mk-card__install')
    expect(classes).not.toContain('btn--primary mk-card__activate')
  })
})
