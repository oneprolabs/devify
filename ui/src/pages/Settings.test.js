// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import { settingsApi } from '@/api/settings'
import { authApi, getAvailableScenes } from '@/api/auth'
import { useUserStore } from '@/store/user'
import i18n from '@/i18n'
import Settings from './Settings.vue'

vi.mock('@/api/settings', () => ({
  settingsApi: { getSettingsList: vi.fn(), saveSettingByKey: vi.fn() }
}))
vi.mock('@/api/auth', () => ({
  authApi: { getProfile: vi.fn() },
  getAvailableScenes: vi.fn()
}))
vi.mock('@/components/layout/AppLayout.vue', () => ({
  default: { template: '<div><slot /></div>' }
}))

it('offers a retry and prevents saving defaults when settings fail to load', async () => {
  settingsApi.getSettingsList
    .mockRejectedValueOnce(new Error('timeout'))
    .mockResolvedValueOnce([])
  const pinia = createPinia()
  const users = useUserStore(pinia)
  users.setUser({ id: 1, virtual_email: null })
  const wrapper = mount(Settings, {
    global: {
      plugins: [pinia, i18n],
      stubs: { PageHeader: true, SceneSelector: true, MailboxSection: true }
    }
  })
  await flushPromises()
  expect(authApi.getProfile).not.toHaveBeenCalled()

  const saveButton = () =>
    wrapper
      .findAll('button')
      .find((b) => b.text() === i18n.global.t('common.save'))
  await wrapper
    .findAll('button')
    .find((b) => b.text() === i18n.global.t('settings.emailConfigTitle'))
    .trigger('click')
  const alert = wrapper.get('[role="alert"]')
  expect(saveButton().element.disabled).toBe(true)
  await wrapper.get('form').trigger('submit')
  expect(settingsApi.saveSettingByKey).not.toHaveBeenCalled()

  await alert.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(saveButton().element.disabled).toBe(false)
  wrapper.unmount()
})

it('uses themed menus for language and scene and saves the selected values', async () => {
  settingsApi.getSettingsList.mockResolvedValue([
    { key: 'prompt_config', value: { language: 'en', scene: 'daily' } }
  ])
  getAvailableScenes.mockResolvedValue({
    data: [
      { key: 'daily', name: '日常聊天' },
      { key: 'tracking', name: '产品问题跟踪', description: '跟进产品问题' }
    ]
  })
  const pinia = createPinia()
  const users = useUserStore(pinia)
  users.setUser({ id: 1, virtual_email: null })
  vi.spyOn(users, 'updateProfile').mockResolvedValue()
  const wrapper = mount(Settings, {
    global: {
      plugins: [pinia, i18n],
      stubs: { PageHeader: true, MailboxSection: true }
    }
  })
  try {
    await flushPromises()
    const button = (label) =>
      wrapper.findAll('button').find((item) => item.text() === label)
    await wrapper
      .findAll('nav button')
      .find(
        (item) =>
          item.get('span').text() === i18n.global.t('settings.preferences')
      )
      .trigger('click')
    await flushPromises()
    expect(wrapper.find('select').exists()).toBe(false)

    const choose = async (current, next) => {
      await button(current).trigger('click')
      const menu = document.body.querySelector('[data-filter-select-menu]')
      Array.from(menu.querySelectorAll('button'))
        .find((option) => option.textContent.trim() === next)
        .click()
      await flushPromises()
    }

    await choose(
      i18n.global.t('settings.languages.en'),
      i18n.global.t('settings.languages.es')
    )
    await choose('日常聊天', '产品问题跟踪')
    expect(wrapper.text()).toContain('跟进产品问题')
    await button(i18n.global.t('common.save')).trigger('click')
    await flushPromises()
    expect(settingsApi.saveSettingByKey).toHaveBeenCalledWith(
      expect.objectContaining({
        key: 'prompt_config',
        value: { language: 'es', scene: 'tracking' }
      })
    )
  } finally {
    wrapper.unmount()
  }
})
