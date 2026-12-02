// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick } from 'vue'
import i18n from '@/i18n'
import ChatComposer from './ChatComposer.vue'

// Q1 ①: the new-task composer exposes a visible "choose expert" entry next to
// the input, gated on canChooseExpert + isNewLanding, emitting chooseExpert.
// The entry mirrors the existing project chooser affordance.

afterEach(() => {
  document.body.innerHTML = ''
})

function composerProps(overrides: Record<string, unknown> = {}) {
  return {
    modelValue: '',
    'onUpdate:modelValue': () => {},
    attachments: [],
    busySendMode: 'queue',
    hasSendContent: false,
    isStreaming: false,
    canStop: false,
    isNewLanding: true,
    placeholder: 'Send a message',
    sendButtonTitle: 'Send',
    runMode: 'safe',
    allowedRunModes: ['safe', 'full'],
    runModeLocked: false,
    runModeLockMessage: '',
    sessionRoutingMode: 'off',
    sessionRoutingBusy: false,
    routerVisualEffectsEnabled: true,
    voiceBusy: false,
    voiceRecording: false,
    voiceReady: true,
    projectWorkspace: null,
    ...overrides,
  }
}

async function mountComposer(props: Record<string, unknown>) {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const app = createApp(ChatComposer, composerProps(props))
  app.use(i18n)
  app.mount(host)
  await nextTick()
  return { host, app }
}

describe('ChatComposer choose-expert entry (Q1 ①)', () => {
  it('renders a visible choose-expert entry on the new-task landing and emits chooseExpert', async () => {
    const chooseExpert = vi.fn()
    const { host, app } = await mountComposer({ canChooseExpert: true, onChooseExpert: chooseExpert })
    const entry = host.querySelector<HTMLButtonElement>('[data-testid="composer-choose-expert"]')
    expect(entry).toBeTruthy()
    expect(entry?.classList.contains('chat-expert-choose')).toBe(true)
    expect(entry?.textContent).toContain('Choose expert')
    expect(entry?.closest('.chat-input-footer')).toBeTruthy()
    entry?.click()
    expect(chooseExpert).toHaveBeenCalledOnce()
    app.unmount()
  })

  it('hides the entry when the principal cannot choose an expert', async () => {
    const { host, app } = await mountComposer({ canChooseExpert: false })
    expect(host.querySelector('.chat-expert-choose')).toBeNull()
    app.unmount()
  })

  it('hides the entry outside the new-task landing', async () => {
    const { host, app } = await mountComposer({ canChooseExpert: true, isNewLanding: false })
    expect(host.querySelector('.chat-expert-choose')).toBeNull()
    app.unmount()
  })

  it('defaults to hidden when canChooseExpert is not provided', async () => {
    const { host, app } = await mountComposer({})
    expect(host.querySelector('.chat-expert-choose')).toBeNull()
    app.unmount()
  })
})
