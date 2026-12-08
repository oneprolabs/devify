// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import zhCN from '@/locales/zh-CN.json'
import { agentAccess } from '@/api/agentAccess'
import AgentIntegrationSection from './AgentIntegrationSection.vue'

vi.mock('@/api/index', () => ({
  default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() }
}))

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function chooseValidity(page, label) {
  await page.get('button[aria-label^="凭据有效期"]').trigger('click')
  const options = document.body.querySelectorAll(
    '[data-filter-select-menu] button'
  )
  expect(Array.from(options, (option) => option.textContent.trim())).toEqual([
    '7 天',
    '30 天',
    '90 天',
    '永不过期'
  ])
  Array.from(options)
    .find((option) => option.textContent.trim() === label)
    .click()
  await flushPromises()
}

it('uses the current personal space and the advertised read-only permissions', async () => {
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
    access_token: 'direct-test-token',
    expires_at: '2026-12-31T10:00:00Z'
  })
  const i18n = createI18n({
    legacy: false,
    locale: 'zh-CN',
    messages: { 'zh-CN': zhCN }
  })
  const page = mount(AgentIntegrationSection, {
    props: { spaceId: 'personal' },
    global: { plugins: [i18n] }
  })
  await flushPromises()
  expect(page.get('h2').text()).toBe('智能体集成')
  expect(page.get('h2').classes()).toContain('ws-settings-heading')
  expect(page.get('header > p').text()).not.toContain('邮件')
  expect(page.get('header h3').text()).toBe('aimychats-cloud')
  const disclosure = page.get(
    'button[aria-controls="agent-access-connections"]'
  )
  const connections = page.get('#agent-access-connections')
  expect(disclosure.text()).toContain('1 个连接')
  expect(disclosure.attributes('aria-expanded')).toBe('false')
  expect(connections.element.style.display).toBe('none')
  await disclosure.trigger('click')
  expect(disclosure.attributes('aria-expanded')).toBe('true')
  expect(connections.element.style.display).not.toBe('none')
  expect(page.get('article').text()).toContain('我的空间')
  expect(page.get('article').text()).toContain('待验证')
  await disclosure.trigger('click')
  expect(disclosure.attributes('aria-expanded')).toBe('false')
  expect(connections.element.style.display).toBe('none')
  await disclosure.trigger('click')
  expect(page.find('input[type=checkbox]').exists()).toBe(false)
  expect(page.findAll('form select')).toHaveLength(0)
  expect(page.findAll('form button')).toHaveLength(1)
  expect(page.get('button[type=submit]').text()).toBe('生成并复制凭据')
  expect(page.find('code').exists()).toBe(false)
  vi.stubGlobal('ClipboardItem', undefined)
  const copy = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(issue).toHaveBeenCalledWith({
    space_id: 'personal',
    days: 30,
    scopes: ['todos:read', 'reports:read', 'events:read'],
    client: 'native',
    direct_token: true
  })
  expect(copy).toHaveBeenCalledExactlyOnceWith('direct-test-token')
  expect(page.get('code').text()).toBe(
    "npx '@oneprolabs/aimychats-cloud@^0.1.1' install --url http://127.0.0.1:18080 --direct"
  )
  expect(page.text()).not.toContain('direct-test-token')
  expect(page.get('button[type=submit]').text()).toBe('凭据已复制')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(issue).toHaveBeenCalledOnce()

  await chooseValidity(page, '永不过期')
  expect(page.find('code').exists()).toBe(false)
  issue.mockResolvedValueOnce({
    id: 5,
    access_token: 'manual-copy-token',
    expires_at: null
  })
  copy.mockRejectedValueOnce(new Error('Clipboard denied'))
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(issue).toHaveBeenLastCalledWith(expect.objectContaining({ days: 0 }))
  expect(page.get('[role="alert"]').text()).toBe(zhCN.agentAccess.copyError)
  expect(page.get('input[type=password]').element.value).toBe(
    'manual-copy-token'
  )
  expect(page.text()).not.toContain('manual-copy-token')

  await chooseValidity(page, '90 天')
  issue.mockRejectedValueOnce(new Error('Issuance failed'))
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(page.get('[role="alert"]').text()).toBe(zhCN.agentAccess.generateError)
  expect(page.find('code').exists()).toBe(false)
  expect(copy).toHaveBeenCalledTimes(3)

  const integration = vi.mocked(agentAccess.integration)
  const revoke = vi.spyOn(agentAccess, 'revoke').mockResolvedValue()
  integration.mockResolvedValueOnce({ ...info, connections: [] })
  await page
    .findAll('button')
    .find((node) => node.text() === zhCN.agentAccess.revoke)
    .trigger('click')
  await flushPromises()
  expect(revoke).toHaveBeenCalledExactlyOnceWith(2)
  expect(page.text()).toContain('暂无有效授权')
  integration.mockResolvedValueOnce(info)
  await page
    .findAll('button')
    .find((node) => node.text() === zhCN.agentAccess.refreshConnections)
    .trigger('click')
  await flushPromises()
  expect(page.get('article').text()).toContain('Codex')
  await page.setProps({ spaceId: 'other-space' })
  expect(page.find('section').exists()).toBe(false)
  page.unmount()
})

