// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { agentAccess } from '@/api/agentAccess'
import AgentAuthorize from './AgentAuthorize.vue'

const { replaceRoute } = vi.hoisted(() => ({ replaceRoute: vi.fn() }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: { request: 'signed-request' } }),
  useRouter: () => ({ replace: replaceRoute })
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('@/api/agentAccess', () => ({
  agentAccess: { consent: vi.fn(), decide: vi.fn(), completion: vi.fn() }
}))

const payload = {
  reuse: false,
  space: { id: 'space-1', name: 'Personal' },
  scopes: ['todos:read', 'reports:read', 'email:read']
}

beforeEach(() => {
  vi.clearAllMocks()
  agentAccess.decide.mockRejectedValue(new Error('callback unavailable'))
})

describe('Codex consent', () => {
  it('shows the fixed personal space and permissions without selection', async () => {
    agentAccess.consent.mockResolvedValue(payload)
    const page = mount(AgentAuthorize)
    await flushPromises()
    expect(page.text()).toContain('Personal')
    expect(page.findAll('li')).toHaveLength(3)
    expect(page.find('input').exists()).toBe(false)
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(agentAccess.decide).toHaveBeenCalledWith('signed-request', {
      allow: true,
      space_id: 'space-1'
    })
    expect(page.get('[role="alert"]').text()).toBe('agentAccess.consentError')
    expect(
      page.get('button[type="submit"]').attributes('disabled')
    ).toBeUndefined()
    page.unmount()
  })

  it('uses top-level navigation for an older server response', async () => {
    const callback = 'http://127.0.0.1:55222/callback?code=one-time-code'
    const replace = vi
      .spyOn(window.location, 'replace')
      .mockImplementation(() => {})
    agentAccess.consent.mockResolvedValue(payload)
    agentAccess.decide.mockResolvedValue({ redirect_url: callback })
    const page = mount(AgentAuthorize)
    await flushPromises()
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(replace).toHaveBeenCalledWith(callback)
    expect(page.find('form').exists()).toBe(false)
    expect(page.find('a').exists()).toBe(false)
    page.unmount()
    replace.mockRestore()
  })

  it('returns to device settings only after the callback code is exchanged', async () => {
    vi.useFakeTimers()
    const callback = 'http://127.0.0.1:55222/callback?code=one-time-code'
    agentAccess.consent.mockResolvedValue(payload)
    agentAccess.decide.mockResolvedValue({
      redirect_url: callback,
      completion: 'signed-completion'
    })
    agentAccess.completion
      .mockResolvedValueOnce(false)
      .mockResolvedValueOnce(true)
    const page = mount(AgentAuthorize)
    try {
      await flushPromises()
      await page.get('form').trigger('submit')
      await flushPromises()
      expect(page.get('iframe').attributes('src')).toBe(callback)
      expect(page.get('iframe').attributes('referrerpolicy')).toBe(
        'no-referrer'
      )
      expect(replaceRoute).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(1000)
      expect(agentAccess.completion).toHaveBeenCalledWith('signed-completion')
      expect(replaceRoute).toHaveBeenCalledWith({
        name: 'SpaceSettings',
        params: { spaceId: 'space-1' }
      })
      expect(page.find('iframe').exists()).toBe(false)
    } finally {
      page.unmount()
      vi.useRealTimers()
    }
  })

  it('does not offer approval without a personal space', async () => {
    agentAccess.consent.mockResolvedValue({ ...payload, space: null })
    const page = mount(AgentAuthorize)
    await flushPromises()
    expect(page.find('button[type="submit"]').exists()).toBe(false)
    expect(page.get('[role="alert"]').text()).toBe(
      'agentAccess.noPersonalSpace'
    )
    page.unmount()
  })

  it('reuses a covered authorization without asking for more permissions', async () => {
    agentAccess.consent.mockResolvedValue({ ...payload, reuse: true })
    const page = mount(AgentAuthorize)
    await flushPromises()
    expect(agentAccess.decide).toHaveBeenCalledWith('signed-request', {
      allow: true
    })
    expect(page.find('form').exists()).toBe(false)
    page.unmount()
  })
})
