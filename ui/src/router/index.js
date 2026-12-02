import {
  createRouter,
  createWebHistory,
  isNavigationFailure,
  NavigationFailureType
} from 'vue-router'
import { ref } from 'vue'
import { useUserStore } from '@/store/user'
import { safeReturnPath } from '@/utils/authRedirect'
import { adminRoutes } from '@/admin'

const routes = [
  {
    path: '/',
    redirect: '/workspace'
  },
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/pages/Auth.vue'),
    meta: { requiresGuest: true }
  },
  {
    path: '/auth/desktop/authorize',
    name: 'DesktopAuthorize',
    component: () => import('@/pages/DesktopAuthorize.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/auth/agent/authorize',
    name: 'AgentAuthorize',
    component: () => import('@/pages/AgentAuthorize.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/register',
    name: 'Register',
    component: () => import('@/pages/Auth.vue'),
    meta: { requiresGuest: true }
  },
  {
    path: '/register/complete/:token',
    name: 'RegisterComplete',
    component: () => import('@/pages/RegisterComplete.vue'),
    meta: { requiresGuest: true }
  },
  {
    path: '/reset-password/:uid/:token',
    name: 'PasswordReset',
    component: () => import('@/pages/PasswordReset.vue'),
    meta: { requiresGuest: true }
  },
  {
    path: '/auth/oauth/callback',
    name: 'OAuthCallback',
    component: () => import('@/pages/OAuthCallback.vue')
  },
  {
    path: '/auth/google/callback',
    redirect: '/auth/oauth/callback'
  },
  {
    path: '/auth/wechat/callback',
    redirect: '/auth/oauth/callback'
  },
  {
    path: '/google/complete-setup',
    name: 'GoogleCompleteSetup',
    component: () => import('@/pages/GoogleCompleteSetup.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/workspace',
    name: 'PersonalWorkspace',
    component: () => import('@/pages/PersonalWorkspace.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/chats',
    name: 'Chats',
    component: () => import('@/pages/Dashboard.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces',
    name: 'Spaces',
    component: () => import('@/pages/Spaces.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces/:spaceId/overview',
    name: 'SpaceOverview',
    component: () => import('@/pages/PersonalOverview.vue'),
    props: (route) => ({
      spaceId: route.params.spaceId,
      workspaceSpace: route.meta.workspaceSpace
    }),
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces/:spaceId/chats',
    name: 'SpaceChats',
    component: () => import('@/pages/SpaceChats.vue'),
    props: true,
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces/:spaceId/analysis',
    name: 'SpaceAnalysis',
    component: () => import('@/pages/SpaceAnalysis.vue'),
    props: true,
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces/:spaceId/topics',
    name: 'SpaceTopics',
    component: () => import('@/pages/SpaceTopics.vue'),
    props: true,
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces/:spaceId/apps',
    name: 'SpaceAppCenter',
    component: () => import('@/pages/AppCenter.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces/:spaceId/operations',
    name: 'SpaceOperations',
    component: () => import('@/pages/SpaceOperations.vue'),
    props: true,
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces/:spaceId/settings',
    name: 'SpaceSettings',
    component: () => import('@/pages/SpaceSettings.vue'),
    props: true,
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces/invitations',
    name: 'SpaceInvitations',
    component: () => import('@/pages/SpaceInvitations.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/spaces/admin',
    name: 'SpaceAdmin',
    component: () => import('@/pages/SpaceAdmin.vue'),
    meta: { requiresAuth: true, requiresAdmin: true }
  },
  {
    path: '/dashboard',
    redirect: '/chats'
  },
  {
    path: '/conversations',
    redirect: '/chats'
  },
  {
    // The same screen as /chats: wide viewports show the list with the
    // drawer open, narrow ones the conversation alone. The page decides,
    // so resizing across the threshold does not strand the reader.
    path: '/chats/:id',
    name: 'ChatDetail',
    component: () => import('@/pages/Dashboard.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/conversations/:id',
    redirect: (to) => `/chats/${to.params.id}`
  },
  {
    path: '/threadlines/:id',
    redirect: (to) => `/chats/${to.params.id}`
  },
  {
    path: '/settings',
    name: 'Settings',
    component: () => import('@/pages/Settings.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/apps',
    name: 'AppCenter',
    component: () => import('@/pages/AppCenter.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/apps/relay',
    name: 'RelayApp',
    component: () => import('@/pages/apps/Relay.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/apps/expense',
    name: 'ExpenseApp',
    component: () => import('@/pages/apps/Expense.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/todos',
    name: 'Todos',
    component: () => import('@/pages/TodosPage.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/billing',
    name: 'Billing',
    component: () => import('@/pages/Billing.vue'),
    meta: { requiresAuth: true }
  },
  ...adminRoutes,
  {
    path: '/chats/share/:token',
    name: 'ThreadlineShare',
    component: () => import('@/pages/ThreadlineShareView.vue')
  },
  {
    path: '/share/:token',
    redirect: (to) => `/chats/share/${to.params.token}`
  },
  {
    path: '/404',
    name: 'NotFound',
    component: () => import('@/pages/NotFound.vue')
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'CatchAll',
    component: () => import('@/pages/NotFound.vue')
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

export const navigationLoading = ref(false)
export const failedNavigation = ref(null)
let pendingRoute
let loadingTimer

router.beforeEach((to) => {
  failedNavigation.value = null
  pendingRoute = to
  clearTimeout(loadingTimer)
  loadingTimer = setTimeout(() => {
    navigationLoading.value = true
  }, 200)
})

function finishNavigation(to) {
  if (pendingRoute !== to) return false
  clearTimeout(loadingTimer)
  navigationLoading.value = false
  pendingRoute = null
  return true
}

router.afterEach((to, _from, failure) => {
  if (isNavigationFailure(failure, NavigationFailureType.duplicated)) {
    if (pendingRoute) finishNavigation(pendingRoute)
    failedNavigation.value = null
  } else {
    finishNavigation(to)
  }
})
router.onError((error, to) => {
  if (finishNavigation(to)) {
    failedNavigation.value = to.fullPath
    console.error('Navigation failed:', error?.message)
  }
})

router.beforeEach(async (to) => {
  const userStore = useUserStore()
  const protectedRoute = to.meta.requiresAuth || to.meta.requiresAdmin
  const guestRoute =
    to.meta.requiresGuest && !(to.path === '/login' && to.query.forgot === '1')
  const signIn = guestRoute && to.path === '/login'

  if (!userStore.isAuthenticated && (protectedRoute || signIn)) {
    try {
      await userStore.checkAuth()
    } catch {
      if (pendingRoute !== to) return false
      if (protectedRoute) {
        failedNavigation.value = to.fullPath
        return false
      }
    }
    if (pendingRoute !== to) return false
  }

  if (protectedRoute && !userStore.isAuthenticated) {
    return { path: '/login', query: { next: to.fullPath } }
  }
  if (to.meta.requiresAdmin && !userStore.isAdmin) return '/dashboard'
  if (guestRoute && userStore.isAuthenticated) {
    const next = signIn && safeReturnPath(to.query.next)
    if (next && router.resolve(next).meta.requiresAuth) return next
    return '/workspace'
  }
})

export default router