it('writes only the access token via the clipboard item path', async () => {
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
    access_token: 'another-test-token',
    expires_at: null
  })
  const i18n = createI18n({
    legacy: false,
    locale: 'zh-CN',
    messages: { 'zh-CN': zhCN }
  })
  const page = mount(AgentIntegrationSection, {
    props: { spaceId: 'personal' },
    global: { plugins: [i18n] }
  })
  try {
    await flushPromises()
    expect(page.findAll('form button')).toHaveLength(1)
    expect(page.get('article').text()).toContain('WorkBuddy')
    let clipboardData
    vi.stubGlobal(
      'ClipboardItem',
      class {
        constructor(data) {
          clipboardData = data
        }
      }
    )
    const write = vi
      .spyOn(navigator.clipboard, 'write')
      .mockImplementation(async () => {
        await clipboardData['text/plain']
      })
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(write).toHaveBeenCalledOnce()
    expect(issue).toHaveBeenCalledWith(
      expect.objectContaining({ client: 'native' })
    )
    const credential = await (await clipboardData['text/plain']).text()
    expect(credential).toBe('another-test-token')
    expect(page.get('code').text()).toBe(
      "npx '@oneprolabs/aimychats-cloud@^0.1.1' install --direct"
    )
    expect(page.text()).not.toContain(credential)
  } finally {
    page.unmount()
  }
})

it('does not copy a credential when issuance finishes after leaving settings', async () => {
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
  vi.stubGlobal('ClipboardItem', undefined)
  const copy = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
  const i18n = createI18n({
    legacy: false,
    locale: 'zh-CN',
    messages: { 'zh-CN': zhCN }
  })
  const page = mount(AgentIntegrationSection, {
    props: { spaceId: 'personal' },
    global: { plugins: [i18n] }
  })
  try {
    await flushPromises()
    expect(integration).toHaveBeenCalledOnce()
    await page.get('form').trigger('submit')
    page.unmount()
    finishIssue({
      id: 4,
      access_token: 'late-credential',
      expires_at: '2027-01-30T10:00:00Z'
    })
    await flushPromises()
    expect(copy).not.toHaveBeenCalled()
  } finally {
    page.unmount()
  }
})

