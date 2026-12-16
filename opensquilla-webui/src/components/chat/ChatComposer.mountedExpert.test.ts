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

  // 缺陷②回归 (m04302): on a non-landing session the chip was a dead <span>
  // while the landing chooser button is not rendered at all, so the composer
  // had no clickable expert entry (user screenshot m04300).
  it('is a real button that opens the picker when the surface can choose an expert', async () => {
    const chooseExpert = vi.fn()
    const { host } = await mount({
      mountedExpertLabel: 'Product Designer',
      canChooseExpert: true,
      onChooseExpert: chooseExpert,
    })

    const hint = chip(host)
    expect(hint?.tagName).toBe('BUTTON')
    expect(hint?.classList.contains('chat-mounted-expert--action')).toBe(true)
    expect(hint?.getAttribute('aria-label')).toBe('Pick an expert or team to start chatting')
    expect(hint?.getAttribute('title')).toContain('Product Designer')
    // Chevron affordance mirrors the landing chooser.
    expect(hint?.querySelector('.chat-mounted-expert__chevron')).not.toBeNull()

    hint!.click()
    expect(chooseExpert).toHaveBeenCalledOnce()
  })

  it('stays a non-interactive span when the surface cannot choose an expert', async () => {
    // Guest / read-only / embedded surfaces pass canChooseExpert=false; the
    // label must remain visible but must not become a dead clickable target.
    const chooseExpert = vi.fn()
    const { host } = await mount({
      mountedExpertLabel: 'Product Designer',
      canChooseExpert: false,
      onChooseExpert: chooseExpert,
    })

    const hint = chip(host)
    expect(hint?.tagName).toBe('SPAN')
    expect(hint?.classList.contains('chat-mounted-expert--action')).toBe(false)
    expect(hint?.querySelector('.chat-mounted-expert__chevron')).toBeNull()

    hint!.click()
    expect(chooseExpert).not.toHaveBeenCalled()
  })

  it('flips between span and button when canChooseExpert changes', async () => {
    // Declare canChooseExpert up front: the prop key must exist when the
    // component instance is created, otherwise Vue resolves the default and
    // a later raw-prop mutation is not observed.
    const { host, props } = await mount({ mountedExpertLabel: 'Marketer', canChooseExpert: false })
    expect(chip(host)?.tagName).toBe('SPAN')

    props.canChooseExpert = true
    await nextTick()
    expect(chip(host)?.tagName).toBe('BUTTON')

    props.canChooseExpert = false
    await nextTick()
    expect(chip(host)?.tagName).toBe('SPAN')
  })
})