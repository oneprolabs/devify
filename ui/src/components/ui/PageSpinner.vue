<template>
  <span role="status" :aria-label="label">
    <span
      aria-hidden="true"
      class="inline-block h-4 w-4 rounded-full border-2 border-accent/25 border-t-accent align-middle motion-safe:animate-spin"
    ></span>
  </span>
</template>

<script setup>
defineProps({ label: { type: String, required: true } })
</script>
