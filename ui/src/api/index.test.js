// @vitest-environment happy-dom
import { describe, it, expect, vi } from 'vitest'
import { AxiosError } from 'axios'
import { authApi } from './auth'
import { billingApi } from './billing'
import { relayApi } from './relay'
import { settingsApi } from './settings'
import api, { loginRedirectUrl } from './index'

describe('login redirect', () => {
  it('remembers the page that needed a signed-in user', () => {
    const url = loginRedirectUrl({
      pathname: '/auth/desktop/authorize',
      search: '?state=abc&redirect_uri=http%3A%2F%2F127.0.0.1%3A47832'
    })

    expect(url).toBe(
      '/login?next=%2Fauth%2Fdesktop%2Fauthorize%3Fstate%3Dabc%26redirect_uri%3Dhttp%253A%252F%252F127.0.0.1%253A47832'
    )
  })

  it('stays put on the login page instead of looping', () => {
    expect(loginRedirectUrl({ pathname: '/login', search: '' })).toBe('')
  })

  it('does not echo credential-bearing auth pages into the login URL', () => {
    expect(
      loginRedirectUrl({
        pathname: '/auth/oauth/callback',
        search: '?access_token=leaked'
      })
    ).toBe('')
  })
})

it('sends password login without the previous access token', async () => {
  const originalAdapter = api.defaults.adapter
  const adapter = vi.fn().mockResolvedValue({ status: 200 })
  api.defaults.adapter = adapter
  localStorage.setItem('access_token', 'expired')
  try {
    await authApi.login({ username: 'test-user', password: 'test-password' })
    expect(adapter.mock.calls[0][0].headers.has('Authorization')).toBe(false)
  } finally {
    api.defaults.adapter = originalAdapter
    localStorage.removeItem('access_token')
  }
})

it('keeps credentials when refreshing an expired session times out', async () => {
  const originalAdapter = api.defaults.adapter
  const timeout = new AxiosError('timeout', 'ECONNABORTED')
  localStorage.setItem('access_token', 'expired')
  localStorage.setItem('refresh_token', 'refresh')
  api.defaults.adapter = (config) => {
    if (config.url.endsWith('/token/refresh')) return Promise.reject(timeout)
    return Promise.reject(
      new AxiosError('expired', 'ERR_BAD_REQUEST', config, null, {
        status: 401
      })
    )
  }
  try {
    await expect(api.get('/v1/auth/user')).rejects.toBe(timeout)
    expect(localStorage.getItem('access_token')).toBe('expired')
    expect(localStorage.getItem('refresh_token')).toBe('refresh')
  } finally {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
  }
})

it('does not replay an expired-session request after changing accounts', async () => {
  const originalAdapter = api.defaults.adapter
  let finishRefresh
  let startRefresh
  const refreshing = new Promise((resolve) => {
    startRefresh = resolve
  })
  localStorage.setItem('access_token', 'account-a')
  localStorage.setItem('refresh_token', 'refresh-a')
  const adapter = vi.fn((config) => {
    if (config.url.endsWith('/token/refresh')) {
      return new Promise((resolve) => {
        finishRefresh = resolve
        startRefresh()
      })
    }
    return Promise.reject(
      new AxiosError('expired', 'ERR_BAD_REQUEST', config, null, {
        status: 401
      })
    )
  })
  api.defaults.adapter = adapter
  try {
    const profile = api.get('/v1/auth/user')
    await refreshing
    localStorage.setItem('access_token', 'account-b')
    localStorage.setItem('refresh_token', 'refresh-b')
    finishRefresh({ data: { access: 'renewed-account-a' } })
    await expect(profile).rejects.toMatchObject({ code: 'ERR_CANCELED' })
    expect(localStorage.getItem('access_token')).toBe('account-b')
    expect(adapter).toHaveBeenCalledTimes(2)
  } finally {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
  }
})

it('shares an in-flight settings list between background preferences and the settings page', async () => {
  const originalAdapter = api.defaults.adapter
  const list = [{ key: 'prompt_config', value: { language: 'zh-CN' } }]
  localStorage.setItem('access_token', 'access')
  const adapter = vi.fn().mockResolvedValue({ data: { data: { list } } })
  api.defaults.adapter = adapter
  try {
    const results = await Promise.all([
      settingsApi.getPreferences(),
      settingsApi.getSettingsList()
    ])
    expect(results).toEqual([{ language: 'zh-CN', scene: null }, list])
    expect(adapter).toHaveBeenCalledOnce()
    await settingsApi.getSettingsList()
    expect(adapter).toHaveBeenCalledTimes(2)
  } finally {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
  }
})

it('reuses a refreshed access token for a late 401 from the same session', async () => {
  const originalAdapter = api.defaults.adapter
  let rejectLate
  let startLate
  const waiting = new Promise((resolve) => {
    startLate = resolve
  })
  const refresh = vi.fn().mockResolvedValue({ data: { access: 'renewed' } })
  const rejected = (config) =>
    new AxiosError('expired', 'ERR_BAD_REQUEST', config, null, { status: 401 })
  localStorage.setItem('access_token', 'expired')
  localStorage.setItem('refresh_token', 'refresh')
  api.defaults.adapter = (config) => {
    if (config.url.endsWith('/token/refresh')) return refresh()
    if (config.headers.Authorization === 'Bearer renewed')
      return Promise.resolve({ data: 'ok' })
    if (config.url === '/late') {
      return new Promise((_, reject) => {
        rejectLate = () => reject(rejected(config))
        startLate()
      })
    }
    return Promise.reject(rejected(config))
  }
  try {
    const late = api.get('/late')
    await waiting
    await expect(api.get('/first')).resolves.toMatchObject({ data: 'ok' })
    rejectLate()
    await expect(late).resolves.toMatchObject({ data: 'ok' })
    expect(refresh).toHaveBeenCalledOnce()
  } finally {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
  }
})

it('coalesces matching sidebar reads only while pending and within the same account', async () => {
  const originalAdapter = api.defaults.adapter
  let releaseFirst
  const pendingFirst = new Promise((resolve) => {
    releaseFirst = resolve
  })
  const response = { data: { data: [] } }
  const adapter = vi.fn((config) =>
    config.headers.Authorization === 'Bearer first-account'
      ? pendingFirst
      : Promise.resolve(response)
  )
  api.defaults.adapter = adapter
  localStorage.setItem('access_token', 'first-account')
  try {
    const first = relayApi.getApps('space-1')
    const same = relayApi.getApps('space-1')
    const other = relayApi.getApps('space-2')
    const previous = Promise.allSettled([first, same, other])
    await vi.waitFor(() => expect(adapter).toHaveBeenCalledTimes(2))

    localStorage.setItem('access_token', 'second-account')
    await expect(relayApi.getApps('space-1')).resolves.toEqual([])
    releaseFirst(response)
    expect((await previous).every(({ status }) => status === 'rejected')).toBe(
      true
    )
    expect(adapter).toHaveBeenCalledTimes(3)

    await Promise.all([
      billingApi.getUserCredits(),
      billingApi.getUserCredits()
    ])
    await billingApi.getUserCredits()
    expect(adapter).toHaveBeenCalledTimes(5)
  } finally {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
  }
})
