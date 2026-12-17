// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import EventWorkspace from './EventWorkspace.vue'
import { spacesApi } from '@/api/spaces'

vi.mock('@/api/spaces', () => ({
  spacesApi: {
    getEventNotes: vi.fn(),
    getEventTags: vi.fn(),
    createEventTag: vi.fn(),
    addEventTag: vi.fn(),
    removeEventTag: vi.fn()
  }
}))

const events = [
  { id: 1, title: '发布计划', content: '等待确认', status: 'open' },
  { id: 2, title: '完成文档', content: '已交付', status: 'done' }
]
const viewerAction = {
  reference: 'draft',
  action: '起草发布邮件',
  kind: 'action',
  status: 'open',
  assignee: '小王',
  evidence_message_id: 20
}
const eventWithTodos = {
  ...events[1],
  viewer_relevance: 'my_todo',
  viewer_todo_status: 'unfinished',
  viewer_actions: [
    viewerAction,
    {
      ...viewerAction,
      reference: 'follow-up',
      action: '跟进审批',
      kind: 'follow_up',
      evidence_message_id: 21
    }
  ]
}
const eventDetail = {
  ...eventWithTodos,
  viewer_completed_actions: [
    {
      ...viewerAction,
      reference: 'outline',
      action: '确认发布提纲',
      status: 'done',
      evidence_message_id: 22
    }
  ],
  other_actions: [
    {
      ...viewerAction,
      reference: 'signoff',
      action: '审核发布邮件',
      assignee: '小李',
      evidence_message_id: 23
    }
  ],
  can_update_personal_actions: true
}
const render = (props = {}) =>
  mount(EventWorkspace, {
    props: { spaceId: 1, events, ...props },
    global: { stubs: { RouterLink: true } }
  })

