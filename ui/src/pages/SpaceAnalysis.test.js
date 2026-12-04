// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import SpaceAnalysis from './SpaceAnalysis.vue'
import EventWorkspace from '@/components/spaces/EventWorkspace.vue'
import NoteWorkspace from '@/components/spaces/NoteWorkspace.vue'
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
  spacesApi: {
    getSpaces: vi.fn(),
    getEvents: vi.fn(),
    getNotes: vi.fn(),
    getReports: vi.fn(),
    getEvent: vi.fn()
  }
}))

beforeEach(() => {
  vi.resetAllMocks()
  route.query = {}
  spacesApi.getSpaces.mockResolvedValue({ data: [] })
  spacesApi.getEvents.mockResolvedValue({ data: { list: [] } })
  spacesApi.getNotes.mockResolvedValue({ data: { list: [] } })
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

    expect(spacesApi[api]).toHaveBeenCalledWith(
      '3',
      { page_size: api === 'getEvents' ? 25 : 100 },
      expect.any(AbortSignal)
    )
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

it('loads a deep-linked event before the list returns', async () => {
  route.query = { event: '900' }
  spacesApi.getEvents.mockReturnValue(new Promise(() => {}))
  spacesApi.getEvent.mockResolvedValue({
    data: { data: { id: 900, space_id: '3', title: 'Earlier event' } }
  })
  const wrapper = render()
  await flushPromises()

  expect(spacesApi.getEvent).toHaveBeenCalledWith(
    '900',
    expect.any(AbortSignal)
  )
  expect(wrapper.getComponent(EventWorkspace).props('selected').id).toBe(900)
  expect(wrapper.getComponent(EventWorkspace).props('loading')).toBe(true)
  const signal = spacesApi.getEvents.mock.calls[0][2]
  wrapper.unmount()
  expect(signal.aborted).toBe(true)
})

it('uses the server page number when loading further events', async () => {
  spacesApi.getEvents.mockResolvedValueOnce({
    data: { list: [], pagination: { page: 3, next: 'next-page' } }
  })
  const wrapper = render()
  await flushPromises()
  wrapper.getComponent(EventWorkspace).vm.$emit('load-more')
  await flushPromises()
  expect(spacesApi.getEvents).toHaveBeenLastCalledWith(
    '3',
    { page: 4, page_size: 25 },
    expect.any(AbortSignal)
  )
  wrapper.unmount()
})

it('keeps the visible search and status aligned with the request after returning from notes', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const wrapper = shallowMount(SpaceAnalysis, {
    props: { spaceId: '3' },
    global: {
      renderStubDefaultSlot: true,
      stubs: { EventWorkspace: false, RouterLink: true }
    }
  })
  try {
    await flushPromises()
    const eventList = () => wrapper.getComponent(EventWorkspace)
    const search = () => eventList().get('input[type="search"]')
    const completed = () =>
      eventList()
        .findAll('[aria-label="事件状态筛选"] button')
        .find((button) => button.text() === '已完成')

    await search().setValue('巡检')
    await completed().trigger('click')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    const request = ['3', { q: '巡检', status: 'done', page_size: 25 }]
    expect(spacesApi.getEvents).toHaveBeenLastCalledWith(
      ...request,
      expect.any(AbortSignal)
    )

    eventList().vm.$emit('show-notes')
    await flushPromises()
    wrapper.getComponent(NoteWorkspace).vm.$emit('back-events')
    await flushPromises()
    expect(spacesApi.getEvents).toHaveBeenLastCalledWith(
      ...request,
      expect.any(AbortSignal)
    )
    expect(search().element.value).toBe('巡检')
    expect(completed().attributes('aria-pressed')).toBe('true')
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})
