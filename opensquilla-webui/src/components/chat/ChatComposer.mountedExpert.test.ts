// @vitest-environment happy-dom
import { createApp, h, nextTick, reactive, type App } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n, { loadLocaleMessages } from '@/i18n'
import ChatComposer from './ChatComposer.vue'

const apps: App[] = []
let panelWidth = 700

beforeEach(() => {
  panelWidth = 700
  i18n.global.locale.value = 'en'
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    disconnect() {}
  })
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    callback(0)
    return 1
  })
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    const width = this.matches('.chat-input-panel, .chat-input-footer') ? panelWidth : 180
    return { x: 0, y: 0, left: 0, top: 0, width, height: 34, right: width, bottom: 34, toJSON() {} }
  })
})

afterEach(() => {
  apps.splice(0).forEach(app => app.unmount())
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  i18n.global.locale.value = 'en'
  document.body.replaceChildren()
})

async function mount(overrides: Record<string, unknown> = {}) {
  const host = document.createElement('div')
  document.body.append(host)
  const props: Record<string, unknown> = reactive({
    modelValue: 'Hello',
    'onUpdate:modelValue': () => {},
    attachments: [],
    busySendMode: 'queue',
    hasSendContent: true,
    isStreaming: false,
    canStop: false,
    isNewLanding: false,
    placeholder: 'Send a message',
    sendButtonTitle: 'Send',
    runMode: 'safe',
    runModeLocked: false,
    runModeLockMessage: '',
    allowedRunModes: ['safe', 'full'],
    sessionRoutingMode: 'off',
    sessionRoutingAvailable: true,
    sessionRoutingBusy: false,
    voiceBusy: false,
    voiceRecording: false,
    voiceReady: true,
    ...overrides,
  })
  const app = createApp({ render: () => h(ChatComposer, props as any) }).use(i18n)
  apps.push(app)
  app.mount(host)
  await nextTick()
  return { host, props }
}

function chip(host: HTMLElement) {
  return host.querySelector<HTMLElement>('[data-testid="composer-mounted-expert"]')
}

describe('ChatComposer mounted expert hint', () => {
  it('shows the mounted expert label inside the toolbar action row', async () => {
    const { host } = await mount({ mountedExpertLabel: 'Product Designer' })

    const hint = chip(host)
    expect(hint).not.toBeNull()
    expect(hint!.textContent).toContain('Product Designer')
    expect(hint!.closest('.chat-input-footer')).toBe(host.querySelector('.chat-input-footer'))
    expect(hint!.closest('.chat-input-actions--left')).not.toBeNull()
    expect(hint!.getAttribute('title')).toContain('Product Designer')
  })

  it('stays hidden when no expert is mounted', async () => {
    const { host } = await mount()

    expect(chip(host)).toBeNull()
  })

  it('follows mount, switch and unmount of the expert', async () => {
    const { host, props } = await mount()

    expect(chip(host)).toBeNull()

    props.mountedExpertLabel = 'Data Scientist'
    await nextTick()
    expect(chip(host)?.textContent).toContain('Data Scientist')

    props.mountedExpertLabel = 'Marketer'
    await nextTick()
    expect(chip(host)?.textContent).toContain('Marketer')

    props.mountedExpertLabel = ''
    await nextTick()
    expect(chip(host)).toBeNull()
  })

  it('translates the hint tooltip with the UI locale', async () => {
    const { host } = await mount({ mountedExpertLabel: '产品设计师' })
    expect(chip(host)?.getAttribute('title')).toContain('Mounted expert')
    expect(chip(host)?.getAttribute('title')).toContain('产品设计师')

    await loadLocaleMessages('de')
    i18n.global.locale.value = 'de'
    await nextTick()

    expect(chip(host)?.getAttribute('title')).toBe('Aktiver Experte: 产品设计师')
  })
})