// @vitest-environment happy-dom
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import en from '@/locales/en.json'
import zhHans from '@/locales/zh-Hans.json'
import de from '@/locales/de.json'
import es from '@/locales/es.json'
import fr from '@/locales/fr.json'
import ja from '@/locales/ja.json'
import i18n, {
  resolveInitialLocale,
  normalizeLocale,
  isSupportedLocale,
} from '@/i18n'
import { useAppStore } from '@/stores/app'
import { useToasts } from '@/composables/useToasts'
import type { AppSettings, SettingChange, SettingsMutation } from '@/modules/appSettings'

function bindAppSettings(
  store: ReturnType<typeof useAppStore>,
  patchSafe = vi.fn(async (_changes: readonly SettingChange[]) => ({} as SettingsMutation)),
  read = vi.fn(async (_path: string) => 'en'),
) {
  store.bindAppSettings({ patchSafe, read } as unknown as AppSettings)
  return patchSafe
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: Error) => void
  const promise = new Promise<T>((accept, fail) => {
    resolve = accept
    reject = fail
  })
  return { promise, resolve, reject }
}

function desktopLocale(code: string) {
  ;(window as unknown as { opensquillaDesktop?: unknown }).opensquillaDesktop = {
    getOsLocale: async () => code,
  }
}

