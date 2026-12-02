// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, expect, it, vi } from 'vitest'
import { authApi } from '@/api/auth'
import i18n from '@/i18n'
import router from '@/router'
import App from './App.vue'

vi.mock('@/api/auth', () => ({ authApi: { getProfile: vi.fn() } }))
vi.mock('@/api/settings', () => ({
  settingsApi: { getPreferences: vi.fn().mockResolvedValue({}) }
}))
vi.mock('@/pages/PersonalWorkspace.vue', () => ({
  default: { template: '<h1>Workspace</h1>' }
}))

vi.mock('@/pages/Auth.vue', () => ({ default: { template: '<h1>Login</h1>' } }))
vi.mock('@/pages/DesktopAuthorize.vue', () => ({
  default: { template: '<h1>Authorize</h1>' }
}))
vi.mock('@/pages/PasswordReset.vue', () => ({
  default: { template: '<h1>Reset password</h1>' }
}))

it('retries a failed initial navigation and only shows feedback for slow subsequent routes', async () => {
  localStorage.setItem('access_token', 'stored')
  let failProfile
  authApi.getProfile
    .mockReturnValueOnce(
      new Promise((_, reject) => {
        failProfile = reject
      })
    )
    .mockResolvedValue({ data: { data: { id: 1 } } })
  let finishRoute
  router.addRoute({
    path: '/_slow',
    component: () =>
      new Promise((resolve) => {
        finishRoute = resolve
      })
  })
  const wrapper = mount(App, {
    global: { plugins: [createPinia(), router, i18n] }
  })
  try {
    await flushPromises()
    expect(wrapper.find('[role="status"]').exists()).toBe(true)
    expect(authApi.getProfile).toHaveBeenCalledOnce()
    failProfile(new Error('timeout'))
    await flushPromises()
    expect(wrapper.find('h1').exists()).toBe(false)
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('Workspace')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)

    await router.push('/workspace?view=chats')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const slow = router.push('/_slow')
    await flushPromises()
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(250)
    expect(wrapper.find('[role="status"]').exists()).toBe(true)
    expect(wrapper.get('h1').text()).toBe('Workspace')
    finishRoute({ template: '<h1>Ready</h1>' })
    await slow
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('Ready')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)

    let failRoute
    router.addRoute({
      path: '/_broken',
      component: () =>
        new Promise((_, reject) => {
          failRoute = reject
        })
    })
    const broken = router.push('/_broken').catch(() => {})
    await flushPromises()
    await router.push('/_slow')
    failRoute(new Error('chunk unavailable'))
    await broken
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  } finally {
    vi.useRealTimers()
    wrapper.unmount()
    localStorage.clear()
  }
})

function startStoredSession() {
  localStorage.setItem('access_token', 'stored')
  setActivePinia(createPinia())
  authApi.getProfile.mockReset()
}

afterEach(() => localStorage.clear())

it('lets guests open a recovery link without waiting for stored-session verification', async () => {
  startStoredSession()
  authApi.getProfile.mockRejectedValue(new Error('timeout'))

  await router.push('/reset-password/uid/link-token')

  expect(router.currentRoute.value.name).toBe('PasswordReset')
  expect(authApi.getProfile).not.toHaveBeenCalled()
})

it('resumes the requested desktop authorization when login restores a valid session', async () => {
  startStoredSession()
  authApi.getProfile.mockResolvedValue({ data: { data: { id: 1 } } })
  const next = '/auth/desktop/authorize?state=desktop'

  await router.push({ path: '/login', query: { next } })

  expect(router.currentRoute.value.fullPath).toBe(next)
})

it.each(['/login', '/\t/outside.invalid'])(
  'does not follow an invalid automatic sign-in destination %j',
  async (next) => {
    startStoredSession()
    authApi.getProfile.mockResolvedValue({ data: { data: { id: 1 } } })
    await router.push({ path: '/login', query: { next } })
    expect(router.currentRoute.value.fullPath).toBe('/workspace')
  }
)

it('redirects a signed-out request to login without loading a profile', async () => {
  setActivePinia(createPinia())
  authApi.getProfile.mockReset()
  const next = '/auth/desktop/authorize?state=signed-out'
  await router.push(next)
  expect(router.currentRoute.value.path).toBe('/login')
  expect(router.currentRoute.value.query.next).toBe(next)
  expect(authApi.getProfile).not.toHaveBeenCalled()
})

it('does not redirect an old login attempt after a newer navigation', async () => {
  startStoredSession()
  let finishProfile
  authApi.getProfile.mockReturnValue(
    new Promise((resolve) => {
      finishProfile = resolve
    })
  )
  const login = router.push({ path: '/login', query: { next: '/workspace' } })
  await flushPromises()
  router.addRoute({
    path: '/_public',
    component: { template: '<h1>Public</h1>' }
  })
  await router.push('/_public')
  finishProfile({ data: { data: { id: 1 } } })
  await login

  expect(router.currentRoute.value.path).toBe('/_public')
})
