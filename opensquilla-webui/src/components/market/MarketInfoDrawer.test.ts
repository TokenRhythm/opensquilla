// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import { afterEach, describe, expect, it } from 'vitest'

import MarketInfoDrawer from '@/components/market/MarketInfoDrawer.vue'
import en from '@/locales/en.json'
import zhHans from '@/locales/zh-Hans.json'
import type { MarketListingPayload } from '@/types/market'

// The drawer title shares localizedListingTitle with the card: experts show
// their profession (direction/role) with the persona name as fallback, every
// other kind keeps the localized name. Neutral fixtures only (demo.*).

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

function mountDrawer(listing: MarketListingPayload, locale: string): HTMLDivElement {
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

  it('keeps the localized name for team listings', async () => {
    const listing: MarketListingPayload = {
      ...expertListing,
      id: 'team.demo-squad',
      kind: 'team',
      i18n: { zh: { name: '演示小队', profession: 'Delivery' } },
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