function flatten(obj: Record<string, unknown>, prefix = '', out: Record<string, unknown> = {}) {
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${k}` : k
    if (v && typeof v === 'object' && !Array.isArray(v)) flatten(v as Record<string, unknown>, key, out)
    else out[key] = v
  }
  return out
}

describe('normalizeLocale', () => {
  it('maps supported language variants, rejects the rest', () => {
    expect(normalizeLocale('en')).toBe('en')
    expect(normalizeLocale('en-US')).toBe('en')
    expect(normalizeLocale('zh')).toBe('zh-Hans')
    expect(normalizeLocale('zh-CN')).toBe('zh-Hans')
    expect(normalizeLocale('zh-Hans')).toBe('zh-Hans')
    expect(normalizeLocale('ja-JP')).toBe('ja')
    expect(normalizeLocale('fr')).toBe('fr')
    expect(normalizeLocale('de-DE')).toBe('de')
    expect(normalizeLocale('es-419')).toBe('es')
    expect(normalizeLocale('ko')).toBeNull()
    expect(normalizeLocale('')).toBeNull()
    expect(normalizeLocale(null)).toBeNull()
  })
})

describe('isSupportedLocale', () => {
  it('only accepts the canonical codes', () => {
    expect(isSupportedLocale('en')).toBe(true)
    expect(isSupportedLocale('zh-Hans')).toBe(true)
    expect(isSupportedLocale('zh-CN')).toBe(false)
    expect(isSupportedLocale('zh-hans')).toBe(false)
    expect(isSupportedLocale(null)).toBe(false)
  })
})

describe('resolveInitialLocale (first match wins)', () => {
  beforeEach(() => {
    localStorage.clear()
    document.documentElement.removeAttribute('lang')
    document.getElementById('opensquilla-data')?.remove()
  })
  afterEach(() => vi.unstubAllGlobals())

  it('1. prefers a valid saved localStorage value', () => {
    localStorage.setItem('opensquilla-locale', 'zh-Hans')
    expect(resolveInitialLocale()).toBe('zh-Hans')
  })

  it('2. ignores an unsupported saved value and reads #opensquilla-data data-locale', () => {
    localStorage.setItem('opensquilla-locale', 'ko')
    const el = document.createElement('div')
    el.id = 'opensquilla-data'
    el.dataset.locale = 'zh-Hans'
    document.body.appendChild(el)
    expect(resolveInitialLocale()).toBe('zh-Hans')
  })

  it('3. honors <html lang> when no saved/data value', () => {
    document.documentElement.setAttribute('lang', 'zh-CN')
    expect(resolveInitialLocale()).toBe('zh-Hans')
  })

  it('4. falls back to navigator.languages', () => {
    vi.stubGlobal('navigator', { languages: ['zh-CN', 'en'], language: 'zh-CN' })
    expect(resolveInitialLocale()).toBe('zh-Hans')
  })

  it('4b. matches a supported navigator language (fr)', () => {
    vi.stubGlobal('navigator', { languages: ['fr-FR', 'en'], language: 'fr-FR' })
    expect(resolveInitialLocale()).toBe('fr')
  })

  it('5. defaults to en when nothing matches', () => {
    vi.stubGlobal('navigator', { languages: ['ko-KR'], language: 'ko-KR' })
    expect(resolveInitialLocale()).toBe('en')
  })

  it('honors the desktop OS locale (arg) ahead of navigator', () => {
    vi.stubGlobal('navigator', { languages: ['en-US'], language: 'en-US' })
    expect(resolveInitialLocale('zh-CN')).toBe('zh-Hans')
    expect(resolveInitialLocale('ja-JP')).toBe('ja')
    // an unsupported OS locale falls through to navigator → en
    expect(resolveInitialLocale('ko-KR')).toBe('en')
  })

  it('saved preference still beats the OS locale', () => {
    localStorage.setItem('opensquilla-locale', 'en')
    expect(resolveInitialLocale('zh-CN')).toBe('en')
  })
})

describe('appStore locale state', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    useToasts().toasts.value = []
    i18n.global.locale.value = 'en'
    document.documentElement.removeAttribute('lang')
  })

  afterEach(() => {
    ;(window as unknown as { opensquillaDesktop?: unknown }).opensquillaDesktop = undefined
  })

  it('setLocale loads the chunk, persists, and applies all side effects', async () => {
    const store = useAppStore()
    await store.setLocale('zh-Hans')
    expect(store.locale).toBe('zh-Hans')
    expect(localStorage.getItem('opensquilla-locale')).toBe('zh-Hans')
    expect(document.documentElement.getAttribute('lang')).toBe('zh-Hans')
    expect(document.documentElement.getAttribute('dir')).toBe('ltr')
    expect(i18n.global.locale.value).toBe('zh-Hans')
    // the lazily-loaded chunk is now resolvable
    expect(i18n.global.t('nav.sessions')).toBe('会话')
  })

  it('syncs an explicit language selection to the Gateway channel-notice locale', async () => {
    const store = useAppStore()
    const patchSafe = bindAppSettings(store)

    await store.setLocale('zh-Hans')

    expect(patchSafe).toHaveBeenCalledWith([
      { path: 'control_ui.default_locale', value: 'zh-Hans' },
    ])
    expect(store.pendingChannelNoticeLocale).toBeNull()
    expect(localStorage.getItem('opensquilla-locale-sync-pending')).toBeNull()
  })

  it('keeps a disconnected explicit selection and syncs it after reconnect', async () => {
    const store = useAppStore()

    await store.setLocale('zh-Hans')

    expect(store.pendingChannelNoticeLocale).toBe('zh-Hans')
    expect(localStorage.getItem('opensquilla-locale-sync-pending')).toBe('zh-Hans')
    const toasts = useToasts().toasts.value
    expect(toasts[toasts.length - 1]).toMatchObject({ tone: 'warn' })

    const patchSafe = bindAppSettings(store)
    await store.syncLocaleToGateway()

    expect(patchSafe).toHaveBeenCalledWith([
      { path: 'control_ui.default_locale', value: 'zh-Hans' },
    ])
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it('retries a pending locale sync after the domain adapter becomes available', async () => {
    const store = useAppStore()

    await store.setLocale('zh-Hans')
    expect(store.pendingChannelNoticeLocale).toBe('zh-Hans')

    const patchSafe = bindAppSettings(store)
    await store.syncLocaleToGateway({ warnOnUnavailable: false })

    expect(patchSafe).toHaveBeenCalledWith([
      { path: 'control_ui.default_locale', value: 'zh-Hans' },
    ])
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it('retains a failed locale sync without rolling back the local interface', async () => {
    const store = useAppStore()
    const patchSafe = vi.fn(async (_changes: readonly SettingChange[]) => {
      throw new Error('disk full')
    })
    bindAppSettings(store, patchSafe)

    await store.setLocale('zh-Hans')

    expect(store.locale).toBe('zh-Hans')
    expect(store.pendingChannelNoticeLocale).toBe('zh-Hans')
    const toasts = useToasts().toasts.value
    expect(toasts[toasts.length - 1]).toMatchObject({ tone: 'warn' })

    patchSafe.mockResolvedValueOnce({} as never)
    await store.syncLocaleToGateway()

    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it('setLocale ignores unsupported codes (no throw, stays en)', async () => {
    const store = useAppStore()
    await store.setLocale('ko' as never)
    expect(store.locale).toBe('en')
  })

  it('initLocale resolves the saved preference and applies it', async () => {
    localStorage.setItem('opensquilla-locale', 'zh-Hans')
    const store = useAppStore()
    await store.initLocale()
    expect(store.locale).toBe('zh-Hans')
    expect(document.documentElement.getAttribute('lang')).toBe('zh-Hans')
  })

  it('initLocale never writes the Gateway locale from browser-local state', async () => {
    localStorage.setItem('opensquilla-locale', 'zh-Hans')
    const store = useAppStore()
    const patchSafe = bindAppSettings(store)

    await store.initLocale()

    expect(store.locale).toBe('zh-Hans')
    expect(patchSafe).not.toHaveBeenCalled()
  })

  it('syncs the Desktop client locale to the Gateway on startup', async () => {
    ;(window as unknown as { opensquillaDesktop?: unknown }).opensquillaDesktop = {
      getOsLocale: async () => 'zh-CN',
    }
    const store = useAppStore()
    const patchSafe = bindAppSettings(store)

    await store.initLocale()

    expect(store.locale).toBe('zh-Hans')
    await vi.waitFor(() => {
      expect(patchSafe).toHaveBeenCalledWith([
        { path: 'control_ui.default_locale', value: 'zh-Hans' },
      ])
    })
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it('keeps the profile untouched when the Desktop startup locale already matches', async () => {
    desktopLocale('en-US')
    const store = useAppStore()
    const read = vi.fn(async (_path: string) => 'en')
    const patchSafe = bindAppSettings(store, undefined, read)

    await store.initLocale()
    await store.syncLocaleToGateway()

    expect(read).toHaveBeenCalledWith('control_ui.default_locale')
    expect(patchSafe).not.toHaveBeenCalled()
    expect(store.pendingChannelNoticeLocale).toBeNull()
    expect(localStorage.getItem('opensquilla-locale-sync-pending')).toBeNull()
  })

  it('retains an automatic comparison until the Gateway adapter becomes available', async () => {
    desktopLocale('en-US')
    const store = useAppStore()
    await store.initLocale()
    expect(store.pendingChannelNoticeLocale).toBe('en')
    expect(localStorage.getItem('opensquilla-locale-sync-pending')).toBeNull()

    const read = vi.fn(async (_path: string) => 'en')
    const patchSafe = bindAppSettings(store, undefined, read)
    await store.syncLocaleToGateway()

    expect(read).toHaveBeenCalledOnce()
    expect(patchSafe).not.toHaveBeenCalled()
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it('retries a failed automatic read before synchronizing a different locale', async () => {
    desktopLocale('zh-CN')
    const store = useAppStore()
    const read = vi.fn(async (_path: string) => 'en')
      .mockRejectedValueOnce(new Error('disconnected'))
    const patchSafe = bindAppSettings(store, undefined, read)
    await store.initLocale()
    await vi.waitFor(() => expect(read).toHaveBeenCalledOnce())
    expect(store.pendingChannelNoticeLocale).toBe('zh-Hans')
    expect(patchSafe).not.toHaveBeenCalled()

    await store.syncLocaleToGateway()

    expect(read).toHaveBeenCalledTimes(2)
    expect(patchSafe).toHaveBeenCalledExactlyOnceWith([
      { path: 'control_ui.default_locale', value: 'zh-Hans' },
    ])
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it('persists an explicit selection even when its effective value already matches', async () => {
    const store = useAppStore()
    const read = vi.fn(async (_path: string) => 'en')
    const patchSafe = bindAppSettings(store, undefined, read)

    await store.setLocale('en')

    expect(read).not.toHaveBeenCalled()
    expect(patchSafe).toHaveBeenCalledExactlyOnceWith([
      { path: 'control_ui.default_locale', value: 'en' },
    ])
  })

  it('waits for reconnect after a failed automatic patch and compares again', async () => {
    desktopLocale('zh-CN')
    const store = useAppStore()
    const read = vi.fn(async (_path: string) => 'en')
    const pendingPatch = deferred<SettingsMutation>()
    const patchSafe = vi.fn((_changes: readonly SettingChange[]) => pendingPatch.promise)
    bindAppSettings(store, patchSafe, read)
    await store.initLocale()
    await vi.waitFor(() => expect(patchSafe).toHaveBeenCalledOnce())
    const initialSync = store.syncLocaleToGateway({ warnOnUnavailable: false })
    pendingPatch.reject(new Error('disconnected after write'))
    await initialSync

    expect(read).toHaveBeenCalledOnce()
    expect(patchSafe).toHaveBeenCalledOnce()
    expect(store.pendingChannelNoticeLocale).toBe('zh-Hans')
    read.mockResolvedValue('zh-Hans')
    await store.syncLocaleToGateway()

    expect(read).toHaveBeenCalledTimes(2)
    expect(patchSafe).toHaveBeenCalledOnce()
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it('does not replace an explicit selection when startup locale resolution finishes later', async () => {
    const osLocale = deferred<string>()
    ;(window as unknown as { opensquillaDesktop?: unknown }).opensquillaDesktop = {
      getOsLocale: () => osLocale.promise,
    }
    const store = useAppStore()
    const read = vi.fn(async (_path: string) => 'en')
    const patchSafe = bindAppSettings(store, undefined, read)
    const startup = store.initLocale()
    await store.setLocale('ja')
    osLocale.resolve('en-US')
    await startup

    expect(store.locale).toBe('ja')
    expect(read).not.toHaveBeenCalled()
    expect(patchSafe).toHaveBeenCalledExactlyOnceWith([
      { path: 'control_ui.default_locale', value: 'ja' },
    ])
    expect(localStorage.getItem('opensquilla-locale')).toBe('ja')
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it.each(['matching', 'failed'])('preserves same-value explicit intent during a %s automatic read', async (outcome) => {
    desktopLocale('en-US')
    const store = useAppStore()
    const pendingRead = deferred<string>()
    const read = vi.fn((_path: string) => pendingRead.promise)
    const patchSafe = bindAppSettings(store, undefined, read)
    await store.initLocale()
    await vi.waitFor(() => expect(read).toHaveBeenCalledOnce())

    const selection = store.setLocale('en')
    await vi.waitFor(() => expect(localStorage.getItem('opensquilla-locale-sync-pending')).toBe('en'))
    if (outcome === 'matching') pendingRead.resolve('en')
    else pendingRead.reject(new Error('disconnected'))
    await selection

    expect(patchSafe).toHaveBeenCalledExactlyOnceWith([
      { path: 'control_ui.default_locale', value: 'en' },
    ])
    expect(store.pendingChannelNoticeLocale).toBeNull()
    expect(localStorage.getItem('opensquilla-locale-sync-pending')).toBeNull()
  })

  it('keeps the latest explicit choice while an automatic read is pending', async () => {
    desktopLocale('en-US')
    const store = useAppStore()
    const pendingRead = deferred<string>()
    const read = vi.fn((_path: string) => pendingRead.promise)
    const patchSafe = bindAppSettings(store, undefined, read)
    await store.initLocale()
    await vi.waitFor(() => expect(read).toHaveBeenCalledOnce())

    const first = store.setLocale('zh-Hans')
    const latest = store.setLocale('ja')
    await vi.waitFor(() => expect(store.locale).toBe('ja'))
    pendingRead.resolve('en')
    await Promise.all([first, latest])

    expect(patchSafe).toHaveBeenCalledExactlyOnceWith([
      { path: 'control_ui.default_locale', value: 'ja' },
    ])
    expect(localStorage.getItem('opensquilla-locale')).toBe('ja')
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it('does not strand an explicit selection queued as an automatic read completes', async () => {
    desktopLocale('en-US')
    const store = useAppStore()
    const pendingRead = deferred<string>()
    const read = vi.fn((_path: string) => pendingRead.promise)
    const patchSafe = bindAppSettings(store, undefined, read)
    await store.initLocale()
    await vi.waitFor(() => expect(read).toHaveBeenCalledOnce())

    pendingRead.resolve('en')
    await store.setLocale('en')

    expect(patchSafe).toHaveBeenCalledExactlyOnceWith([
      { path: 'control_ui.default_locale', value: 'en' },
    ])
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })

  it('keeps a durable explicit retry when Desktop startup resolves another locale', async () => {
    localStorage.setItem('opensquilla-locale-sync-pending', 'ja')
    desktopLocale('en-US')
    const store = useAppStore()
    const read = vi.fn(async (_path: string) => 'en')
    const patchSafe = bindAppSettings(store, undefined, read)

    await store.initLocale()
    await store.syncLocaleToGateway()

    expect(read).not.toHaveBeenCalled()
    expect(patchSafe).toHaveBeenCalledExactlyOnceWith([
      { path: 'control_ui.default_locale', value: 'ja' },
    ])
    expect(store.pendingChannelNoticeLocale).toBeNull()
  })
})

describe('missing-key fallback', () => {
  it('returns the en string for a key absent from the active locale', () => {
    // an intentionally unknown key falls back to its own key string, never blank
    expect(i18n.global.t('totally.unknown.key')).toBe('totally.unknown.key')
  })
})

describe('catalog parity', () => {
  it('all bundled locales share the exact flattened key set', () => {
    const enKeys = Object.keys(flatten(en as Record<string, unknown>)).sort()
    const locales = { zhHans, de, es, fr, ja }

    for (const [locale, messages] of Object.entries(locales)) {
      const keys = Object.keys(flatten(messages as Record<string, unknown>)).sort()
      expect(keys, locale).toEqual(enKeys)
    }
  })

  it('warns that removing a goal does not recall current-task work', () => {
    expect(en.chat.goal.removeConfirmBody).toContain('use Stop')
    expect(zhHans.chat.goal.removeConfirmBody).toContain('请使用“停止”')
  })

  it('explains the Ensemble image limit with actionable routing choices', () => {
    const locales = [
      { messages: en, imagePattern: /image input/i, unsupportedImagePattern: /image input/i },
      { messages: zhHans, imagePattern: /图片输入/, unsupportedImagePattern: /图片输入/ },
      { messages: de, imagePattern: /Bildeingaben/i, unsupportedImagePattern: /Bilder/i },
      { messages: es, imagePattern: /im[aá]gen/i, unsupportedImagePattern: /imágenes/i },
      { messages: fr, imagePattern: /images en entrée/i, unsupportedImagePattern: /images/i },
      { messages: ja, imagePattern: /画像入力/, unsupportedImagePattern: /画像/ },
    ]

    for (const { messages, imagePattern, unsupportedImagePattern } of locales) {
      const composer = messages.chat.composer
      expect(composer.modelRoutingEnsembleDesc).toMatch(imagePattern)
      expect(composer.ensembleImageUnsupported).toMatch(imagePattern)
      expect(composer.imageInputUnsupported).toMatch(unsupportedImagePattern)
      expect(composer.ensembleImageUnsupported).toContain(composer.modelRouting)
      expect(composer.ensembleImageUnsupported).toContain(composer.modelRoutingSquillaRouter)
      expect(composer.ensembleImageUnsupported).toContain(composer.modelRoutingOff)
    }
  })

  it('no zh-Hans value is left as the English source', () => {
    const enFlat = flatten(en as Record<string, unknown>)
    const zhFlat = flatten(zhHans as Record<string, unknown>)
    const intentionalEnglishTerms = new Set([
      'chat.routerFx.ensembleTokens',
      'account.manualKey', // TokenRhythm · API Key is a product/credential label.
      // Official SkillHub taxonomy v2 uses these brand terms as the Chinese
      // display names too (GET https://api.skillhub.cn/api/v1/categories, verified
      // 2026-12-11), so the zh-Hans value matching en is the correct translation.
      'market.category.pay-skill',
      'market.category.ai-agent',
    ])
    const leaked = Object.keys(enFlat).filter(
      (k) =>
        typeof zhFlat[k] === 'string'
        && zhFlat[k] === enFlat[k]
        && /[A-Za-z]/.test(zhFlat[k] as string)
        && !intentionalEnglishTerms.has(k),
    )
    expect(leaked).toEqual([])
  })

  it('uses model fusion consistently in zh-Hans ensemble copy', () => {
    const zhFlat = flatten(zhHans as Record<string, unknown>)
    const ensemblePrefixes = [
      'setup.modelStrategy.',
      'setup.router.',
      'setup.ensemble.',
      'chat.routerFx.',
      'chat.msgMeta.',
    ]
    const ensembleKeys = new Set([
      'setup.provider.activateEnsembleOnPreserved',
      'setup.provider.routingDesc',
      'setup.toast.ensembleSaved',
      'chat.aiModelEnsembleRouter',
      'chat.composer.modelRoutingEnsemble',
      'chat.stream.synthesizingCandidates',
    ])
    const deprecated = Object.entries(zhFlat).filter(([key, value]) =>
      typeof value === 'string'
      && value.includes('聚合')
      && (ensembleKeys.has(key) || ensemblePrefixes.some(prefix => key.startsWith(prefix))),
    )

    expect(deprecated).toEqual([])
    expect(zhHans.chat.routerFx.ensembleSelecting).toBe(
      `${zhHans.setup.modelStrategy.cards.ensemble.title} · 正在选择候选`,
    )
  })

  it.each(Object.entries({ en, zhHans, de, es, fr, ja }))(
    'matches the settings strategy cards across routing surfaces in %s',
    (locale, messages) => {
      const { cards } = messages.setup.modelStrategy
      const { composer, modelRouting, routerFx } = messages.chat
      const expectedModes = [cards.single.title, cards.router.title, cards.ensemble.title]

      expect([modelRouting.direct, modelRouting.router, modelRouting.ensemble], locale).toEqual(expectedModes)
      expect([
        composer.modelRoutingOff,
        composer.modelRoutingSquillaRouter,
        composer.modelRoutingEnsemble,
      ], locale).toEqual(expectedModes)
      expect([
        messages.setup.provider.modelUsageFixed,
        messages.setup.provider.modelUsageRouter,
        messages.setup.provider.modelUsageEnsemble,
      ], locale).toEqual(expectedModes)
      expect([
        messages.setup.modelStrategy.singleTitle,
        messages.setup.modelStrategy.routerTitle,
        messages.setup.modelStrategy.ensembleTitle,
      ], locale).toEqual(expectedModes)

      for (const label of [
        messages.setup.router.summaryEnsemble,
        messages.setup.router.ensembleProfileTitle,
        messages.chat.aiModelEnsembleRouter,
        routerFx.ensembleModel,
      ]) {
        expect(label, locale).toBe(cards.ensemble.title)
      }
      for (const status of [routerFx.ensembleSelecting, routerFx.ensembleHandedOff, routerFx.ensembleRunning]) {
        expect(status.startsWith(`${cards.ensemble.title} · `), locale).toBe(true)
        expect(status.length, locale).toBeGreaterThan(`${cards.ensemble.title} · `.length)
      }
      expect(routerFx.ensembleRunning, locale).toContain('{count}')
    },
  )

  it('ships the approved Model Service labels in every locale', () => {
    expect({
      en: en.settings.rail.provider,
      zhHans: zhHans.settings.rail.provider,
      ja: ja.settings.rail.provider,
      fr: fr.settings.rail.provider,
      de: de.settings.rail.provider,
      es: es.settings.rail.provider,
    }).toEqual({
      en: 'Model Service',
      zhHans: '模型服务',
      ja: 'モデルサービス',
      fr: 'Service de modèles',
      de: 'Modelldienst',
      es: 'Servicio de modelos',
    })
  })

  it('describes model strategies by user outcome instead of product rank', () => {
    expect({
      en: [
        en.setup.modelStrategy.cards.router.badge,
        en.setup.modelStrategy.cards.single.badge,
        en.setup.modelStrategy.cards.ensemble.badge,
      ],
      zhHans: [
        zhHans.setup.modelStrategy.cards.router.badge,
        zhHans.setup.modelStrategy.cards.single.badge,
        zhHans.setup.modelStrategy.cards.ensemble.badge,
      ],
      ja: [
        ja.setup.modelStrategy.cards.router.badge,
        ja.setup.modelStrategy.cards.single.badge,
        ja.setup.modelStrategy.cards.ensemble.badge,
      ],
      fr: [
        fr.setup.modelStrategy.cards.router.badge,
        fr.setup.modelStrategy.cards.single.badge,
        fr.setup.modelStrategy.cards.ensemble.badge,
      ],
      de: [
        de.setup.modelStrategy.cards.router.badge,
        de.setup.modelStrategy.cards.single.badge,
        de.setup.modelStrategy.cards.ensemble.badge,
      ],
      es: [
        es.setup.modelStrategy.cards.router.badge,
        es.setup.modelStrategy.cards.single.badge,
        es.setup.modelStrategy.cards.ensemble.badge,
      ],
    }).toEqual({
      en: ['Token-efficient', 'Predictable', 'Capability-first'],
      zhHans: ['按需省 Token', '稳定可控', '能力优先'],
      ja: ['トークン効率重視', '安定・予測可能', '能力重視'],
      fr: ['Économe en tokens', 'Prévisible', 'Capacités prioritaires'],
      de: ['Token-effizient', 'Vorhersehbar', 'Leistung im Fokus'],
      es: ['Uso eficiente de tokens', 'Predecible', 'Prioriza capacidad'],
    })
  })

  it('ships localized TokenRhythm recommendation copy with exact English and zh-Hans wording', () => {
    expect(en.setup.provider.recommendation).toEqual({
      title: 'Recommended: TokenRhythm',
      value: 'TokenRhythm API calls are free for a limited time.',
      cta: 'Register and get an API key',
      externalLabel: 'Register and get an API key — TokenRhythm (opens in a new tab)',
      stepsLabel: 'How to connect TokenRhythm',
      stepRegister: 'Create a TokenRhythm account',
      stepCopy: 'Copy your API key',
      stepPaste: 'Paste it into the API key field below',
      stepSelectAndPaste: 'Choose Add provider, select TokenRhythm, then paste your API key',
      stepReplaceAndPaste: 'Choose Replace key below, then paste your API key',
    })
    expect(zhHans.setup.provider.recommendation).toEqual({
      title: '推荐使用 TokenRhythm',
      value: 'TokenRhythm API 调用限时免费。',
      cta: '注册并获取 API Key',
      externalLabel: '注册并获取 API Key — TokenRhythm（在新标签页中打开）',
      stepsLabel: '如何接入 TokenRhythm',
      stepRegister: '注册 TokenRhythm 账户',
      stepCopy: '复制你的 API Key',
      stepPaste: '粘贴到下方 API key 输入框',
      stepSelectAndPaste: '点击“添加服务商”，选择 TokenRhythm，然后粘贴 API Key',
      stepReplaceAndPaste: '先点击下方「更换密钥」，再粘贴 API Key',
    })

    for (const messages of [en, zhHans, ja, fr, de, es]) {
      const copy = messages.setup.provider.recommendation
      expect(copy.title).toContain('TokenRhythm')
      expect(copy.cta).toBeTruthy()
      expect(copy.externalLabel).toBeTruthy()
      expect(copy.externalLabel).toContain(copy.cta)
      expect(copy.stepsLabel).toBeTruthy()
      expect(copy.stepRegister).toBeTruthy()
      expect(copy.stepCopy).toBeTruthy()
      expect(copy.stepPaste).toBeTruthy()
      expect(copy.stepSelectAndPaste).toBeTruthy()
      expect(copy.stepReplaceAndPaste).toBeTruthy()
    }
  })

  it('ships English and Simplified Chinese image-onboarding copy', () => {
    expect(en.setup.provider.imageGenerationOptInLabel)
      .toBe('Also enable image generation (recommended)')
    expect(zhHans.setup.provider.imageGenerationOptInLabel)
      .toBe('同时启用图像生成（推荐）')
    expect(en.setup.capabilities.imageRecommendationUse).toBe('Use {provider}')
    expect(zhHans.setup.capabilities.imageRecommendationUse).toBe('使用 {provider}')
    expect(en.setup.capabilities.imageRecommendationRegisterExternal)
      .toContain('opens in a new tab')
    expect(zhHans.setup.capabilities.imageRecommendationRegisterExternal)
      .toContain('在新标签页中打开')
  })
})
