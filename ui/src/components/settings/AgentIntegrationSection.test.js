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
  expect(page.findAll('form button')).toHaveLength(1)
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
  expect(page.text()).not.toContain('复制连接凭据')
  expect(page.text()).not.toContain('已连接')
  await page.get('input[value="events:read"]').setValue(true)
  expect(page.find('textarea').exists()).toBe(false)
  page.unmount()
  vi.restoreAllMocks()
})

it('keeps a single prompt even when the backend advertises a WorkBuddy package', async () => {
  vi.spyOn(agentAccess, 'integration').mockResolvedValue({
    enabled: true,
    workbuddy_url: 'https://app.aimychats.com/connector.zip',
    mcp_url: 'https://app.aimychats.com/api/mcp',
    exchange_url: 'https://app.aimychats.com/connections/exchange',
    setup_url: 'https://app.aimychats.com/SETUP.md',
    setup_skill_url: 'https://app.aimychats.com/SKILL.md',
    personal_space: { id: 'personal', name: '我的空间' },
    connections: [
      {
        id: 3,
        client_name: 'WorkBuddy',
        state: 'connected',
        spaces: [],
        scopes: []
      }
    ]
  })
  const issue = vi.spyOn(agentAccess, 'issue').mockResolvedValue({
    id: 4,
    code: 'single-use-code',
    code_expires_at: '2026-12-01T18:05:00Z'
  })
  const i18n = createI18n({
    legacy: false,
    locale: 'zh-CN',
    messages: { 'zh-CN': zhCN }
  })
  const page = mount(AgentIntegrationSection, { global: { plugins: [i18n] } })
  try {
    await flushPromises()
    expect(page.findAll('form button')).toHaveLength(1)
    expect(page.get('article').text()).toContain('WorkBuddy')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(issue).toHaveBeenCalledWith(
      expect.objectContaining({ client: 'native' })
    )
    const prompt = page.get('textarea').element.value
    expect(prompt).toContain('WorkBuddy')
    expect(prompt).toContain('single-use-code')
    expect(prompt).toContain('https://app.aimychats.com/SETUP.md')
    expect(prompt).toContain('https://app.aimychats.com/SKILL.md')
    expect(prompt).toContain('https://app.aimychats.com/api/mcp')
    expect(prompt).toContain('https://app.aimychats.com/connections/exchange')
    expect(prompt).not.toMatch(/connector\.zip|install\.py|Python|Node\.js/i)
    expect(page.findAll('textarea')).toHaveLength(1)
    const copy = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
    const copyButtons = page
      .findAll('button')
      .filter((button) => button.text().includes('复制'))
    expect(copyButtons.map((button) => button.text())).toEqual([
      zhCN.agentAccess.copy
    ])
    await copyButtons[0].trigger('click')
    expect(copy).toHaveBeenCalledExactlyOnceWith(prompt)
  } finally {
    page.unmount()
    vi.restoreAllMocks()
  }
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