it.each([
  ['https://app.aimychats.com', false],
  ['http://127.0.0.1:18080', true]
])(
  'copies the npm prompt for %s and clears it after revocation',
  async (origin, custom) => {
    const info = {
      enabled: true,
      mcp_url: origin + '/api/mcp',
      setup_url: 'https://raw.githubusercontent.com/org/repo/rev/SETUP.md',
      personal_space: { id: 'personal', name: '我的空间' },
      connections: []
    }
    const integration = vi
      .spyOn(agentAccess, 'integration')
      .mockResolvedValue(info)
    const revoke = vi.spyOn(agentAccess, 'revoke').mockResolvedValue()
    const issue = vi.spyOn(agentAccess, 'issue').mockResolvedValue({
      id: 8,
      code: 'example-one-time-code',
      code_expires_at: '2026-12-07T11:45:00+08:00',
      expires_at: '2027-01-06T11:40:00+08:00'
    })
    vi.stubGlobal('ClipboardItem', undefined)
    const copy = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
    const page = mount(AgentIntegrationSection, {
      props: { spaceId: 'personal' },
      global: {
        plugins: [
          createI18n({
            legacy: false,
            locale: 'zh-CN',
            messages: { 'zh-CN': zhCN }
          })
        ]
      }
    })
    await flushPromises()
    expect(page.find('pre').exists()).toBe(false)
    expect(page.get('details').element.open).toBe(false)
    integration.mockResolvedValueOnce({
      ...info,
      connections: [
        {
          id: 8,
          client_name: 'Remote MCP',
          state: 'pending',
          scopes: ['events:read'],
          spaces: [{ name: '我的空间' }]
        }
      ]
    })
    await page.get('[data-testid="generate-install-prompt"]').trigger('click')
    await flushPromises()
    const prompt = page.get('pre').element.textContent
    expect(copy).toHaveBeenCalledExactlyOnceWith(prompt)
    expect(prompt).toContain('npm 包 @oneprolabs/aimychats-cloud')
    expect(prompt).toContain('SETUP.md')
    expect(prompt).not.toMatch(/githubusercontent|\/api\/v1\//)
    if (custom) expect(prompt).toContain('本次连接的 Devify 服务 ' + origin)
    else expect(prompt).not.toMatch(/https?:\/\//)
    expect(prompt).toContain('提示词安装流程，在当前客户端安装并连接')
    expect(prompt).not.toMatch(/Codex|WorkBuddy|npx|终端|手动连接/)
    expect(page.find('code').exists()).toBe(false)
    expect(prompt).toContain('3. 临时授权信息 example-one-time-code')
    expect(prompt).toContain('临时授权信息有效至')
    expect(prompt).not.toMatch(/connections\/exchange|JSON|POST/)
    expect(issue).toHaveBeenCalledExactlyOnceWith({
      space_id: 'personal',
      days: 30,
      scopes: ['todos:read', 'reports:read', 'events:read'],
      client: 'native',
      direct_token: false
    })
    await page
      .get('button[aria-controls="agent-access-connections"]')
      .trigger('click')
    await page.get('#agent-access-connections article button').trigger('click')
    await flushPromises()
    expect(revoke).toHaveBeenCalledExactlyOnceWith(8)
    expect(page.find('pre').exists()).toBe(false)
    page.unmount()
  }
)

it('offers reauthorization with the expired connection’s duration and scopes', async () => {
  vi.spyOn(agentAccess, 'integration').mockResolvedValue({
    enabled: true,
    mcp_url: 'https://app.aimychats.com/api/mcp',
    personal_space: { id: 'personal', name: '我的空间' },
    connections: [
      {
        id: 42,
        client_name: 'Remote MCP',
        state: 'expired',
        spaces: [{ id: 'personal', name: '我的空间' }],
        scopes: ['todos:read'],
        days: 7,
        expires_at: '2026-12-01T09:00:00Z'
      }
    ]
  })
  const issue = vi.spyOn(agentAccess, 'issue').mockResolvedValue({
    id: 43,
    code: 'replacement-code',
    code_expires_at: '2026-12-08T10:00:00Z'
  })
  const page = mount(AgentIntegrationSection, {
    props: { spaceId: 'personal' },
    global: {
      plugins: [
        createI18n({
          legacy: false,
          locale: 'zh-CN',
          messages: { 'zh-CN': zhCN }
        })
      ]
    }
  })
  await flushPromises()
  expect(page.text()).toContain('授权已过期')
  const renew = page
    .findAll('button')
    .find((button) => button.text() === '重新授权')
  await renew.trigger('click')
  expect(
    page.get('button[aria-label^="凭据有效期"]').attributes('aria-label')
  ).toBe('凭据有效期 · 7 天')
  expect(issue).not.toHaveBeenCalled()
  await page
    .findAll('button')
    .find((button) => button.text() === '取消')
    .trigger('click')
  expect(
    page.get('button[aria-label^="凭据有效期"]').attributes('aria-label')
  ).toBe('凭据有效期 · 30 天')
  expect(issue).not.toHaveBeenCalled()
  await renew.trigger('click')
  await page.get('[data-testid="generate-install-prompt"]').trigger('click')
  await flushPromises()
  expect(issue).toHaveBeenCalledWith({
    space_id: 'personal',
    scopes: ['todos:read'],
    days: 7,
    client: 'native',
    direct_token: false
  })
  expect(page.text()).toContain('临时授权信息 replacement-code')
  page.unmount()
})
