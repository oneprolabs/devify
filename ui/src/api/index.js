import axios from 'axios'
import apiConfig from '@/config/api'

function getCookie(name) {
  const value = `; ${document.cookie}`
  const parts = value.split(`; ${name}=`)
  if (parts.length === 2) return parts.pop().split(';').shift()
  return null
}

const api = axios.create({
  baseURL: apiConfig.apiBaseUrl,
  timeout: 10000,
  headers: {
    'Content-Type': 'application/json'
  },
  withCredentials: true
})

let refreshRequest
let sessionCredential
let sessionId = 0

export function authSessionKey() {
  const access = localStorage.getItem('access_token')
  const credential = access && (localStorage.getItem('refresh_token') || access)
  if (credential !== sessionCredential) {
    sessionCredential = credential
    sessionId += 1
  }
  return credential ? sessionId : null
}

const pendingReads = new Map()

// Share only identical, in-flight reads within the same signed-in session.
export function getShared(url, params) {
  const session = authSessionKey()
  if (session === null) return api.get(url, { params })

  const key = `${session}:${api.getUri({ url, params })}`
  const pending = pendingReads.get(key)
  if (pending) return pending

  const request = api
    .get(url, { params, _authSession: session })
    .then((response) => {
      if (session !== authSessionKey()) {
        throw new axios.CanceledError('Session changed')
      }
      return response
    })
    .finally(() => pendingReads.delete(key))
  pendingReads.set(key, request)
  return request
}

function isAuthEndpoint(url = '') {
  return (
    url.includes('/v1/auth/login') ||
    url.includes('/v1/auth/logout') ||
    url.includes('/v1/auth/token/refresh') ||
    url.includes('/v1/auth/registration') ||
    url.includes('/v1/auth/register/') ||
    url.includes('/v1/auth/oauth/')
  )
}

function extractResponseData(response) {
  const body = response?.data
  if (body && typeof body === 'object' && 'data' in body) {
    return body.data
  }
  return body
}

// Pages that must not be remembered as a return destination, either because
// they are the login flow itself or because their URL carries credentials.
const AUTH_FLOW_PATHS = [
  '/login',
  '/register',
  '/reset-password',
  '/auth/oauth/'
]

// Build the login URL for a page that needs a signed-in user. Keeping the
// current location in `next` lets password and Google sign-in return here,
// which the desktop client relies on for its authorize link.
export function loginRedirectUrl({ pathname, search }) {
  if (AUTH_FLOW_PATHS.some((prefix) => pathname.startsWith(prefix))) {
    return ''
  }
  const next = encodeURIComponent(`${pathname}${search}`)
  return `/login?next=${next}`
}

function redirectToLogin() {
  const url = loginRedirectUrl(window.location)
  if (url) {
    window.location.href = url
  }
}

function rejectSession() {
  localStorage.removeItem('access_token')
  localStorage.removeItem('refresh_token')
  redirectToLogin()
}

api.interceptors.request.use(
  (config) => {
    const session = authSessionKey()
    if (config._authSession !== undefined && config._authSession !== session) {
      throw new axios.CanceledError('Session changed')
    }
    config._authSession = session
    const token = localStorage.getItem('access_token')
    if (token && config.url !== '/v1/auth/login') {
      config.headers.Authorization = `Bearer ${token}`
    }

    const csrfToken = getCookie('csrftoken')
    if (csrfToken) {
      config.headers['X-CSRFToken'] = csrfToken
    }

    return config
  },
  (error) => {
    return Promise.reject(error)
  }
)

// Response interceptor
api.interceptors.response.use(
  (response) => {
    return response
  },
  async (error) => {
    const originalRequest = error.config

    if (!originalRequest || !error.response) {
      return Promise.reject(error)
    }

    if (isAuthEndpoint(originalRequest.url)) {
      return Promise.reject(error)
    }

    if (error.response?.status === 401 && !originalRequest._retry) {
      const session = originalRequest._authSession
      if (session !== authSessionKey()) {
        throw new axios.CanceledError('Session changed')
      }
      originalRequest._retry = true

      const accessToken = localStorage.getItem('access_token')
      // Another request may already have refreshed this session.
      if (
        accessToken &&
        originalRequest.headers.Authorization !== `Bearer ${accessToken}`
      ) {
        return api(originalRequest)
      }

      const refreshToken = localStorage.getItem('refresh_token')
      if (refreshToken) {
        try {
          if (refreshRequest?.token !== refreshToken) {
            const promise = api
              .post('/v1/auth/token/refresh', {
                refresh: refreshToken
              })
              .then(extractResponseData)
              .finally(() => {
                if (refreshRequest?.promise === promise) refreshRequest = null
              })
            refreshRequest = { token: refreshToken, promise }
          }

          const refreshResponse = await refreshRequest.promise
          if (session !== authSessionKey()) {
            throw new axios.CanceledError('Session changed')
          }
          const newAccessToken = refreshResponse?.access

          if (!newAccessToken) {
            throw new Error('Refresh token response did not include access')
          }

          localStorage.setItem('access_token', newAccessToken)

          return api(originalRequest)
        } catch (refreshError) {
          const status = refreshError.response?.status
          if (
            session === authSessionKey() &&
            (status === 400 || status === 401)
          ) {
            rejectSession()
          }
          return Promise.reject(refreshError)
        }
      } else {
        rejectSession()
        return Promise.reject(error)
      }
    }

    return Promise.reject(error)
  }
)

export default api
