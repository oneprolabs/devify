<template>
  <div class="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
    <slot name="heading" />
    <div v-if="context?.origin" class="flex flex-wrap items-center gap-3">
      <div class="flex items-center gap-2 text-xs">
        <span>{{ t('agentAccess.validity') }}</span>
        <FilterSelect
          v-model="days"
          :label="validityLabel(days)"
          :accessible-label="t('agentAccess.validity')"
          :options="validityOptions"
          :disabled="busy"
          match-trigger-width
          size="sm"
        />
      </div>
      <BaseButton
        size="sm"
        data-testid="generate-install-prompt"
        :loading="generatingPrompt"
        :disabled="busy && !generatingPrompt"
        @click="generateInstallPrompt"
      >
        {{
          t(
            renewing
              ? 'agentAccess.copyRenewalPrompt'
              : 'agentAccess.generateInstallPrompt'
          )
        }}
      </BaseButton>
      <BaseButton
        v-if="renewing"
        variant="secondary"
        size="sm"
        :disabled="busy"
        @click="$emit('cancel-renewal')"
      >
        {{ t('common.cancel') }}
      </BaseButton>
    </div>
  </div>
  <slot name="status" />
  <div
    v-if="installPrompt"
    class="mx-4 mb-3 rounded-lg border border-line bg-panel p-3 text-xs text-ink-2"
  >
    <h4 class="font-medium text-ink">
      {{ t('agentAccess.installPromptTitle') }}
    </h4>
    <pre class="mt-2 select-text whitespace-pre-wrap break-words">{{
      installPrompt
    }}</pre>
    <p v-if="promptCopyStatus" role="status" class="mt-2 text-ink-3">
      {{ t('agentAccess.' + promptCopyStatus) }}
    </p>
  </div>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import FilterSelect from '@/components/ui/FilterSelect.vue'
import { copyText } from './agentConnectionClipboard'

const props = defineProps({
  context: { type: Object, default: null },
  days: { type: Number, required: true },
  busy: { type: Boolean, default: false },
  renewing: Boolean,
  revokedId: { type: [String, Number], default: null },
  issueConnection: { type: Function, required: true }
})
const emit = defineEmits([
  'update:days',
  'update:busy',
  'issued',
  'error',
  'cancel-renewal'
])
const { t, locale } = useI18n()
const days = computed({
  get: () => props.days,
  set: (value) => emit('update:days', value)
})
const validityLabel = (value) =>
  value
    ? t('agentAccess.validDays', { count: value })
    : t('agentAccess.neverExpires')
const validityOptions = computed(() =>
  [7, 30, 90, 0].map((value) => ({ value, label: validityLabel(value) }))
)
const installPrompt = ref('')
const promptCopyStatus = ref('')
const generatingPrompt = ref(false)
let promptGrantId
let active = true

function clearPrompt() {
  installPrompt.value = ''
  promptCopyStatus.value = ''
  promptGrantId = null
}
watch(
  [() => props.context?.spaceId, () => props.context?.origin, days, locale],
  clearPrompt
)
watch(
  () => props.revokedId,
  (id) => {
    if (id === promptGrantId) clearPrompt()
  }
)
onUnmounted(() => {
  active = false
  clearPrompt()
  if (generatingPrompt.value) emit('update:busy', false)
})

async function generateInstallPrompt() {
  if (!props.context?.origin || props.busy || generatingPrompt.value) return
  clearPrompt()
  emit('error', '')
  generatingPrompt.value = true
  emit('update:busy', true)

  const { spaceId, origin, customOrigin } = props.context
  const selectedDays = days.value
  const isCurrent = () =>
    active &&
    props.context?.spaceId === spaceId &&
    props.context?.origin === origin &&
    days.value === selectedDays

  const pendingPrompt = props.issueConnection(false).then((connection) => {
    if (!isCurrent() || !connection.code || !connection.code_expires_at)
      throw new Error('Missing an active one-time connection code')
    promptGrantId = connection.id
    installPrompt.value = [
      t(
        props.renewing
          ? 'agentAccess.renewPromptIntro'
          : 'agentAccess.installPromptIntro'
      ),
      '',
      t(
        props.renewing
          ? 'agentAccess.renewPromptPlan'
          : 'agentAccess.installPromptPlan'
      ),
      t('agentAccess.installPromptGuide', {
        packageName: '@oneprolabs/aimychats-cloud'
      }),
      ...(customOrigin
        ? [t('agentAccess.installPromptOrigin', { origin })]
        : []),
      t('agentAccess.installPromptCode', { code: connection.code }),
      t('agentAccess.installPromptCodeExpiry', {
        expiration: new Date(connection.code_expires_at).toLocaleString(
          locale.value
        )
      }),
      t('agentAccess.installPromptVerify')
    ].join('\n')
    return installPrompt.value
  })

  try {
    await copyText(pendingPrompt)
    if (isCurrent()) promptCopyStatus.value = 'installPromptCopied'
  } catch {
    const text = await pendingPrompt.catch(() => '')
    if (isCurrent()) {
      if (text) promptCopyStatus.value = 'installPromptCopyFailed'
      else emit('error', t('agentAccess.generateError'))
    }
  } finally {
    if (active) {
      generatingPrompt.value = false
      emit('update:busy', false)
    }
    if (isCurrent() && installPrompt.value) emit('issued')
  }
}
</script>
