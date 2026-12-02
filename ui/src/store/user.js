import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { authApi } from '@/api/auth'
import { settingsApi } from '@/api/settings'
import { authSessionKey } from '@/api'
import { usePreferencesStore } from './preferences'

export const useUserStore = defineStore('user', () => {
  // State
  const user = ref(null)
  const token = ref(localStorage.getItem('access_token'))
  const loading = ref(false)
  const error = ref(null)
  let profileRequest

  // Getters
  const isAuthenticated = computed(() => !!token.value && !!user.value)
  const userInfo = computed(() => user.value)
  const isAdmin = computed(() => {
    const info = user.value
    return Boolean(info?.is_staff || info?.is_superuser)
  })

  // Helper function to load user preferences
  const loadUserPreferences = async () => {
    const session = authSessionKey()
    if (!session) return
    try {
      const preferencesStore = usePreferencesStore()
      const preferences = await settingsApi.getPreferences()

      // Note: preferences.timezone is no longer returned from backend
      // timezone is a frontend-only setting for UI display
      if (
        session === authSessionKey() &&
        (preferences.language || preferences.scene)
      ) {
        preferencesStore.loadFromBackend(preferences)
      }
    } catch (err) {
      console.error('Failed to load user preferences:', err)
    }
  }

  // Actions
  const login = async (credentials) => {
    loading.value = true
    error.value = null

    try {
      const response = await authApi.login(credentials)

      // Handle the actual response format from backend
      const data = response.data.data || response.data

      // Handle JWT response format
      setToken(data.access || data.token || data.access_token, data.refresh)
      user.value = data.user

      await loadUserPreferences()

      return data
    } catch (err) {
      error.value =
        err.response?.data?.detail ||
        err.response?.data?.message ||
        'Login failed'
      throw err
    } finally {
      loading.value = false
    }
  }

  const clearAuthState = () => {
    user.value = null
    token.value = null
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
  }

  const logout = async () => {
    try {
      // Call backend logout API to invalidate token
      await authApi.logout()
    } catch (error) {
      console.error('Logout API call failed:', error)
      // Continue with local cleanup even if API call fails
    } finally {
      clearAuthState()
    }
  }

  const fetchProfile = async () => {
    const session = authSessionKey()
    if (!session) {
      clearAuthState()
      return null
    }
    if (profileRequest?.session === session) return profileRequest.promise

    const promise = authApi
      .getProfile()
      .then((response) => {
        if (session !== authSessionKey()) return null

        const data = response.data.data || response.data
        token.value = localStorage.getItem('access_token')
        user.value = data
        void loadUserPreferences()
        return data
      })
      .catch((err) => {
        const currentSession = authSessionKey()
        if (!currentSession) {
          clearAuthState()
          return null
        }
        if (session !== currentSession) return null
        if (err.response?.status === 401) {
          clearAuthState()
          return null
        }
        throw err
      })
      .finally(() => {
        if (profileRequest?.promise === promise) profileRequest = null
      })
    profileRequest = { session, promise }
    return promise
  }

  const checkAuth = async () => Boolean(await fetchProfile())

  const checkAuthStatus = async () => {
    try {
      return await fetchProfile()
    } catch (err) {
      console.error('Check auth status failed:', err)
      return null
    }
  }

  const updateProfile = async (profileData) => {
    loading.value = true
    error.value = null

    try {
      const response = await authApi.updateProfile(profileData)
      // Handle the actual response format from backend
      const data = response.data.data || response.data
      user.value = data
      return data
    } catch (err) {
      error.value = err.response?.data?.message || 'Update failed'
      throw err
    } finally {
      loading.value = false
    }
  }

  const register = async (userData) => {
    loading.value = true
    error.value = null

    try {
      const response = await authApi.register(userData)
      const data = response.data.data || response.data

      if (data.access) {
        setToken(data.access, data.refresh)
        user.value = data.user
      } else if (data.key || data.token) {
        setToken(data.key || data.token)

        const profileResponse = await authApi.getProfile()
        user.value = profileResponse.data.data || profileResponse.data
      }

      return data
    } catch (err) {
      error.value =
        err.response?.data?.detail ||
        err.response?.data?.message ||
        'Registration failed'
      throw err
    } finally {
      loading.value = false
    }
  }

  const setUser = (userData) => {
    user.value = userData
  }

  const setToken = (tokenValue, refreshValue = null) => {
    if (!refreshValue && tokenValue !== localStorage.getItem('access_token')) {
      localStorage.removeItem('refresh_token')
    }
    token.value = tokenValue
    if (tokenValue) {
      localStorage.setItem('access_token', tokenValue)
    }
    if (refreshValue) {
      localStorage.setItem('refresh_token', refreshValue)
    }
  }

  return {
    // State
    user,
    token,
    loading,
    error,
    // Getters
    isAuthenticated,
    userInfo,
    isAdmin,
    // Actions
    login,
    logout,
    checkAuth,
    checkAuthStatus,
    updateProfile,
    register,
    setUser,
    setToken,
    // Helper functions
    loadUserPreferences
  }
})
