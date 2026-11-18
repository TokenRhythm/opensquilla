import { describe, expect, it } from 'vitest'
import { getNavigationItems, getWorkNavigationSection } from './nav'
import { sharedRoutes } from './sharedRoutes'

// Guards the flat route taxonomy shared by the sidebar rail, mobile drawer,
// and command palette. Retired administration pages have no active route.

describe('getWorkNavigationSection', () => {
  it('returns the flat sidebar order after the dedicated chat action', () => {
    expect(getWorkNavigationSection().map((item) => item.path)).toEqual([
      '/skills',
      '/market',
      '/cron',
      '/usage',
    ])
  })

  it('excludes Chat, the task ledger, and advanced Agent administration', () => {
    const paths = getWorkNavigationSection().map((item) => item.path)
    expect(paths).not.toContain('/chat')
    // Sessions stays routed for deep links and the Not Found fallback, but
    // "New task" leads the sidebar and the recents list covers session access.
    expect(paths).not.toContain('/sessions')
    expect(paths).not.toContain('/agents')
  })

  it('uses the compound label while keeping /skills as the destination', () => {
    const item = getWorkNavigationSection().find(candidate => candidate.path === '/skills')

    expect(item).toMatchObject({
      path: '/skills',
      title: 'Skills & Channels',
      icon: 'skills',
    })
  })

  it('uses Usage as the rail entry and redirects the retired Overview deep link', () => {
    const item = getWorkNavigationSection().find(candidate => candidate.path === '/usage')
    const route = sharedRoutes.find(candidate => candidate.path === '/overview')

    expect(item?.title).toBe('View usage')
    expect(route?.redirect).toBe('/usage')
    expect(route?.component).toBeUndefined()
  })
})

describe('navigation taxonomy invariants', () => {
  it('keeps Agents out of every primary navigation consumer', () => {
    expect(getNavigationItems('primary').map((item) => item.path)).toEqual([
      '/chat',
      '/skills',
      '/market',
      '/cron',
      '/usage',
    ])
  })

  it('does not route to retired Agent administration', () => {
    expect(sharedRoutes.some(route => route.path === '/agents')).toBe(false)
  })

  it('keeps retired and hub-hosted routes out of the flat navigation', () => {
    const paths = getWorkNavigationSection().map((item) => item.path)
    for (const path of ['/approvals', '/agents', '/channels', '/overview', '/logs']) {
      expect(paths).not.toContain(path)
    }
  })
})
