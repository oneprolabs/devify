// @vitest-environment happy-dom
import { beforeEach, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { authApi } from '@/api/auth'
import { settingsApi } from '@/api/settings'
import { useUserStore } from './user'
import { usePreferencesStore } from './preferences'

vi.mock('@/api/auth', () => ({
  authApi: { getProfile: vi.fn(), logout: vi.fn() }
}))
vi.mock('@/api/settings', () => ({ settingsApi: { getPreferences: vi.fn() } }))

const profile = { data: { data: { id: 1, is_staff: true } } }

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  localStorage.setItem('access_token', 'access')
  localStorage.setItem('refresh_token', 'refresh')
  setActivePinia(createPinia())
  authApi.getProfile.mockResolvedValue(profile)
  settingsApi.getPreferences.mockResolvedValue({})
})

it('checks the current profile once without waiting for preferences', async () => {
  settingsApi.getPreferences.mockReturnValue(new Promise(() => {}))
  const users = useUserStore()
  const results = []
  void users.checkAuth().then((ok) => results.push(ok))
  void users.checkAuth().then((ok) => results.push(ok))
  await flushPromises()

  expect(authApi.getProfile).toHaveBeenCalledOnce()
  expect(results).toEqual([true, true])
  expect(users.isAdmin).toBe(true)
})

it('preserves the session on an auth timeout and can retry', async () => {
  const timeout = Object.assign(new Error('timeout'), { code: 'ECONNABORTED' })
  authApi.getProfile.mockRejectedValueOnce(timeout)
  const users = useUserStore()

  await expect(users.checkAuth()).rejects.toBe(timeout)
  expect(localStorage.getItem('access_token')).toBe('access')
  expect(users.isAuthenticated).toBe(false)
  await expect(users.checkAuth()).resolves.toBe(true)
})

it('clears the invalid session when the server rejects its credentials', async () => {
  authApi.getProfile.mockRejectedValueOnce({ response: { status: 401 } })
  const users = useUserStore()

  await expect(users.checkAuth()).resolves.toBe(false)
  expect(localStorage.getItem('access_token')).toBeNull()
  expect(localStorage.getItem('refresh_token')).toBeNull()
})

it('does not restore an old profile after logout', async () => {
  let finishProfile
  authApi.getProfile.mockReturnValue(
    new Promise((resolve) => {
      finishProfile = resolve
    })
  )
  const users = useUserStore()
  const check = users.checkAuth()
  await users.logout()
  finishProfile(profile)

  await expect(check).resolves.toBe(false)
  expect(users.userInfo).toBeNull()
  expect(settingsApi.getPreferences).not.toHaveBeenCalled()
})

it('does not apply old background preferences after switching accounts', async () => {
  let finishPreferences
  settingsApi.getPreferences.mockReturnValueOnce(
    new Promise((resolve) => {
      finishPreferences = resolve
    })
  )
  const users = useUserStore()
  const check = users.checkAuth()
  await flushPromises()
  await users.logout()
  users.setToken('other-access', 'other-refresh')
  users.setUser({ id: 2 })
  finishPreferences({ scene: 'previous-account' })
  await check
  await flushPromises()

  expect(usePreferencesStore().isLoaded).toBe(false)
  expect(localStorage.getItem('userScene')).toBeNull()
})
