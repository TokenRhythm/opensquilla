// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import { afterEach, describe, expect, it } from 'vitest'

import MarketInfoDrawer from '@/components/market/MarketInfoDrawer.vue'
import en from '@/locales/en.json'
import zhHans from '@/locales/zh-Hans.json'
import type { MarketListingPayload } from '@/types/market'

// The drawer title shares localizedListingTitle with the card: experts and
// teams show their profession (function/role) with the persona name as
// fallback, skills/plugins keep the localized name. The footer mirrors the
// card action state machine. Neutral fixtures only (demo.*).

const expertListing: MarketListingPayload = {
  id: 'expert.demo.ui-designer',
  kind: 'expert',
  name: 'Pixel Kid',
  summary: 'Designs demo interfaces',
  i18n: {
    en: { name: 'Pixel Kid', profession: 'UI Designer' },
    zh: { name: '像素君', profession: 'UI设计师', summary: '演示界面设计' },
  },
}

let host: HTMLDivElement | null = null
let app: ReturnType<typeof createApp> | null = null

function mountDrawer(
  listing: MarketListingPayload,
  locale: string,
  props: Record<string, unknown> = {},
): HTMLDivElement {
  const i18n = createI18n({
    legacy: false,
    locale,
    fallbackLocale: 'en',
    messages: { en, 'zh-Hans': zhHans, zh: zhHans },
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  app = createApp(MarketInfoDrawer, {
    listingId: listing.id,
    listing,
    meta: null,
    loading: false,
    error: null,
    ...props,
  })
  app.use(i18n)
  app.mount(host)
  return host
}

afterEach(() => {
  app?.unmount()
  app = null
  host?.remove()
  host = null
  document.body.innerHTML = ''
})

describe('MarketInfoDrawer expert title (profession-first)', () => {
  it('renders the zh profession as the drawer title under zh-Hans', async () => {
    const root = mountDrawer(expertListing, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-drawer__title')?.textContent).toBe('UI设计师')
    expect(root.querySelector('.mk-drawer__summary')?.textContent).toBe('演示界面设计')
  })

  it('prefers the en profession under en', async () => {
    const root = mountDrawer(expertListing, 'en')
    await nextTick()
    expect(root.querySelector('.mk-drawer__title')?.textContent).toBe('UI Designer')
  })

  it('falls back to the persona name when the profession is empty', async () => {
    const listing: MarketListingPayload = {
      ...expertListing,
      i18n: { zh: { name: '像素君', summary: '演示界面设计' } },
    }
    const root = mountDrawer(listing, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-drawer__title')?.textContent).toBe('像素君')
  })

  it('renders the curated team profession as the drawer title', async () => {
    const listing: MarketListingPayload = {
      ...expertListing,
      id: 'team.demo-squad',
      kind: 'team',
      i18n: { zh: { name: '演示小队', profession: '光模块产业链信号监控专家团' } },
    }
    const root = mountDrawer(listing, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-drawer__title')?.textContent).toBe('光模块产业链信号监控专家团')
  })

  it('falls back to the team name when the curated profession is empty', async () => {
    const listing: MarketListingPayload = {
      ...expertListing,
      id: 'team.demo-squad',
      kind: 'team',
      i18n: { zh: { name: '演示小队' } },
    }
    const root = mountDrawer(listing, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-drawer__title')?.textContent).toBe('演示小队')
  })

  it('keeps the slug name for skill listings even with a zh profession', async () => {
    const listing: MarketListingPayload = {
      ...expertListing,
      id: 'skill.browser-use',
      kind: 'skill',
      name: 'browser-use',
      i18n: { zh: { profession: '浏览器操作', summary: '在侧边栏中操作并验证网页。' } },
    }
    const root = mountDrawer(listing, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-drawer__title')?.textContent).toBe('browser-use')
  })
})

// The drawer footer is the same state machine as the card: an uninstalled row
// installs, an installed row offers uninstall, an outdated install offers
// update, and a bundled skill is built in.
describe('MarketInfoDrawer action state machine', () => {
  const installable: MarketListingPayload = { ...expertListing, installable: true } as MarketListingPayload
  const bundledSkill: MarketListingPayload = {
    id: 'skill.browser-use',
    kind: 'skill',
    name: 'browser-use',
    summary: 'Operate and verify webpages in the sidebar.',
    source: { adapter: 'bundled', identifier: 'builtin/browser-use' },
    installable: true,
  } as MarketListingPayload
  const outdated = {
    listingId: 'expert.demo.ui-designer',
    kind: 'expert' as const,
    name: 'Pixel Kid',
    installId: 'install-demo',
    reason: 'pin-moved',
    installedVersion: '1.0.0',
    indexVersion: '1.1.0',
  }

  function actionClasses(root: HTMLElement): string[] {
    return [...root.querySelectorAll('.mk-drawer__actions button')]
      .map(el => (el as HTMLElement).className)
  }

  it('offers install only for an uninstalled listing', async () => {
    const root = mountDrawer(installable, 'en', { canInstall: true, installed: false })
    await nextTick()
    expect(actionClasses(root).join(' ')).toContain('mk-drawer__install')
    expect(root.querySelector('.mk-drawer__uninstall')).toBeNull()
  })

  it('offers uninstall only for an installed listing', async () => {
    const root = mountDrawer(installable, 'en', { canInstall: true, installed: true })
    await nextTick()
    expect(root.querySelector('.mk-drawer__uninstall')).not.toBeNull()
    expect(root.querySelector('.mk-drawer__install')).toBeNull()
  })

  it('offers update plus uninstall for an installed listing whose pin moved', async () => {
    const root = mountDrawer(installable, 'en', {
      canInstall: true,
      installed: true,
      outdated,
    })
    await nextTick()
    const install = root.querySelector('.mk-drawer__install')
    expect(install?.textContent).toContain('Update')
    expect(install?.textContent).not.toContain('Install')
    expect(root.querySelector('.mk-drawer__uninstall')).not.toBeNull()
  })

  it('renders a bundled skill as built in with details as the only action', async () => {
    const root = mountDrawer(bundledSkill, 'en', { canInstall: true, installed: false })
    await nextTick()
    expect(root.querySelector('.mk-drawer__install')).toBeNull()
    expect(root.querySelector('.mk-drawer__uninstall')).toBeNull()
    expect(root.querySelector('[data-testid="drawer-builtin"]')?.textContent)
      .toContain('Built in')
  })

  it('keeps a non-installable plugin at the not-installable note', async () => {
    const plugin = {
      ...expertListing,
      id: 'plugin.demo.remote',
      kind: 'plugin',
      name: 'Remote Plugin',
      installable: false,
      source: { adapter: 'tap', identifier: 'demo/remote' },
    } as MarketListingPayload
    const root = mountDrawer(plugin, 'en', { canInstall: true })
    await nextTick()
    expect(root.querySelector('.mk-drawer__install')).toBeNull()
    expect(root.querySelector('.mk-drawer__uninstall')).toBeNull()
    expect(root.querySelector('.mk-drawer__note')?.textContent).toContain('Not installable')
  })
})

// t5: the license row always renders. A real upstream license is shown
// verbatim; a missing/blank license or the SkillHub "unknown" sentinel shows
// the source-site/package-LICENSE disclaimer. metadataOnly (cite) entries stay
// non-installable and are never marked commercial-use.
describe('MarketInfoDrawer license display', () => {
  const skillhubBase: MarketListingPayload = {
    id: 'skill.skillhub-demo',
    kind: 'skill',
    name: 'demo-skill',
    summary: 'A demo SkillHub skill',
    source: { adapter: 'cite', identifier: 'skillhub:demo-skill' },
  } as MarketListingPayload

  const citeMeta = {
    riskMarkers: [],
    sourceResolution: { source: 'cite', identifier: 'skillhub:demo-skill' },
    installable: false,
  }

  function licenseText(root: HTMLElement): string {
    return root.querySelector('[data-testid="drawer-license"]')?.textContent ?? ''
  }

  it('shows a real upstream license verbatim', async () => {
    const listing = { ...skillhubBase, license: 'Apache-2.0' } as MarketListingPayload
    const root = mountDrawer(listing, 'en')
    await nextTick()
    expect(licenseText(root)).toBe('Apache-2.0')
    expect(root.textContent).not.toMatch(/commercial|可商用/i)
  })

  it('shows the disclaimer when the license is missing', async () => {
    const root = mountDrawer(skillhubBase, 'en')
    await nextTick()
    expect(licenseText(root)).toBe(en.market.drawer.licenseUnknown)
  })

  it('shows the disclaimer when the license is blank/whitespace', async () => {
    const listing = { ...skillhubBase, license: '   ' } as MarketListingPayload
    const root = mountDrawer(listing, 'en')
    await nextTick()
    expect(licenseText(root)).toBe(en.market.drawer.licenseUnknown)
  })

  it('maps the SkillHub "unknown" sentinel to the en disclaimer', async () => {
    const listing = { ...skillhubBase, license: 'unknown' } as MarketListingPayload
    const root = mountDrawer(listing, 'en')
    await nextTick()
    expect(licenseText(root)).toBe(en.market.drawer.licenseUnknown)
  })

  it('maps the SkillHub "unknown" sentinel to the zh disclaimer', async () => {
    const listing = { ...skillhubBase, license: 'unknown' } as MarketListingPayload
    const root = mountDrawer(listing, 'zh-Hans')
    await nextTick()
    expect(licenseText(root)).toBe(zhHans.market.drawer.licenseUnknown)
  })

  it('keeps a metadataOnly SkillHub entry non-installable with the disclaimer', async () => {
    const listing = { ...skillhubBase, license: 'unknown' } as MarketListingPayload
    const root = mountDrawer(listing, 'en', { canInstall: true, meta: citeMeta })
    await nextTick()
    expect(root.querySelector('.mk-drawer__install')).toBeNull()
    expect(root.querySelector('.mk-drawer__uninstall')).toBeNull()
    expect(root.querySelector('.mk-drawer__note')?.textContent).toContain('Not installable')
    expect(licenseText(root)).toBe(en.market.drawer.licenseUnknown)
    expect(root.textContent).not.toMatch(/commercial|可商用/i)
  })
})
