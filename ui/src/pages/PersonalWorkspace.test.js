// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import PersonalWorkspace from './PersonalWorkspace.vue'
import PersonalOverview from './PersonalOverview.vue'
import { spacesApi } from '@/api/spaces'

vi.mock('@/components/layout/AppLayout.vue', () => ({
  default: { template: '<div><slot /></div>' }
}))
vi.mock('@/api/auth', () => ({
  authApi: { getDesktopDevices: vi.fn().mockResolvedValue({ data: [] }) }
}))
vi.mock('@/api/spaces', () => ({
  spacesApi: {
    getSpaces: vi.fn(),
    getEvents: vi.fn(),
    getReports: vi.fn(),
    getUploads: vi.fn(),
    getConversations: vi.fn(),
    getTopics: vi.fn()
  }
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

const personal = { id: 3, kind: 'personal', is_personal_owner: true }
const availableSpaces = {
  data: {
    data: [
      { id: 1, kind: 'team' },
      { id: 2, kind: 'personal', is_personal_owner: false },
      personal
    ]
  }
}
let wrapper

async function openPage(path) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/workspace', component: PersonalWorkspace },
      {
        path: '/spaces/:spaceId/overview',
        component: PersonalOverview,
        props: (route) => ({
          spaceId: route.params.spaceId,
          workspaceSpace: route.meta.workspaceSpace
        })
      },
      { path: '/spaces/:spaceId/chats', component: { template: '<div />' } }
    ]
  })
  await router.push(path)
  wrapper = mount(
    { template: '<router-view />' },
    { global: { plugins: [router] } }
  )
  await flushPromises()
  return router
}

describe('PersonalWorkspace', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    spacesApi.getSpaces.mockResolvedValue(availableSpaces)
    for (const key of [
      'getEvents',
      'getReports',
      'getUploads',
      'getConversations',
      'getTopics'
    ]) {
      spacesApi[key].mockResolvedValue({ data: [] })
    }
  })
  afterEach(() => wrapper?.unmount())

  it('opens the owner’s overview with one space lookup and checks again on refresh', async () => {
    const router = await openPage('/workspace')

    expect(router.currentRoute.value.path).toBe('/spaces/3/overview')
    expect(spacesApi.getSpaces).toHaveBeenCalledOnce()
    expect(spacesApi.getReports).toHaveBeenCalledWith(
      '3',
      { page_size: 1 },
      expect.any(AbortSignal)
    )

    await wrapper.get('.refresh').trigger('click')
    await flushPromises()
    expect(spacesApi.getSpaces).toHaveBeenCalledTimes(2)
  })

  it('checks takeover before loading an overview opened from the workspace', async () => {
    spacesApi.getSpaces.mockResolvedValue({
      data: {
        data: [
          { ...personal, is_global_admin: true, admin_takeover_active: false }
        ]
      }
    })
    await openPage('/workspace')

    expect(spacesApi.getSpaces).toHaveBeenCalledOnce()
    expect(wrapper.text()).toContain('准备个人工作台')
    expect(spacesApi.getReports).not.toHaveBeenCalled()
  })

  it('checks the space when opening an overview link directly', async () => {
    await openPage('/spaces/3/overview')

    expect(spacesApi.getSpaces).toHaveBeenCalledOnce()
    expect(spacesApi.getReports).toHaveBeenCalled()
  })

  it('opens conversation records in the personal space on request', async () => {
    const router = await openPage('/workspace?view=chats')

    expect(router.currentRoute.value.path).toBe('/spaces/3/chats')
  })

  it('offers retry rather than choosing another space when no personal space exists', async () => {
    spacesApi.getSpaces.mockResolvedValue({
      data: { data: [{ id: 1, kind: 'team' }] }
    })
    const router = await openPage('/workspace')

    expect(router.currentRoute.value.path).toBe('/workspace')
    expect(wrapper.find('[role=alert]').exists()).toBe(true)
  })
})
