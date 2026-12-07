<template>
  <details v-if="context" class="border-t border-line">
    <summary class="cursor-pointer px-4 py-2 text-xs text-ink-2">
      {{ t('agentAccess.manualConnection') }}
    </summary>
    <form
      class="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 pb-3"
      @submit.prevent="copyAccessToken"
    >
      <BaseButton
        type="submit"
        size="sm"
        :loading="generating"
        :disabled="busy && !generating"
      >
        {{ t(copied ? 'agentAccess.copied' : 'agentAccess.copy') }}
      </BaseButton>
    </form>
    <p v-if="!copyFailed" class="px-4 pb-3 text-xs text-ink-3" role="status">
      {{ t(copied ? 'agentAccess.pasteHelp' : 'agentAccess.installHelp') }}
    </p>
    <div
      v-if="issued"
      class="mx-4 mb-3 space-y-2 rounded-lg border border-line bg-panel p-3 text-xs text-ink-2"
    >
      <p>{{ t('agentAccess.terminalInstructions') }}</p>
      <code v-if="installCommand" class="block select-all break-all text-ink">{{
        installCommand + ' --direct'
      }}</code>
      <p>
        {{ t('agentAccess.credentialExpiry') }}
        {{
          issued.expires_at
            ? date(issued.expires_at)
            : t('agentAccess.neverExpires')
        }}
      </p>
      <label v-if="copyFailed" class="block">
        <span role="alert">{{ t('agentAccess.copyError') }}</span>
        <input
          readonly
          type="password"
          :value="issued.access_token"
          class="mt-1 block w-full rounded-md border border-line bg-panel px-3 py-2 text-ink"
          @focus="$event.target.select()"
        />
      </label>
    </div>
  </details>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import { copyText } from './agentConnectionClipboard'

const props = defineProps({
  context: { type: Object, default: null },
  days: { type: Number, required: true },
  busy: { type: Boolean, default: false },
  revokedId: { type: [String, Number], default: null },
  issueConnection: { type: Function, required: true }
})
const emit = defineEmits(['update:busy', 'issued', 'error'])
const { t, locale } = useI18n()
const issued = ref(null)
const generating = ref(false)
const copied = ref(false)
const copyFailed = ref(false)
let active = true
const date = (value) => new Date(value).toLocaleString(locale.value)
const installCommand = computed(() => {
  if (!props.context?.origin) return ''
  const command = "npx '@oneprolabs/aimychats-cloud@^0.1.1' install"
  return props.context.customOrigin
    ? `${command} --url ${props.context.origin}`
    : command
})

function clearCredential() {
  issued.value = null
  copied.value = false
  copyFailed.value = false
}

watch(
  [() => props.days, () => props.context?.spaceId, () => props.context?.origin],
  clearCredential
)
watch(
  () => props.revokedId,
  (id) => {
    if (issued.value?.id === id) clearCredential()
  }
)
onUnmounted(() => {
  active = false
  clearCredential()
  if (generating.value) emit('update:busy', false)
})

async function copyAccessToken() {
  if (!props.context || props.busy || generating.value) return

  const reusable =
    issued.value &&
    (!issued.value.expires_at ||
      Date.parse(issued.value.expires_at) > Date.now())
  if (!reusable) clearCredential()
  copied.value = false
  copyFailed.value = false
  generating.value = true
  emit('update:busy', true)
  emit('error', '')
  const { spaceId, origin } = props.context
  const days = props.days
  const isCurrent = () =>
    active &&
    props.context?.spaceId === spaceId &&
    props.context?.origin === origin &&
    props.days === days

  const pendingToken = reusable
    ? Promise.resolve(issued.value.access_token)
    : props.issueConnection(true).then((connection) => {
        if (!isCurrent() || !connection.access_token)
          throw new Error('Missing an active access token')
        issued.value = connection
        return connection.access_token
      })

  try {
    await copyText(pendingToken)
    if (isCurrent() && issued.value) copied.value = true
  } catch {
    const text = await pendingToken.catch(() => '')
    if (isCurrent()) {
      if (text) copyFailed.value = Boolean(issued.value)
      else emit('error', t('agentAccess.generateError'))
    }
  } finally {
    if (active) {
      generating.value = false
      emit('update:busy', false)
    }
    if (isCurrent() && !reusable && issued.value) emit('issued')
  }
}
</script>
