// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import SpaceAnalysis from './SpaceAnalysis.vue'
import EventWorkspace from '@/components/spaces/EventWorkspace.vue'
import ReportWorkspace from '@/components/spaces/ReportWorkspace.vue'
import { spacesApi } from '@/api/spaces'

const { route } = vi.hoisted(() => ({ route: { query: {} } }))
vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() })
}))
vi.mock('vue-i18n', async (importOriginal) => ({
  ...(await importOriginal()),
  useI18n: () => ({ t: (key) => key })
}))
vi.mock('@/components/layout/AppLayout.vue', () => ({
  default: { template: '<div><slot /></div>' }
}))
vi.mock('@/api/spaces', () => ({
  spacesApi: { getSpaces: vi.fn(), getEvents: vi.fn(), getReports: vi.fn() }
}))

beforeEach(() => {
  vi.resetAllMocks()
  route.query = {}
  spacesApi.getSpaces.mockResolvedValue({ data: [] })
  spacesApi.getEvents.mockResolvedValue({ data: { list: [] } })
  spacesApi.getReports.mockResolvedValue({ data: { list: [] } })
})

function render() {
  return shallowMount(SpaceAnalysis, {
    props: { spaceId: '3' },
    global: { renderStubDefaultSlot: true }
  })
}

it.each([
  [{}, 'getEvents', EventWorkspace],
  [{ tab: 'reports' }, 'getReports', ReportWorkspace]
])(
  'loads the selected list without waiting for space permissions',
  async (query, api, component) => {
    route.query = query
    spacesApi.getSpaces.mockReturnValue(new Promise(() => {}))
    const wrapper = render()
    await flushPromises()

    expect(spacesApi[api]).toHaveBeenCalledWith('3', { page_size: 100 })
    expect(wrapper.getComponent(component).props('loading')).toBe(false)
    expect(wrapper.getComponent(component).props('canCreate')).toBe(false)
    wrapper.unmount()
  }
)

it('opens Ask without requesting the event or report list', async () => {
  route.query = { panel: 'ask' }
  const wrapper = render()
  await flushPromises()

  expect(wrapper.find('ask-workspace-stub').exists()).toBe(true)
  expect(spacesApi.getEvents).not.toHaveBeenCalled()
  expect(spacesApi.getReports).not.toHaveBeenCalled()
  wrapper.unmount()
})
