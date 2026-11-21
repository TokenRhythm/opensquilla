// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import { afterEach, describe, expect, it } from 'vitest'

import MarketCard from '@/components/market/MarketCard.vue'
import en from '@/locales/en.json'
import zhHans from '@/locales/zh-Hans.json'
import type { MarketSearchRow } from '@/types/market'

// ADR 0005: the card localizes name/summary with the same helper as the info
// drawer (localizedListingField), so zh-Hans shows the i18n.zh fields and every
// other locale falls back to the base fields. Neutral fixtures only (demo.*).

const expertRow: MarketSearchRow = {
  id: 'expert.demo.code-reviewer',
  kind: 'expert',
  name: 'Code Reviewer',
  summary: 'Reviews code against the team conventions',
  tags: ['demo'],
  version: '1.0.0',
  adapter: 'bundled',
  installable: true,
  i18n: { zh: { name: '代码审查员', summary: '按团队约定审查代码' } },
}

const skillRow: MarketSearchRow = {
  id: 'skill.browser-use',
  kind: 'skill',
  name: 'browser-use',
  summary: 'Operate and verify webpages in the sidebar.',
  tags: [],
  version: '',
  adapter: 'bundled',
  installable: true,
  i18n: { zh: { summary: '在侧边栏中操作并验证网页。' } },
}

const plainRow: MarketSearchRow = {
  id: 'demo.plain',
  kind: 'plugin',
  name: 'Plain Plugin',
  summary: 'No translation table',
  tags: [],
  version: '',
  adapter: 'tap',
  installable: true,
}

let host: HTMLDivElement | null = null
let app: ReturnType<typeof createApp> | null = null

function mountCard(row: MarketSearchRow, locale: string): HTMLDivElement {
  const i18n = createI18n({
    legacy: false,
    locale,
    fallbackLocale: 'en',
    messages: { en, 'zh-Hans': zhHans, zh: zhHans },
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  app = createApp(MarketCard, { row })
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

describe('MarketCard localization (ADR 0005)', () => {
  it('renders the zh name, summary and aria-label under zh-Hans', async () => {
    const root = mountCard(expertRow, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('代码审查员')
    expect(root.querySelector('.mk-card__summary')?.textContent).toBe('按团队约定审查代码')
    expect(root.querySelector('.mk-card__head')?.getAttribute('aria-label')).toBe('代码审查员')
  })

  it('collapses the zh variant to the zh table', async () => {
    const root = mountCard(expertRow, 'zh')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('代码审查员')
    expect(root.querySelector('.mk-card__summary')?.textContent).toBe('按团队约定审查代码')
  })

  it('falls back to the base fields under en even when zh i18n exists', async () => {
    const root = mountCard(expertRow, 'en')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('Code Reviewer')
    expect(root.querySelector('.mk-card__summary')?.textContent).toBe('Reviews code against the team conventions')
    expect(root.querySelector('.mk-card__head')?.getAttribute('aria-label')).toBe('Code Reviewer')
  })

  it('localizes a bundled skill summary while the name stays the slug', async () => {
    const root = mountCard(skillRow, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('browser-use')
    expect(root.querySelector('.mk-card__summary')?.textContent).toBe('在侧边栏中操作并验证网页。')
  })

  it('falls back to the base fields when the row has no i18n table', async () => {
    const root = mountCard(plainRow, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('Plain Plugin')
    expect(root.querySelector('.mk-card__summary')?.textContent).toBe('No translation table')
  })
})

describe('MarketCard expert title (profession-first)', () => {
  const expertProfRow: MarketSearchRow = {
    id: 'expert.demo.ui-designer',
    kind: 'expert',
    name: 'Pixel Kid',
    summary: 'Designs demo interfaces',
    tags: ['demo'],
    version: '1.0.0',
    adapter: 'bundled',
    installable: true,
    i18n: {
      en: { name: 'Pixel Kid', profession: 'UI Designer' },
      zh: { name: '像素君', profession: 'UI设计师', summary: '演示界面设计' },
    },
  }

  it('renders the zh profession as the expert title under zh-Hans', async () => {
    const root = mountCard(expertProfRow, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('UI设计师')
    expect(root.querySelector('.mk-card__head')?.getAttribute('aria-label')).toBe('UI设计师')
    expect(root.querySelector('.mk-card__summary')?.textContent).toBe('演示界面设计')
  })

  it('collapses the zh variant to the zh profession', async () => {
    const root = mountCard(expertProfRow, 'zh')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('UI设计师')
  })

  it('prefers the en profession under en', async () => {
    const root = mountCard(expertProfRow, 'en')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('UI Designer')
  })

  it('falls back to the persona name when the profession is empty', async () => {
    const row: MarketSearchRow = {
      ...expertProfRow,
      i18n: { zh: { name: '像素君', summary: '演示界面设计' } },
    }
    const root = mountCard(row, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('像素君')
  })

  it('falls back to the base name under en when no en profession exists', async () => {
    const row: MarketSearchRow = {
      ...expertProfRow,
      i18n: { zh: { name: '像素君', profession: 'UI设计师' } },
    }
    const root = mountCard(row, 'en')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('Pixel Kid')
  })

  it('keeps the localized name for team rows', async () => {
    const row: MarketSearchRow = {
      ...expertProfRow,
      id: 'team.demo-squad',
      kind: 'team',
      i18n: { zh: { name: '演示小队', profession: 'Delivery' } },
    }
    const root = mountCard(row, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('演示小队')
  })

  it('keeps the slug name for skill rows even with a zh profession', async () => {
    const row: MarketSearchRow = {
      ...expertProfRow,
      id: 'skill.browser-use',
      kind: 'skill',
      name: 'browser-use',
      i18n: { zh: { profession: '浏览器操作', summary: '在侧边栏中操作并验证网页。' } },
    }
    const root = mountCard(row, 'zh-Hans')
    await nextTick()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('browser-use')
  })
})
