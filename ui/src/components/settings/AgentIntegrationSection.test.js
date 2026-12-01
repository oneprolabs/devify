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
    skill_url: 'http://127.0.0.1:18080/official/SKILL.md',
    installer_url: 'http://127.0.0.1:18080/official/install.py',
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
    code: 'short-lived-code',
    code_expires_at: '2026-12-01T10:05:00Z',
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
    scopes: ['todos:read', 'reports:read', 'email:read']
  })
  const prompt = page.get('textarea').element.value
  expect(prompt).toContain('short-lived-code')
  expect(prompt).toContain('/official/install.py')
  expect(prompt).toContain('/official/SKILL.md')
  expect(prompt).not.toContain('codex mcp login')
  expect(page.text()).not.toContain('已连接')
  await page.get('input[value="events:read"]').setValue(true)
  expect(page.find('textarea').exists()).toBe(false)
  page.unmount()
  vi.restoreAllMocks()
})
