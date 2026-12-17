// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import SpaceChats from './SpaceChats.vue'
import EvidenceThread from '@/components/spaces/EvidenceThread.vue'
import { spacesApi } from '@/api/spaces'

const route = { query: {} }

vi.mock('@/components/layout/AppLayout.vue', () => ({
  default: { template: '<div><slot /></div>' }
}))
vi.mock('@/api/spaces', () => ({
  spacesApi: {
    getConversations: vi.fn(),
    getMessages: vi.fn(),
    getMessage: vi.fn(),
    getEvents: vi.fn()
  }
}))
vi.mock('vue-router', () => ({
  useRoute: () => route
}))
vi.mock('@/composables/useAvatars', () => ({
  useAvatars: () => ({ resolve: (url) => (url ? 'blob:avatar' : '') })
}))
vi.mock('@/composables/useChatMedia', () => ({
  useChatMedia: () => ({ resolve: (url) => (url ? 'blob:media' : '') })
}))

const conversation = {
  id: 2,
  platform: 'wechat',
  title: '项目群',
  source_conversation_id: 'group-a',
  message_count: 1229,
  participant_count: 6,
  event_count: 5,
  pending_event_count: 3,
  last_message_at: '2026-11-01T10:00:00Z',
  last_message_preview: '今天下午对齐一下',
  last_message_sender: '都乐'
}
const message = {
  id: 11,
  preview: '今天下午对齐一下',
  sender_name: '都乐',
  direction: 'incoming',
  occurred_at: '2026-11-01T10:00:00Z'
}
const event = {
  id: 9,
  title: '客户追问修复时间',
  content: '客户在群里第三次追问。',
  status: 'open',
  tags: [{ id: 1, label: '客户' }],
  last_activity_at: '2026-11-01T10:00:00Z'
}

