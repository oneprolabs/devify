// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import { settingsApi } from '@/api/settings'
import { authApi } from '@/api/auth'
import { useUserStore } from '@/store/user'
import i18n from '@/i18n'
import Settings from './Settings.vue'

vi.mock('@/api/settings', () => ({
  settingsApi: { getSettingsList: vi.fn(), saveSettingByKey: vi.fn() }
}))
vi.mock('@/api/auth', () => ({ authApi: { getProfile: vi.fn() } }))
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
