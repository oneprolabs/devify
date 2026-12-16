// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SpaceAnalysis from './SpaceAnalysis.vue'
import EventWorkspace from '@/components/spaces/EventWorkspace.vue'
import NoteWorkspace from '@/components/spaces/NoteWorkspace.vue'
import ReportWorkspace from '@/components/spaces/ReportWorkspace.vue'
import api from '@/api'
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
vi.mock('@/api/spaces', async (importOriginal) => ({
  spacesApi: {
    ...(await importOriginal()).spacesApi,
    getSpaces: vi.fn(),
    getEvents: vi.fn(),
    getNotes: vi.fn(),
    getReports: vi.fn(),
    getEvent: vi.fn()
  }
}))

const originalAdapter = api.defaults.adapter
afterEach(() => {
  api.defaults.adapter = originalAdapter
  localStorage.clear()
})

beforeEach(() => {
  vi.resetAllMocks()
  route.query = {}
  spacesApi.getSpaces.mockResolvedValue({ data: [] })
  spacesApi.getEvents.mockResolvedValue({ data: { list: [] } })
  spacesApi.getNotes.mockResolvedValue({ data: { list: [] } })
  spacesApi.getReports.mockResolvedValue({ data: { list: [] } })
})

function render(showEventWorkspace = false) {
  return shallowMount(SpaceAnalysis, {
    props: { spaceId: '3' },
    global: {
      renderStubDefaultSlot: true,
      stubs: {
        EventWorkspace: !showEventWorkspace,
        EventPersonalActions: false,
        RouterLink: true
      }
    }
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

const supportedList = (list = [], pagination) => ({
  data: { data: { list, pagination, personal_todo_supported: true } }
})

const personalEvent = {
  id: 42,
  space_id: 3,
  title: '报价跟进',
  status: 'in_progress',
  viewer_relevance: 'my_todo',
  viewer_todo_status: 'unfinished',
  viewer_actions: [
    {
      reference: 'send-quote',
      action: '发送报价',
      kind: 'action',
      status: 'open',
      assignee: '小王',
      evidence_message_id: 13
    }
  ]
}
const personalDetail = {
  ...personalEvent,
  viewer_completed_actions: [],
  other_actions: [],
  can_update_personal_actions: true
}

const personalScopeButton = (wrapper) =>
  wrapper.get('[aria-label="事件范围"]').findAll('button')[1]
const flushFilter = async () => {
  await vi.advanceTimersByTimeAsync(250)
  await flushPromises()
}

it('uses personal status only in My Todos, including on further pages', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  spacesApi.getEvents.mockResolvedValue(
    supportedList([], { page: 1, next: 'next-page' })
  )
  const wrapper = render(true)
  const statusButton = (label) =>
    wrapper
      .get('[aria-label="事件状态筛选"]')
      .findAll('button')
      .find((button) => button.text() === label)
  const expectParams = (params) =>
    expect(spacesApi.getEvents).toHaveBeenLastCalledWith(
      '3',
      { page_size: 25, ...params },
      expect.any(AbortSignal)
    )
  try {
    await flushPromises()
    expectParams({})
    await wrapper.get('input[type="search"]').setValue('巡检')
    await statusButton('已完成').trigger('click')
    await flushFilter()
    expectParams({ q: '巡检', status: 'done' })

    expect(wrapper.find('[aria-label="事件范围"]').exists()).toBe(true)
    await personalScopeButton(wrapper).trigger('click')
    await flushFilter()
    const personalParams = { q: '巡检', viewer_relevance: 'my_todo' }
    expectParams({ ...personalParams, viewer_todo_status: 'unfinished' })
    expect(statusButton('未完成').attributes('aria-pressed')).toBe('true')

    await statusButton('全部').trigger('click')
    await flushFilter()
    expectParams(personalParams)
    for (const [label, status] of [
      ['已完成', 'done'],
      ['待确认', 'unknown']
    ]) {
      await statusButton(label).trigger('click')
      await flushFilter()
      expectParams({ ...personalParams, viewer_todo_status: status })
    }
    await wrapper.get('.ws-more').trigger('click')
    await flushPromises()
    expectParams({ ...personalParams, viewer_todo_status: 'unknown', page: 2 })

    await wrapper.get('[aria-label="事件范围"] button').trigger('click')
    await flushFilter()
    expectParams({ q: '巡检' })
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})

it('does not expose personal controls on an older server', async () => {
  spacesApi.getEvents.mockResolvedValue({ data: { list: [personalEvent] } })
  spacesApi.getEvent.mockResolvedValue({ data: { data: personalDetail } })
  const wrapper = render(true)
  await flushPromises()

  expect(wrapper.find('[aria-label="事件范围"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('我的待办')
  expect(wrapper.get('.ws-state-line').text()).toBe('进行中')
  wrapper.unmount()
})

it('returns to aggregate if a list response stops advertising personal todos', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  spacesApi.getEvents.mockResolvedValue(
    supportedList([], { page: 1, next: 'next-page' })
  )
  const wrapper = render(true)
  try {
    await flushPromises()
    await wrapper.get('input[type="search"]').setValue('巡检')
    await personalScopeButton(wrapper).trigger('click')
    await flushFilter()
    spacesApi.getEvents.mockResolvedValue({ data: { list: [] } })
    await wrapper.get('.ws-more').trigger('click')
    await flushPromises()

    expect(wrapper.find('[aria-label="事件范围"]').exists()).toBe(false)
    expect(spacesApi.getEvents).toHaveBeenLastCalledWith(
      '3',
      { q: '巡检', page_size: 25 },
      expect.any(AbortSignal)
    )
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})

it('refreshes the list and keeps the selected detail when an action leaves the active filter', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  spacesApi.getEvents.mockResolvedValue(supportedList([personalEvent]))
  spacesApi.getEvent.mockResolvedValue({ data: { data: personalDetail } })
  let finishPatch
  const adapter = vi.fn(
    () =>
      new Promise((resolve) => {
        finishPatch = resolve
      })
  )
  api.defaults.adapter = adapter
  const wrapper = render(true)
  try {
    await flushPromises()
    await personalScopeButton(wrapper).trigger('click')
    await flushFilter()

    const button = wrapper.get('[aria-label="我的待办"] button')
    await button.trigger('click')
    await flushPromises()
    expect(button.element.disabled).toBe(true)
    await button.trigger('click')
    expect(adapter).toHaveBeenCalledTimes(1)
    const [request] = adapter.mock.calls[0]
    expect(api.getUri(request)).toMatch(
      /\/api\/v1\/events\/42\/personal-actions$/
    )
    expect(request.method).toBe('patch')
    expect(JSON.parse(request.data)).toEqual({
      reference: 'send-quote',
      operation: 'complete'
    })

    spacesApi.getEvents.mockClear().mockResolvedValue(supportedList())
    spacesApi.getEvent.mockClear().mockResolvedValue({
      data: {
        data: {
          ...personalDetail,
          viewer_todo_status: 'done',
          viewer_actions: [],
          viewer_completed_actions: [
            { ...personalEvent.viewer_actions[0], status: 'done' }
          ]
        }
      }
    })
    finishPatch({ data: {} })
    await flushPromises()

    expect(spacesApi.getEvents).toHaveBeenCalledExactlyOnceWith(
      '3',
      {
        viewer_relevance: 'my_todo',
        viewer_todo_status: 'unfinished',
        page_size: 25
      },
      expect.any(AbortSignal)
    )
    expect(spacesApi.getEvent).toHaveBeenCalledExactlyOnceWith(
      42,
      expect.any(AbortSignal)
    )
    expect(wrapper.find('.ws-row').exists()).toBe(false)
    expect(wrapper.get('.ws-state-line').text()).toContain('进行中')
    expect(wrapper.get('[aria-label="我的已完成记录"]').text()).toContain(
      '发送报价'
    )
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})

it('reports a failed personal update without retrying it or reloading', async () => {
  spacesApi.getEvents.mockResolvedValue(supportedList([personalEvent]))
  spacesApi.getEvent.mockResolvedValue({ data: { data: personalDetail } })
  localStorage.setItem('access_token', 'test-access')
  localStorage.setItem('refresh_token', 'test-refresh')
  const adapter = vi.fn(async (config) => {
    throw Object.assign(new Error('Unauthorized'), {
      config,
      response: { status: 401, data: { detail: '会话已失效' } }
    })
  })
  api.defaults.adapter = adapter
  const wrapper = render(true)
  try {
    await flushPromises()
    const button = wrapper.get('[aria-label="我的待办"] button')
    await button.trigger('click')
    await flushPromises()

    expect(adapter).toHaveBeenCalledTimes(1)
    expect(spacesApi.getEvents).toHaveBeenCalledTimes(1)
    expect(spacesApi.getEvent).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[role="alert"]').text()).toContain('会话已失效')
    expect(button.element.disabled).toBe(false)
    expect(wrapper.get('[aria-label="我的待办"]').text()).toContain('发送报价')
  } finally {
    wrapper.unmount()
  }
})