describe('SpaceChats', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    route.query = {}
    spacesApi.getConversations.mockResolvedValue({
      data: {
        data: {
          list: [conversation],
          counts: { total: 12, pending: 3 },
          pagination: { total: 12 }
        }
      }
    })
    spacesApi.getMessages.mockResolvedValue({
      data: {
        data: {
          list: [message],
          pagination: { page: 13, previous: '/messages?page=12' }
        }
      }
    })
    spacesApi.getMessage.mockResolvedValue({
      data: {
        data: { parts: [{ id: 1, kind: 'text', text: '今天下午对齐一下' }] }
      }
    })
    spacesApi.getEvents.mockResolvedValue({
      data: {
        data: {
          list: [event],
          pagination: { total: 5 }
        }
      }
    })
  })

  const mountPage = async () => {
    const wrapper = mount(SpaceChats, {
      props: { spaceId: '3' },
      global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } }
    })
    await flushPromises()
    return wrapper
  }

  it('shows the rail filters, event counts and last-message preview', async () => {
    const wrapper = await mountPage()

    const filters = wrapper.findAll('.rail-head .seg button')
    expect(filters[0].text()).toContain('全部')
    expect(filters[0].text()).toContain('12')
    expect(filters[1].text()).toContain('有待处理')
    expect(filters[1].text()).toContain('3')
    expect(wrapper.text()).toContain('都乐：今天下午对齐一下')
    expect(wrapper.text()).toContain('5 个事件')
    expect(wrapper.text()).toContain('待处理')
  })

  it('shows the conversation list while the first transcript is pending', async () => {
    let resolveMessages
    spacesApi.getMessages.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveMessages = resolve
      })
    )
    const wrapper = await mountPage()

    expect(wrapper.get('.conv-row').text()).toContain('项目群')
    expect(wrapper.find('.msg-av').exists()).toBe(false)

    resolveMessages({ data: { data: { list: [message] } } })
    await flushPromises()
    expect(wrapper.find('.msg-av').exists()).toBe(true)
    wrapper.unmount()
  })

  it('opens the raw transcript first with sender avatars', async () => {
    const wrapper = await mountPage()

    expect(spacesApi.getMessages).toHaveBeenCalledWith(
      '3',
      2,
      {
        page_size: 100,
        page: 'last'
      },
      expect.any(AbortSignal)
    )
    expect(spacesApi.getEvents).not.toHaveBeenCalled()
    expect(wrapper.find('.msg-av').text()).toBe('都')
    expect(wrapper.text()).toContain('今天下午对齐一下')
    expect(wrapper.text()).toContain('上面还有更早的消息')
    expect(wrapper.text()).toContain('云端 1229 条 · 6 人 · 5 个事件 · 待处理')
  })

  it('aligns only explicitly outgoing messages on the right', async () => {
    spacesApi.getMessages.mockResolvedValue({
      data: {
        data: {
          list: [
            message,
            { ...message, id: 12, direction: 'outgoing' },
            { ...message, id: 13, direction: 'unknown' }
          ],
          pagination: { page: 1 }
        }
      }
    })

    const wrapper = await mountPage()
    const rows = wrapper.findAll('.msg')
    expect(rows[0].classes()).not.toContain('msg-outgoing')
    expect(rows[1].classes()).toContain('msg-outgoing')
    expect(rows[2].classes()).not.toContain('msg-outgoing')
  })

  it.each(['wechat', 'whatsapp', 'another-source', 'constructor'])(
    'uses the same sender and private media presentation for %s',
    async (platform) => {
      spacesApi.getConversations.mockResolvedValue({
        data: { data: { list: [{ ...conversation, platform }] } }
      })
      const outgoing = {
        ...message,
        sender_name: 'raw-opaque-sender-value',
        direction: 'outgoing',
        preview: '[视频]',
        media: [{ id: 21, kind: 'video', media_url: '/v1/private-video' }]
      }
      spacesApi.getMessages.mockResolvedValue({
        data: {
          data: {
            list: [
              outgoing,
              { ...message, id: 12 },
              {
                id: 13,
                direction: 'outgoing',
                viewer_direction: 'incoming',
                sender_key: 'opaque-id'
              }
            ]
          }
        }
      })
      spacesApi.getMessage.mockResolvedValue({
        data: {
          data: {
            parts: [
              { id: 21, kind: 'video', media_url: '/v1/private-video' },
              { id: 22, kind: 'audio', media_url: '/v1/private-audio' },
              { id: 23, kind: 'file', media_url: '/v1/private-file' }
            ]
          }
        }
      })

      const wrapper = await mountPage()
      const rows = wrapper.findAll('.msg')
      if (platform === 'constructor') {
        expect(wrapper.get('.conv-meta').text()).toContain('constructor')
        expect(wrapper.get('.conv-meta').text()).not.toContain('[native code]')
      }
      expect(rows[0].find('.msg-meta span').exists()).toBe(false)
      expect(rows[0].get('.msg-meta time').attributes('datetime')).toBe(
        message.occurred_at
      )
      expect(rows[0].get('.msg-av').text()).toBe('我')
      expect(rows[1].get('.msg-meta span').text()).toBe('都乐')
      expect(rows[2].get('.msg-meta span').text()).toBe('未知发送者')
      expect(rows[2].classes()).not.toContain('msg-outgoing')
      await rows[0].get('button.bub').trigger('click')
      await flushPromises()
      expect(rows[0].get('video').attributes('src')).toBe('blob:media')
      expect(rows[0].get('video').attributes('controls')).toBeDefined()
      expect(rows[0].get('audio').attributes('src')).toBe('blob:media')
      expect(rows[0].get('a.part-file').attributes('href')).toBe('blob:media')
      wrapper.unmount()

      const evidence = mount(EvidenceThread, {
        props: { spaceId: '3', conversationId: 2 }
      })
      await flushPromises()
      expect(evidence.findAll('.ev-sender').map((el) => el.text())).toEqual([
        '我',
        '都乐',
        '未知发送者'
      ])
      expect(evidence.get('video').attributes('src')).toBe('blob:media')
      evidence.unmount()
    }
  )

  it('loads events only when the event tab opens', async () => {
    const wrapper = await mountPage()

    expect(spacesApi.getEvents).not.toHaveBeenCalled()
    expect(wrapper.findAll('.det-tabs button')[0].text()).toContain('5')

    await wrapper.findAll('.det-tabs button')[0].trigger('click')
    await flushPromises()

    expect(spacesApi.getEvents).toHaveBeenCalledWith(
      '3',
      {
        conversation_id: 2,
        page_size: 100
      },
      expect.any(AbortSignal)
    )
    expect(wrapper.text()).toContain('客户追问修复时间')
  })

  it('asks the API for conversations with pending events', async () => {
    const wrapper = await mountPage()

    await wrapper.findAll('.rail-head .seg button')[1].trigger('click')
    await flushPromises()

    expect(spacesApi.getConversations).toHaveBeenLastCalledWith(
      '3',
      {
        page_size: 100,
        filter: 'pending'
      },
      expect.any(AbortSignal)
    )
  })

  it('renders real avatars when the server provides them', async () => {
    spacesApi.getConversations.mockResolvedValue({
      data: {
        data: {
          list: [{ ...conversation, avatar_url: 'http://api/avatar/1' }],
          counts: { total: 1, pending: 3 },
          pagination: { total: 1 }
        }
      }
    })
    spacesApi.getMessages.mockResolvedValue({
      data: {
        data: {
          list: [
            {
              ...message,
              sender_avatar_url: 'http://api/avatar/2'
            }
          ],
          pagination: { page: 1 }
        }
      }
    })

    const wrapper = await mountPage()

    expect(wrapper.findAll('.conv-row img.av-img').length).toBe(1)
    expect(wrapper.findAll('.msg-av img.av-img').length).toBe(1)
    expect(wrapper.find('.msg-av').text()).toBe('')
  })

  it('renders an uploaded image in the expanded message', async () => {
    spacesApi.getMessage.mockResolvedValue({
      data: {
        data: {
          parts: [
            {
              id: 2,
              kind: 'image',
              binding_state: 'available',
              media_url: '/v1/spaces/3/media/42',
              media_content_type: 'image/png'
            }
          ]
        }
      }
    })

    const wrapper = await mountPage()
    await wrapper.find('.bub').trigger('click')
    await flushPromises()

    const image = wrapper.find('.part-image')
    expect(image.exists()).toBe(true)
  })

  it('shows playable voice directly and preserves transcript text', async () => {
    spacesApi.getMessages.mockResolvedValue({
      data: {
        data: {
          list: [
            {
              ...message,
              preview: '[语音] 明天下午开会',
              media: [
                { id: 12, kind: 'audio', media_url: '/v1/spaces/3/media/12' }
              ]
            }
          ],
          pagination: { page: 1 }
        }
      }
    })
    const wrapper = await mountPage()
    expect(wrapper.find('[aria-label="播放语音"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('明天下午开会')
    expect(spacesApi.getMessage).not.toHaveBeenCalled()
  })

  it('renders an uploaded image inline instead of the placeholder', async () => {
    spacesApi.getMessages.mockResolvedValue({
      data: {
        data: {
          list: [
            {
              ...message,
              preview: '[图片]',
              media: [
                {
                  id: 8,
                  kind: 'image',
                  media_url: '/v1/spaces/3/media/43'
                }
              ]
            }
          ],
          pagination: { page: 1 }
        }
      }
    })

    const wrapper = await mountPage()

    const observers = []
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(callback) {
          observers.push(callback)
        }
        observe() {}
        disconnect() {}
      }
    )
    wrapper.unmount()
    const visibleWrapper = await mountPage()
    observers.forEach((callback) => callback([{ isIntersecting: true }]))
    await flushPromises()
    const image = visibleWrapper.find('.bub-image')
    expect(image.exists()).toBe(true)
    expect(image.attributes('src')).toBe('blob:media')
    expect(visibleWrapper.find('.bub').exists()).toBe(false)
    await image.trigger('click')
    await flushPromises()
    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog.querySelector('img').getAttribute('src')).toBe('blob:media')
    document.activeElement.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })
    )
    await flushPromises()
    expect(document.body.contains(dialog)).toBe(false)
    visibleWrapper.unmount()
    vi.unstubAllGlobals()
  })

  it('keeps an honest empty state for the chat summary', async () => {
    const wrapper = await mountPage()

    await wrapper.findAll('.det-tabs button')[2].trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('云端还没有为这个会话生成聊天总结')
  })

  it('shows the onboarding empty state when there are no conversations', async () => {
    spacesApi.getConversations.mockResolvedValue({
      data: {
        data: {
          list: [],
          counts: { total: 0, pending: 0 },
          pagination: { total: 0, next: null }
        }
      }
    })

    const wrapper = await mountPage()

    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.find('.onboarding').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('会话加载失败')
    expect(spacesApi.getMessages).not.toHaveBeenCalled()
  })

  it('explains an unreadable space instead of blaming the network', async () => {
    spacesApi.getConversations.mockRejectedValue({
      response: {
        status: 404,
        data: { code: 404, message: 'failed', data: {} }
      }
    })

    const wrapper = await mountPage()

    expect(wrapper.find('[role="alert"]').text()).toContain(
      '空间不存在或你无权访问'
    )
    expect(wrapper.find('.onboarding').exists()).toBe(false)
    expect(wrapper.text()).toContain('会话暂时无法加载')
  })

  it('restores the open conversation after a failed refresh', async () => {
    const second = { ...conversation, id: 5, title: '另一个群' }
    spacesApi.getConversations.mockResolvedValue({
      data: {
        data: {
          list: [conversation, second],
          counts: { total: 2, pending: 0 },
          pagination: { total: 2 }
        }
      }
    })

    const wrapper = await mountPage()
    await wrapper.findAll('.conv-row')[1].trigger('click')
    await flushPromises()
    expect(spacesApi.getMessages).toHaveBeenLastCalledWith(
      '3',
      5,
      {
        page_size: 100,
        page: 'last'
      },
      expect.any(AbortSignal)
    )

    spacesApi.getConversations.mockRejectedValueOnce({
      response: { status: 500, data: {} }
    })
    const refresh = wrapper.get('[aria-label="刷新会话"]')
    await refresh.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('会话加载失败')

    await refresh.trigger('click')
    await flushPromises()
    expect(spacesApi.getMessages).toHaveBeenLastCalledWith(
      '3',
      5,
      {
        page_size: 100,
        page: 'last'
      },
      expect.any(AbortSignal)
    )
  })

  it('filters the rail by search text', async () => {
    const wrapper = await mountPage()

    await wrapper.find('.rail-search input').setValue('对齐')
    expect(wrapper.text()).toContain('项目群')

    await wrapper.find('.rail-search input').setValue('不存在')
    expect(wrapper.text()).toContain('没有符合条件的会话')
  })
})
