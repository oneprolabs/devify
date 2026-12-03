import { onScopeDispose } from 'vue'

export function usePageRequests() {
  const active = new Map()

  function cancel(key) {
    active.get(key)?.abort()
    active.delete(key)
  }

  function start(key) {
    cancel(key)
    const controller = new AbortController()
    active.set(key, controller)
    return controller.signal
  }

  function cancelAll() {
    for (const key of active.keys()) cancel(key)
  }

  onScopeDispose(cancelAll)
  return { start, cancel, cancelAll }
}
