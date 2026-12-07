<template>
  <section class="border-t border-line">
    <div class="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
      <h3 v-if="connections.length">
        <button
          type="button"
          class="flex flex-wrap items-center gap-x-2 gap-y-1 rounded text-sm font-medium text-ink hover:text-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
          :aria-expanded="connectionsExpanded"
          aria-controls="agent-access-connections"
          @click="connectionsExpanded = !connectionsExpanded"
        >
          <span
            class="inline-block transition-transform motion-reduce:transition-none"
            :class="{ '-rotate-90': !connectionsExpanded }"
            aria-hidden="true"
            >▾</span
          >
          {{ t('agentAccess.manage') }}
          <span class="text-xs font-normal text-ink-3">
            {{ t('agentAccess.connectionCount', connections.length) }}
          </span>
        </button>
      </h3>
      <div v-else class="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 class="text-sm font-medium text-ink">
          {{ t('agentAccess.manage') }}
        </h3>
        <p class="text-xs text-ink-3">
          {{ t('agentAccess.noGrant') }}
        </p>
      </div>
      <BaseButton variant="secondary" size="sm" @click="$emit('refresh')">
        {{ t('agentAccess.refreshConnections') }}
      </BaseButton>
    </div>
    <div
      v-if="connections.length"
      v-show="connectionsExpanded"
      id="agent-access-connections"
    >
      <article
        v-for="connection in connections"
        :key="connection.id"
        class="mx-4 mb-3 space-y-2 rounded-lg border border-line p-3 text-xs text-ink-2"
      >
        <p class="text-sm font-medium text-ink">
          {{ connection.client_name }} ·
          {{ t(`agentAccess.connectionStates.${connection.state}`) }}
        </p>
        <p>
          {{ t('agentAccess.spaces') }}:
          {{ connection.spaces.map((space) => space.name).join(', ') || '—' }}
        </p>
        <p>
          {{ t('agentAccess.permissions') }}:
          {{
            connection.scopes
              .map((scope) => t(`agentAccess.scopes.${scope}`))
              .join(', ')
          }}
        </p>
        <p v-if="connection.expires_at || connection.state !== 'oauth'">
          {{ t('agentAccess.credentialExpiry') }}:
          {{
            connection.expires_at
              ? date(connection.expires_at)
              : t('agentAccess.neverExpires')
          }}
        </p>
        <BaseButton
          variant="secondary"
          size="sm"
          :disabled="revoking !== null"
          @click="revoke(connection.id)"
          >{{ t('agentAccess.revoke') }}</BaseButton
        >
      </article>
    </div>
  </section>
</template>

<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { agentAccess } from '@/api/agentAccess'
import BaseButton from '@/components/ui/BaseButton.vue'

defineProps({
  connections: { type: Array, required: true }
})
const emit = defineEmits(['refresh', 'revoked', 'error'])
const { t, locale } = useI18n()
const date = (value) => new Date(value).toLocaleString(locale.value)
const revoking = ref(null)
const connectionsExpanded = ref(false)

async function revoke(id) {
  if (revoking.value !== null) return
  revoking.value = id
  emit('error', '')
  try {
    await agentAccess.revoke(id)
    emit('revoked', id)
  } catch {
    emit('error', t('agentAccess.revokeError'))
  } finally {
    revoking.value = null
  }
}
</script>
