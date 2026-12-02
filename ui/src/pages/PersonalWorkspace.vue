<template>
  <AppLayout>
    <div v-if="error" role="alert" class="space-y-3 text-sm text-ink-2">
      <p>{{ t('spaces.personalWorkspaceError') }}</p>
      <button type="button" class="text-accent" @click="openWorkspace">
        {{ t('common.refresh') }}
      </button>
    </div>
    <p v-else aria-busy="true" class="text-sm text-ink-3">
      {{ t('common.loading') }}
    </p>
  </AppLayout>
</template>
<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import AppLayout from '@/components/layout/AppLayout.vue'
import { spacesApi } from '@/api/spaces'
const router = useRouter()
const route = useRoute()
let requestId = 0
const { t } = useI18n()
const error = ref(false)
async function openWorkspace() {
  const current = ++requestId
  const from = router.currentRoute.value
  const view = route.query.view === 'chats' ? 'chats' : 'overview'
  error.value = false
  try {
    const response = await spacesApi.getSpaces()
    const data = response.data.data || response.data
    const personal = (Array.isArray(data) ? data : data.list || []).find(
      (space) => space.kind === 'personal' && space.is_personal_owner
    )
    if (current !== requestId || router.currentRoute.value !== from) return
    if (!personal) throw new Error('No personal space')
    const destination = `/spaces/${personal.id}/${view}`
    if (view === 'chats') {
      await router.replace(destination)
      return
    }

    // Carry the space only on this successful navigation.
    const removeHook = router.afterEach((to, previous, failure) => {
      if (!failure && previous === from && to.fullPath === destination) {
        to.meta.workspaceSpace = personal
      }
    })
    try {
      await router.replace(destination)
    } finally {
      removeHook()
    }
  } catch {
    if (current === requestId) error.value = true
  }
}
watch(() => route.query.view, openWorkspace, { immediate: true })
onBeforeUnmount(() => {
  requestId += 1
})
</script>