describe('EventWorkspace', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    spacesApi.getEventTags.mockResolvedValue({ data: { data: [] } })
    spacesApi.getEventNotes.mockResolvedValue({
      data: { data: { list: [], pagination: {} } }
    })
  })

  it('distinguishes cancellation from delivery without changing the status filter', async () => {
    const wrapper = render({
      events: [{ ...events[1], resolution_kind: 'cancel' }]
    })
    await flushPromises()
    expect(wrapper.find('.ws-row').text()).toContain('已取消')
    await wrapper.findAll('.ws-seg button')[0].trigger('click')
    expect(wrapper.find('.ws-row').exists()).toBe(false)
  })

  it('filters and searches loaded events and emits selection', async () => {
    const wrapper = render()
    await flushPromises()
    const segments = wrapper.findAll('.ws-seg button')
    expect(segments[0].text()).toContain('未完成')
    await segments[1].trigger('click')
    expect(wrapper.findAll('.ws-row')).toHaveLength(1)
    expect(wrapper.find('.ws-row').text()).toContain('完成文档')
    await wrapper.find('.ws-row').trigger('click')
    expect(wrapper.emitted('select')[0][0].id).toBe(2)
    await wrapper.find('input[type=search]').setValue('不存在')
    expect(wrapper.text()).toContain('没有符合条件的事件')
  })

  it('only shows the empty list hint after a successful load', async () => {
    const wrapper = render({ events: [], listFailed: true })

    expect(wrapper.find('.ws-rail-hint').exists()).toBe(false)

    await wrapper.setProps({ listFailed: false })
    expect(wrapper.find('.ws-rail-hint').text()).toContain('还没有持续事件')
  })

  it('renders only event evidence in the timeline and opens its message', async () => {
    spacesApi.getEventNotes.mockResolvedValue({
      data: {
        data: {
          list: [
            {
              id: 3,
              title: '整理记录',
              content: '真实内容',
              origin: 'manual',
              evidence: [
                {
                  id: 4,
                  message_id: 44,
                  conversation_id: 9,
                  sender_name: '张卫震',
                  reference_key: 'ref-1'
                }
              ]
            }
          ],
          pagination: {}
        }
      }
    })
    const wrapper = render({
      selected: {
        ...events[0],
        note_ids: [3],
        evidence: [
          {
            id: 5,
            message_id: 55,
            conversation_id: 9,
            sender_name: '王小明',
            occurred_at: '2026-11-18T01:15:00Z',
            content: '发布窗口确认在周四'
          }
        ]
      }
    })
    await flushPromises()
    const timeline = wrapper.get('[aria-labelledby="event-timeline-title"]')
    expect(timeline.text()).toContain('发布窗口确认在周四')
    expect(timeline.text()).toContain('王小明')
    expect(timeline.text()).not.toContain('整理记录')
    expect(timeline.text()).not.toContain('真实内容')
    expect(timeline.text()).not.toContain('张卫震')
    await timeline.get('article button').trigger('click')
    expect(wrapper.emitted('select-citation')[0][0]).toMatchObject({
      kind: 'message',
      id: 55,
      conversation_id: 9
    })
  })

  it('keeps the event summary concise without duplicating structured notes', async () => {
    spacesApi.getEventNotes.mockResolvedValue({
      data: {
        data: {
          list: [
            {
              id: 3,
              title: '报价讨论',
              structured_data: {
                facts: [{ text: '客户需要年度报价' }],
                actions: [{ text: '周四前发送报价' }]
              }
            }
          ],
          pagination: {}
        }
      }
    })
    const longContent = '摘要'.repeat(130)
    const wrapper = render({
      selected: { ...events[0], content: longContent, note_ids: [3] }
    })
    await flushPromises()
    expect(wrapper.find('.ws-event-summary').text()).not.toContain(longContent)
    expect(wrapper.find('.ws-structured').exists()).toBe(false)
    expect(wrapper.find('#event-timeline-title').text()).toBe('时间线')
    await wrapper.find('.ws-event-summary button').trigger('click')
    expect(wrapper.find('.ws-event-summary').text()).toContain(longContent)
    await wrapper.setProps({ selected: { ...events[1], content: longContent } })
    expect(wrapper.find('.ws-event-summary').text()).not.toContain(longContent)
  })

  it('shows event labels in details, not in the sidebar', async () => {
    const tagged = {
      ...events[0],
      tags: [{ id: 1, tag_key: 'urgent', label: '紧急' }]
    }
    spacesApi.getEventTags.mockResolvedValue({ data: { data: tagged.tags } })
    const wrapper = render({ events: [tagged], selected: tagged })
    await flushPromises()
    expect(wrapper.find('.ws-rail').text()).not.toContain('紧急')
    expect(wrapper.find('[aria-label="按标签筛选"]').exists()).toBe(false)
    expect(wrapper.find('.ws-det .ws-tag-edit').text()).toContain('紧急')
    expect(wrapper.find('[aria-label="移除标签 紧急"]').exists()).toBe(false)
  })

  it('shows an empty timeline and keeps linked notes accessible without evidence', async () => {
    const wrapper = render({ selected: { ...events[0], note_ids: [3] } })
    await flushPromises()
    const timeline = wrapper.get('[aria-labelledby="event-timeline-title"]')
    expect(timeline.text()).toContain('暂无原文证据')
    await timeline.get('button').trigger('click')
    expect(wrapper.emitted('show-notes')).toHaveLength(1)
  })

  it('emits a follow-up question instead of answering inline', async () => {
    const wrapper = render({ selected: { ...events[0], note_ids: [] } })
    await flushPromises()
    await wrapper.find('.ws-composer input').setValue('客户最早什么时候提的？')
    await wrapper.find('.ws-det-foot').trigger('submit')
    expect(wrapper.emitted('ask')[0][0]).toBe('客户最早什么时候提的？')
  })

  it('keeps personal progress and action history separate from the global event', async () => {
    const wrapper = render({
      events: [eventWithTodos],
      selected: eventDetail,
      personalTodoSupported: true,
      remoteFilters: true
    })
    expect(wrapper.get('.ws-state-line').text()).toContain('事件进度：已完成')
    const row = wrapper.get('.ws-row').text()
    expect(row).toContain('我的待办：未完成')
    expect(row).not.toContain('确认发布提纲')
    expect(row).not.toContain('审核发布邮件')

    const mine = wrapper.get('[aria-label="我的待办"]')
    expect(mine.text()).toContain('起草发布邮件')
    expect(mine.text()).toContain('跟进审批')
    const history = wrapper.get('[aria-label="我的已完成记录"]')
    expect(history.text()).toContain('确认发布提纲')
    const others = wrapper.get('[aria-label="其他参与者"]')
    expect(others.text()).toContain('审核发布邮件')
    expect(others.text()).toContain('小李')
    expect(others.find('button').exists()).toBe(false)

    const [complete, endFollowUp] = mine.findAll('button')
    expect(complete.text()).toBe('完成')
    expect(endFollowUp.text()).toBe('结束跟进')
    await complete.trigger('click')
    await endFollowUp.trigger('click')
    expect(history.get('button').text()).toBe('重新打开')
    await history.get('button').trigger('click')
    expect(wrapper.emitted('update-personal-action')).toEqual([
      [{ reference: 'draft', operation: 'complete' }],
      [{ reference: 'follow-up', operation: 'end_follow_up' }],
      [{ reference: 'outline', operation: 'reopen' }]
    ])
  })

  it('shows the next personal follow-up on a globally completed event row', () => {
    const wrapper = render({
      events: [
        {
          ...eventWithTodos,
          viewer_actions: [
            {
              ...eventWithTodos.viewer_actions[1],
              action: '确认审批进度'
            },
            viewerAction
          ]
        }
      ],
      selected: eventDetail,
      personalTodoSupported: true,
      remoteFilters: true,
      remoteFilter: { viewer_relevance: 'my_todo' }
    })
    const row = wrapper.get('.ws-row')
    expect(row.text()).toContain('跟进：确认审批进度')
    expect(row.get('.ws-row-sub').text()).toContain('未完成')
    expect(row.get('.ws-ring').classes()).toContain('mine')
    expect(row.get('.ws-ring').classes()).not.toContain('done')
    expect(wrapper.get('.ws-state-line').text()).toBe('事件进度：已完成')
  })

  it.each([
    ['done', '已完成'],
    ['unknown', '待确认']
  ])(
    'uses personal %s state even when the event is ongoing',
    (status, label) => {
      const event = {
        ...eventDetail,
        status: 'in_progress',
        viewer_todo_status: status,
        viewer_actions: []
      }
      const wrapper = render({
        events: [event],
        selected: event,
        personalTodoSupported: true,
        remoteFilters: true,
        remoteFilter: { viewer_relevance: 'my_todo' }
      })
      const row = wrapper.get('.ws-row')
      expect(row.get('.ws-row-sub').text()).toBe(label)
      expect(row.get('.ws-ring').classes('done')).toBe(status === 'done')
      expect(row.get('.ws-ring').classes('rel')).toBe(false)
      expect(wrapper.get('.ws-state-line').text()).toBe('事件进度：进行中')
    }
  )

  it('does not grant personal action permissions to a global event editor', () => {
    const wrapper = render({
      personalTodoSupported: true,
      canEdit: true,
      selected: { ...eventDetail, can_update_personal_actions: false }
    })
    expect(wrapper.text()).toContain('编辑事件')
    const mine = wrapper.get('[aria-label="我的待办"]')
    expect(mine.text()).toContain('起草发布邮件')
    expect(mine.find('button').exists()).toBe(false)
    expect(
      wrapper.get('[aria-label="我的已完成记录"]').find('button').exists()
    ).toBe(false)
  })
})
