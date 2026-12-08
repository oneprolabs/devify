<template>
  <section v-if="!otherSpace" class="ws-sect">
    <h2 class="ws-settings-heading">{{ t('agentAccess.title') }}</h2>
    <div ref="integrationCard" class="ws-listcard">
      <AgentInstallPrompt
        v-model:days="days"
        v-model:busy="issuing"
        :context="installContext"
        :revoked-id="revokedId"
        :renewing="Boolean(renewal)"
        :issue-connection="issuePrompt"
        @cancel-renewal="cancelRenewal"
        @issued="onPromptIssued"
        @error="error = $event"
      >
        <template #heading>
          <header class="min-w-0">
            <h3 class="text-sm font-medium text-ink">
              {{ t('agentAccess.skillName') }}
            </h3>
            <p class="mt-1 text-xs leading-relaxed text-ink-3">
              {{ t('agentAccess.description') }}
            </p>
          </header>
        </template>
        <template #status>
          <p v-if="loading" role="status" class="px-4 pb-3 text-xs text-ink-3">
            {{ t('common.loading') }}
          </p>
          <p v-if="renewal" role="status" class="px-4 pb-3 text-xs text-ink-2">
            {{ t('agentAccess.renewalInstructions') }}
          </p>
          <p v-if="error" role="alert" class="px-4 pb-3 text-sm">{{ error }}</p>
          <p
            v-if="details && !details.enabled"
            class="px-4 pb-3 text-xs text-ink-3"
          >
            {{ t('agentAccess.unavailable') }}
          </p>
          <p
            v-else-if="details && !details.personal_space"
            class="px-4 pb-3 text-xs text-ink-3"
          >
            {{ t('agentAccess.noPersonalSpace') }}
          </p>
        </template>
      </AgentInstallPrompt>
      <AgentManualConnection
        v-model:busy="issuing"
        :context="installContext"
        :days="days"
        :revoked-id="revokedId"
        :issue-connection="issueConnection"
        @issued="load"
        @error="error = $event"
      />
      <AgentAuthorizationList
        v-if="details?.enabled"
        :connections="connections"
        :can-renew="Boolean(installContext?.origin)"
        :busy="issuing"
        @renew="prepareRenewal"
        @refresh="load"
        @revoked="onRevoked"
        @error="error = $event"
      />
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { agentAccess } from '@/api/agentAccess'
import AgentAuthorizationList from './AgentAuthorizationList.vue'
import AgentInstallPrompt from './AgentInstallPrompt.vue'
import AgentManualConnection from './AgentManualConnection.vue'

const props = defineProps({
  spaceId: { type: [String, Number], required: true }
})

const { t } = useI18n()
const details = ref(null)
const loading = ref(true)
const error = ref('')
const days = ref(30)
const issuing = ref(false)
const revokedId = ref(null)
const integrationCard = ref(null)
const renewingConnection = ref(null)
const defaultScopes = ['todos:read', 'reports:read', 'events:read']

const otherSpace = computed(
  () =>
    details.value?.personal_space &&
    String(details.value.personal_space.id) !== String(props.spaceId)
)
const installContext = computed(() => {
  if (
    !details.value?.enabled ||
    !details.value.personal_space ||
    otherSpace.value
  )
    return null
  let origin = ''
  try {
    origin = new URL(details.value.mcp_url).origin
  } catch {
    // Keep manual credential generation available when the URL is unavailable.
  }
  return {
    spaceId: details.value.personal_space.id,
    origin,
    customOrigin: origin !== 'https://app.aimychats.com'
  }
})
const connections = computed(() => [
  ...(details.value?.connections ?? []),
  ...(details.value?.grant ? [{ state: 'oauth', ...details.value.grant }] : [])
])

const renewal = computed(() => {
  const selected = renewingConnection.value
  if (
    !selected ||
    String(selected.spaceId) !== String(installContext.value?.spaceId)
  )
    return null
  return selected
})

function prepareRenewal(connection) {
  if (issuing.value || !installContext.value?.origin) return
  renewingConnection.value = {
    scopes: connection.scopes,
    previousDays: renewal.value?.previousDays ?? days.value,
    spaceId: installContext.value.spaceId
  }
  days.value = connection.days ?? 30
  integrationCard.value?.scrollIntoView?.({ block: 'start' })
}

function cancelRenewal() {
  if (renewal.value) days.value = renewal.value.previousDays
  renewingConnection.value = null
}

function issuePrompt(directToken) {
  const scopes = renewal.value?.scopes.filter((scope) =>
    defaultScopes.includes(scope)
  )
  return issueConnection(directToken, scopes)
}

function onPromptIssued() {
  renewingConnection.value = null
  return load()
}

async function load() {
  error.value = ''
  try {
    details.value = await agentAccess.integration()
  } catch {
    error.value = t('agentAccess.loadError')
  } finally {
    loading.value = false
  }
}

function issueConnection(directToken, scopes = defaultScopes) {
  return agentAccess.issue({
    space_id: installContext.value.spaceId,
    scopes,
    days: days.value,
    client: 'native',
    direct_token: directToken
  })
}

function onRevoked(id) {
  revokedId.value = id
  return load()
}

onMounted(load)
</script>
