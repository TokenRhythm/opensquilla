// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick } from 'vue'
import i18n from '@/i18n'
import chatViewSource from '@/views/ChatView.vue?raw'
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

  // 缺陷②回归 (m04302): the landing chooser above never renders on a
  // conversation, so the mounted-expert chip is the only expert entry there.
  // It must be the same gate (canChooseExpert) and the same emit.
  it('turns the mounted-expert chip into the entry on a non-landing session', async () => {
    const chooseExpert = vi.fn()
    const { host, app } = await mountComposer({
      canChooseExpert: true,
      isNewLanding: false,
      mountedExpertLabel: 'Code Reviewer',
      onChooseExpert: chooseExpert,
    })

    // The landing chooser stays landing-only; no duplicate entry is added.
    expect(host.querySelector('[data-testid="composer-choose-expert"]')).toBeNull()
    const chip = host.querySelector<HTMLButtonElement>('[data-testid="composer-mounted-expert"]')
    expect(chip?.tagName).toBe('BUTTON')
    expect(chip?.textContent).toContain('Code Reviewer')
    chip?.click()
    expect(chooseExpert).toHaveBeenCalledOnce()
    app.unmount()
  })

  it('leaves a non-landing session without a mounted expert with no dead entry', async () => {
    const { host, app } = await mountComposer({ canChooseExpert: true, isNewLanding: false })
    // The main-agent composer has nothing to relabel and must not invent a chip.
    expect(host.querySelector('[data-testid="composer-mounted-expert"]')).toBeNull()
    expect(host.querySelector('[data-testid="composer-choose-expert"]')).toBeNull()
    app.unmount()
  })

  // t4 low F1: the landing used to render BOTH the chooser and the (now
  // clickable) mounted chip once an expert was mounted — two entries for one
  // action, and the comment above the chip claimed they were mutually
  // exclusive. The chip wins; the chooser only renders while nothing is mounted.
  it('keeps a single expert entry on the landing when an expert is already mounted', async () => {
    const chooseExpert = vi.fn()
    const { host, app } = await mountComposer({
      canChooseExpert: true,
      isNewLanding: true,
      mountedExpertLabel: 'Code Reviewer',
      onChooseExpert: chooseExpert,
    })

    expect(host.querySelector('[data-testid="composer-choose-expert"]')).toBeNull()
    expect(host.querySelectorAll(
      '[data-testid="composer-mounted-expert"], [data-testid="composer-choose-expert"]',
    )).toHaveLength(1)

    const chip = host.querySelector<HTMLButtonElement>('[data-testid="composer-mounted-expert"]')
    expect(chip?.tagName).toBe('BUTTON')
    chip?.click()
    expect(chooseExpert).toHaveBeenCalledOnce()
    app.unmount()
  })

  it('renders neither entry for a guest/read-only surface on the landing', async () => {
    const { host, app } = await mountComposer({
      canChooseExpert: false,
      isNewLanding: true,
      mountedExpertLabel: 'Code Reviewer',
    })
    expect(host.querySelector('[data-testid="composer-choose-expert"]')).toBeNull()
    // The label stays visible, but as the non-interactive span.
    const chip = host.querySelector('[data-testid="composer-mounted-expert"]')
    expect(chip?.tagName).toBe('SPAN')
    app.unmount()
  })
})

// t4 low F2: picking an expert from a mounted conversation used to replace the
// current history entry (`goToDraft({ replace: true })`), so Back could not
// return to the conversation the picker was opened from. The navigation lives in
// ChatView.vue and the repair scope carries no ChatView test file, so the wiring
// is asserted here — the same raw-source convention as
// src/views/ChatView.session-missing-wiring.test.ts.
describe('expert picker draft navigation (ChatView wiring)', () => {
  function chooseExpertAgentBody(): string {
    const start = chatViewSource.indexOf('async function chooseExpertAgent(')
    expect(start).toBeGreaterThanOrEqual(0)
    const end = chatViewSource.indexOf('\n}', start)
    return chatViewSource.slice(start, end)
  }

  it('replaces in place only on the draft route and pushes from a conversation', () => {
    const body = chooseExpertAgentBody()
    expect(body).toContain('goToDraft({ agentId, replace: isDraftRoute() })')
    expect(body).not.toContain('replace: true')
  })

  it('no longer documents the picker as landing-only', () => {
    expect(chatViewSource).not.toContain('The composer button only renders on the new-task landing')
  })
})
