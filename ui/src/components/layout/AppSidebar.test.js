// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import AppSidebar from './AppSidebar.vue'
import { relayApi } from '@/api/relay'
import { resetScopedAppsCache } from '@/composables/sidebarApps'
const { resolve, loadRouteLocation } = vi.hoisted(() => ({
  resolve: vi.fn(),
  loadRouteLocation: vi.fn().mockResolvedValue()
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ resolve }),
  loadRouteLocation,
  useRoute: () => ({
    path: '/spaces/42/analysis',
    name: 'SpaceAnalysis',
    params: { spaceId: '42' },
    query: {}
  })
}))
vi.mock('vue-i18n', () => ({
  useI18n: () => ({
    t: (key) =>
      ({
        'spaces.personalWorkspace': '工作台',
        'spaces.conversationRecords': '会话记录',
        'spaces.mailConversations': '对话列表',
        'spaces.menuTitle': '空间'
      })[key] || key
  })
}))
vi.mock('@/api/relay', () => ({
  relayApi: { getApps: vi.fn().mockResolvedValue([]) }
}))
vi.mock('@/composables/useAccountSummary', () => ({
  useAccountSummary: () => ({
    ensureLoaded: vi.fn(),
    unfiledInvoices: { value: 0 },
    openTodos: { value: 0 }
  })
}))
vi.mock('./UserMenu.vue', () => ({ default: { template: '<span />' } }))
const RouterLink = {
  props: ['to'],
  template: '<a :href="typeof to === \'string\' ? to : to.path"><slot /></a>'
}
describe('workspace navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    resetScopedAppsCache()
  })

  it('shows function names and keeps the current space when navigating', async () => {
    const wrapper = mount(AppSidebar, { global: { stubs: { RouterLink } } })
    await flushPromises()
    const links = wrapper.findAll('a')
    expect(wrapper.find('button.nav-parent').text()).toContain('工作台')
    expect(
      links.find((link) => link.text() === '会话').attributes('href')
    ).toBe('/spaces/42/chats')
    expect(links.some((link) => link.text() === '空间')).toBe(false)
    expect(links.some((link) => link.text() === '对话列表')).toBe(true)
    expect(links.some((link) => link.text() === '主题订阅')).toBe(true)
  })

  it('shows a line icon on each workspace item', async () => {
    const wrapper = mount(AppSidebar, { global: { stubs: { RouterLink } } })
    await flushPromises()
    const labels = [
      '概览',
      '会话',
      '事件',
      '主题订阅',
      '报告',
      '问答',
      '同步记录',
      '设备与设置'
    ]
    for (const label of labels) {
      const link = wrapper.findAll('a').find((item) => item.text() === label)
      expect(link, label).toBeTruthy()
      expect(link.find('svg').classes(), label).toContain('tree-icon')
    }
  })

  it('starts loading every sidebar destination on pointer or keyboard intent', async () => {
    relayApi.getApps.mockResolvedValue([
      { key: 'relay' },
      { key: 'expense' },
      { key: 'todos' }
    ])
    resolve.mockImplementation(() => ({
      matched: [{}],
      meta: { requiresAuth: true }
    }))
    const wrapper = mount(AppSidebar, { global: { stubs: { RouterLink } } })
    await flushPromises()
    const destinations = [
      '/chats',
      '/spaces/42/overview',
      '/spaces/42/chats',
      '/spaces/42/analysis',
      '/spaces/42/topics',
      '/spaces/42/analysis?tab=reports',
      '/spaces/42/analysis?panel=ask',
      '/spaces/42/operations',
      '/spaces/42/settings',
      '/spaces/42/apps',
      '/apps/relay',
      '/apps/expense',
      '/todos',
      '/settings',
      '/billing'
    ]
    for (const [index, path] of destinations.entries()) {
      await wrapper
        .get(`a[href="${path}"]`)
        .trigger(index % 2 ? 'focusin' : 'pointerover')
      expect(resolve).toHaveBeenLastCalledWith(path)
      expect(loadRouteLocation).toHaveBeenCalledTimes(index + 1)
    }
    wrapper.unmount()
  })

  it('keeps the app center cached and collapsed across navigation remounts', async () => {
    relayApi.getApps.mockResolvedValue([
      { key: 'relay' },
      { key: 'expense' },
      { key: 'todos' }
    ])
    localStorage.setItem('devify.sidebar.appCenterOpen', '1')
    const first = mount(AppSidebar, { global: { stubs: { RouterLink } } })
    await flushPromises()
    expect(relayApi.getApps).toHaveBeenCalledTimes(1)
    expect(first.text()).toContain('apps.relayName')
    first.unmount()

    const second = mount(AppSidebar, { global: { stubs: { RouterLink } } })
    await flushPromises()
    expect(relayApi.getApps).toHaveBeenCalledTimes(1)
    expect(second.text()).toContain('apps.relayName')
    expect(second.find('.app-tree').isVisible()).toBe(true)

    await second.find('.app-center-toggle').trigger('click')
    expect(second.find('.app-center-toggle').attributes('aria-expanded')).toBe(
      'false'
    )
    second.unmount()

    const third = mount(AppSidebar, { global: { stubs: { RouterLink } } })
    await flushPromises()
    expect(third.find('.app-center-toggle').attributes('aria-expanded')).toBe(
      'false'
    )
  })
})
