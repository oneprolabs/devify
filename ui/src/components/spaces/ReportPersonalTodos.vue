<template>
  <section class="ws-sect" aria-label="我的待办">
    <h3 class="ws-sectt">我的待办</h3>
    <p class="ws-note">报告引用事件的个人状态，按查看时的进展显示。</p>
    <div class="ws-listcard">
      <div v-for="todo in todos" :key="todo.id" class="ws-li">
        <div class="ws-li-main">
          <span class="ws-li-title">
            {{ todo.title }} · {{ statusLabel[todo.viewer_todo_status] }}
          </span>
          <ul v-if="todo.viewer_actions?.length" class="list-disc pl-4">
            <li
              v-for="action in todo.viewer_actions"
              :key="action.reference"
              class="ws-li-sub"
            >
              {{ action.kind === 'follow_up' ? '跟进：' : ''
              }}{{ action.action }}
            </li>
          </ul>
        </div>
        <button
          type="button"
          class="ws-li-action"
          @click="
            $emit('open-citation', {
              kind: 'event',
              id: todo.id,
              title: todo.title
            })
          "
        >
          查看事件 →
        </button>
      </div>
    </div>
  </section>
</template>

<script setup>
defineProps({ todos: { type: Array, required: true } })
defineEmits(['open-citation'])

const statusLabel = {
  unfinished: '未完成',
  done: '已完成',
  unknown: '待确认'
}
</script>
