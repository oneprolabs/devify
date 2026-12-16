<template>
  <div class="ws-sect" :aria-busy="pending">
    <p v-if="error" class="ws-alert" role="alert">{{ error }}</p>
    <section
      v-for="group in groups"
      :key="group.label"
      class="ws-sect"
      :aria-label="group.label"
    >
      <h3 class="ws-sectt">
        {{ group.label }}
        <span v-if="group.statusLabel" class="ws-tag">{{
          group.statusLabel
        }}</span>
      </h3>
      <ul v-if="group.actions?.length" class="ws-listcard">
        <li
          v-for="item in group.actions"
          :key="`${item.reference}:${item.evidence_message_id}`"
          class="ws-li"
        >
          <div class="ws-li-main">
            <span class="break-words">{{ item.action }}</span>
            <span class="ws-li-sub">
              {{ item.assignee ? `${item.assignee} · ` : '' }}
              {{ item.kind === 'follow_up' ? '跟进' : '待办' }} ·
              {{ item.status === 'done' ? '已完成' : '待处理' }}
            </span>
          </div>
          <button
            v-if="
              group.own &&
              event.can_update_personal_actions === true &&
              item.reference
            "
            type="button"
            class="ws-btn"
            :disabled="pending"
            :aria-label="`${operationLabels[operationFor(item)]}：${item.action}`"
            @click="
              emit('update', {
                reference: item.reference,
                operation: operationFor(item)
              })
            "
          >
            {{ operationLabels[operationFor(item)] }}
          </button>
        </li>
      </ul>
      <p v-else class="ws-li-sub">{{ group.empty }}</p>
    </section>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  event: { type: Object, required: true },
  statusLabel: { type: String, default: '' },
  pending: Boolean,
  error: { type: String, default: '' }
})
const emit = defineEmits(['update'])
const groups = computed(() => [
  {
    label: '我的待办',
    statusLabel: props.statusLabel,
    actions: props.event.viewer_actions,
    own: true,
    empty: '暂无待处理事项。'
  },
  ...(props.event.viewer_completed_actions?.length
    ? [
        {
          label: '我的已完成记录',
          actions: props.event.viewer_completed_actions,
          own: true
        }
      ]
    : []),
  {
    label: '其他参与者',
    actions: props.event.other_actions,
    empty: '暂无其他参与者的事项。'
  }
])
const operationLabels = {
  complete: '完成',
  end_follow_up: '结束跟进',
  reopen: '重新打开'
}
const operationFor = (item) =>
  item.status === 'done'
    ? 'reopen'
    : item.kind === 'follow_up'
      ? 'end_follow_up'
      : 'complete'
</script>
