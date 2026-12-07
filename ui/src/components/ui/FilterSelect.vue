<template>
  <div ref="root" class="relative">
    <button
      ref="trigger"
      type="button"
      class="flex items-center gap-1.5 rounded-md border border-line text-ink-2 transition-colors hover:border-ink-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:opacity-50"
      :class="[
        size === 'sm'
          ? 'h-[30px] bg-panel px-[11px] text-xs'
          : 'h-8 px-[11px] text-[calc(12.5px*var(--fs))]',
        block && 'w-full justify-between bg-panel text-left',
        invalid && 'border-bad'
      ]"
      :aria-label="
        accessibleLabel ? `${accessibleLabel} · ${label}` : undefined
      "
      :aria-expanded="open"
      :aria-invalid="invalid || undefined"
      :disabled="disabled"
      @click="toggleOpen"
      @keydown.down.prevent="focusOption"
      @keydown.esc="close"
    >
      <span v-if="matchTriggerWidth && !block" class="grid whitespace-nowrap">
        <span class="col-start-1 row-start-1">{{ label }}</span>
        <span
          v-for="option in options"
          :key="String(option.value)"
          aria-hidden="true"
          data-option-width
          class="invisible col-start-1 row-start-1"
          >{{ option.label }}</span
        >
      </span>
      <template v-else>{{ label }}</template>
      <svg
        class="h-3 w-3"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2.3"
        aria-hidden="true"
      >
        <path d="M6 9l6 6 6-6" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
    </button>

    <Teleport to="body">
      <div
        v-if="open"
        ref="menu"
        data-filter-select-menu
        @keydown.esc.stop="closeAndFocus"
        @keydown.up.prevent="moveFocus(-1)"
        @keydown.down.prevent="moveFocus(1)"
        class="fixed z-30 rounded-md border border-line bg-panel py-1 shadow-soft-md"
        :class="{ 'min-w-[150px]': !matchTriggerWidth && !block }"
        :style="menuStyle"
      >
        <button
          v-for="option in options"
          :key="String(option.value)"
          type="button"
          class="flex w-full items-center px-3 py-1.5 text-left transition-colors hover:bg-chip"
          :class="[
            option.value === modelValue ? 'text-accent' : 'text-ink-2',
            matchTriggerWidth && size === 'sm'
              ? 'text-xs'
              : 'text-[calc(12.5px*var(--fs))]'
          ]"
          @click="pick(option.value)"
        >
          {{ option.label }}
        </button>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  // Text on the closed control; it already carries the field name.
  label: { type: String, required: true },
  accessibleLabel: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
  matchTriggerWidth: { type: Boolean, default: false },
  block: { type: Boolean, default: false },
  invalid: { type: Boolean, default: false },
  options: { type: Array, required: true },
  // The canvas draws these at 32px in a page header and 30px on a filter
  // bar, where they sit on the panel rather than the bar's tint.
  size: { type: String, default: 'md' },
  modelValue: { type: [String, Number, null], default: null }
})

const emit = defineEmits(['update:modelValue'])

const root = ref(null)
const trigger = ref(null)
const menu = ref(null)
const open = ref(false)
const menuStyle = ref({})

const updateMenuPosition = () => {
  if (!trigger.value || typeof window === 'undefined') return

  const rect = trigger.value.getBoundingClientRect()
  const alignWidth = props.matchTriggerWidth || props.block
  menuStyle.value = {
    top: `${rect.bottom + 4}px`,
    right: `${Math.max(alignWidth ? 0 : 8, window.innerWidth - rect.right)}px`,
    width: alignWidth ? `${rect.width}px` : undefined
  }
}

const removePositionListeners = () => {
  if (typeof window === 'undefined') return
  window.removeEventListener('resize', updateMenuPosition)
  window.removeEventListener('scroll', updateMenuPosition, true)
}

const addPositionListeners = () => {
  if (typeof window === 'undefined') return
  window.addEventListener('resize', updateMenuPosition)
  window.addEventListener('scroll', updateMenuPosition, true)
}

const close = () => {
  open.value = false
  removePositionListeners()
}

const toggleOpen = () => {
  if (props.disabled) return
  open.value = !open.value
  if (open.value) {
    updateMenuPosition()
    addPositionListeners()
  } else {
    close()
  }
}

const closeAndFocus = () => {
  close()
  trigger.value?.focus()
}

const focusOption = async () => {
  if (props.disabled) return
  if (!open.value) toggleOpen()
  await nextTick()
  const index = props.options.findIndex(
    ({ value }) => value === props.modelValue
  )
  menu.value?.querySelectorAll('button')[Math.max(index, 0)]?.focus()
}

const moveFocus = (offset) => {
  const buttons = Array.from(menu.value.querySelectorAll('button'))
  const index = buttons.indexOf(document.activeElement)
  buttons[(index + offset + buttons.length) % buttons.length]?.focus()
}

const pick = (value) => {
  if (props.disabled) return
  emit('update:modelValue', value)
  closeAndFocus()
}

watch(
  () => props.disabled,
  (disabled) => {
    if (disabled) close()
  }
)

const closeOnOutside = (event) => {
  if (open.value && root.value && !root.value.contains(event.target)) {
    close()
  }
}

onMounted(() => document.addEventListener('click', closeOnOutside))
onBeforeUnmount(() => {
  document.removeEventListener('click', closeOnOutside)
  removePositionListeners()
})
</script>
