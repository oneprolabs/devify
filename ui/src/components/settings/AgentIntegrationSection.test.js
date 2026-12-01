// @vitest-environment happy-dom
import { expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import zhCN from '@/locales/zh-CN.json'
import { agentAccess } from '@/api/agentAccess'
import AgentIntegrationSection from './AgentIntegrationSection.vue'

vi.mock('@/api/index', () => ({
  default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() }
}))

it('confirms the personal space and keeps event permission opt-in', async () => {
  const info = {
    enabled: true,
    mcp_url: 'http://127.0.0.1:18080/api/mcp',
    exchange_url:
      'http://127.0.0.1:18080/api/v1/agent-access/connections/exchange',
    setup_skill_url: 'https://raw.githubusercontent.com/org/repo/rev/SKILL.md',
    setup_url: 'https://raw.githubusercontent.com/org/repo/rev/SETUP.md',
    personal_space: { id: 'personal', name: '我的空间' },
    connections: [
      {
        id: 2,
        client_name: 'Codex',
        state: 'unverified',
        spaces: [{ name: '我的空间' }],
        scopes: ['todos:read'],
        expires_at: '2026-12-31T10:00:00Z'
      }
    ],
    grant: null
  }
  vi.spyOn(agentAccess, 'integration').mockResolvedValue(info)
  const issue = vi.spyOn(agentAccess, 'issue').mockResolvedValue({
    id: 1,
    code: 'single-use-code',
    code_expires_at: '2026-12-01T18:05:00Z',
    expires_at: '2026-12-31T10:00:00Z'
  })
  const i18n = createI18n({
    legacy: false,
    locale: 'zh-CN',
    messages: { 'zh-CN': zhCN }
  })
  const page = mount(AgentIntegrationSection, { global: { plugins: [i18n] } })
  await flushPromises()
  expect(page.get('h2').classes()).toEqual(
    expect.arrayContaining(['text-sm', 'font-medium', 'text-ink'])
  )
  expect(page.get('header > p').classes()).toContain('text-xs')
  expect(page.get('article').classes()).toEqual(
    expect.arrayContaining(['text-xs', 'text-ink-2'])
  )
  for (const label of ['刷新连接', '撤销授权']) {
    const button = page.findAll('button').find((item) => item.text() === label)
    expect(button.classes()).toContain('h-7')
  }
  expect(page.text()).toContain('我的空间')
  expect(page.get('input[value="events:read"]').element.checked).toBe(false)
  expect(page.get('button[type=submit]').text()).toBe('生成连接提示词')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(issue).toHaveBeenCalledWith({
    space_id: 'personal',
    days: 30,
    scopes: ['todos:read', 'reports:read', 'email:read'],
    client: 'native'
  })
  const prompt = page.get('textarea').element.value
  expect(prompt).toContain(info.setup_url)
  expect(prompt).toContain(info.setup_skill_url)
  expect(prompt).toContain(info.mcp_url)
  expect(prompt).toContain(info.exchange_url)
  expect(prompt).toContain('single-use-code')
  expect(prompt).not.toMatch(/install\.py|Python|Node\.js/i)
  const copy = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
  await page
    .findAll('button')
    .find((node) => node.text() === zhCN.agentAccess.copy)
    .trigger('click')
  expect(copy).toHaveBeenCalledExactlyOnceWith(prompt)
  expect(page.text()).not.toContain(zhCN.agentAccess.copyCredential)
  expect(page.text()).not.toContain('已连接')
  await page.get('input[value="events:read"]').setValue(true)
  expect(page.find('textarea').exists()).toBe(false)
  page.unmount()
  vi.restoreAllMocks()
})

it('shows one credential copy action for the WorkBuddy connector', async () => {
  const url =
    'https://app.aimychats.com/api/v1/agent-access/workbuddy/connector.zip'
  vi.spyOn(agentAccess, 'integration').mockResolvedValue({
    enabled: true,
    workbuddy_url: url,
    personal_space: { id: 'personal', name: '我的空间' },
    connections: [
      {
        id: 3,
        client_name: 'WorkBuddy',
        state: 'unverified',
        spaces: [],
        scopes: []
      }
    ]
  })
  const issue = vi.spyOn(agentAccess, 'issue').mockResolvedValue({
    id: 3,
    access_token: 'private-credential',
    expires_at: '2026-12-31T10:00:00Z'
  })
  const copy = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
  const i18n = createI18n({
    legacy: false,
    locale: 'zh-CN',
    messages: { 'zh-CN': zhCN }
  })
  const page = mount(AgentIntegrationSection, { global: { plugins: [i18n] } })
  await flushPromises()
  await page
    .findAll('button')
    .find((node) => node.text() === '连接 WorkBuddy')
    .trigger('click')
  await flushPromises()
  expect(issue).toHaveBeenCalledWith(
    expect.objectContaining({ client: 'workbuddy' })
  )
  expect(page.get('a').attributes('href')).toBe(url)
  expect(page.find('textarea').exists()).toBe(false)
  expect(page.html()).not.toContain('private-credential')
  await page
    .findAll('button')
    .find((node) => node.text() === '复制连接凭据')
    .trigger('click')
  expect(copy).toHaveBeenCalledWith('private-credential')
  page.unmount()
  vi.restoreAllMocks()
})

it('does not start polling when issuance finishes after leaving settings', async () => {
  const integration = vi.spyOn(agentAccess, 'integration').mockResolvedValue({
    enabled: true,
    personal_space: { id: 'personal', name: '我的空间' },
    connections: []
  })
  let finishIssue
  vi.spyOn(agentAccess, 'issue').mockReturnValue(
    new Promise((resolve) => {
      finishIssue = resolve
    })
  )
  const timeout = vi.spyOn(globalThis, 'setTimeout')
  const interval = vi.spyOn(globalThis, 'setInterval')
  const i18n = createI18n({
    legacy: false,
    locale: 'zh-CN',
    messages: { 'zh-CN': zhCN }
  })
  const page = mount(AgentIntegrationSection, { global: { plugins: [i18n] } })
  try {
    await flushPromises()
    expect(integration).toHaveBeenCalledOnce()
    await page.get('form').trigger('submit')
    page.unmount()
    finishIssue({
      id: 4,
      code: 'single-use-code',
      code_expires_at: '2026-12-31T10:05:00Z',
      expires_at: '2027-01-30T10:00:00Z'
    })
    await flushPromises()
    expect(timeout.mock.calls.some(([, delay]) => delay === 4000)).toBe(false)
    expect(interval.mock.calls.some(([, delay]) => delay === 4000)).toBe(false)
  } finally {
    vi.restoreAllMocks()
  }
})
