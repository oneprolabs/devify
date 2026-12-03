import { onScopeDispose, shallowReactive } from 'vue'
import api from '@/api'

const pending = new Map()
const cache = shallowReactive(new Map())
const failures = shallowReactive(new Set())
const MAX_ACTIVE = 3
let active = 0

function drain() {
  for (const [url, job] of pending) {
    if (active >= MAX_ACTIVE) break
    if (job.started) continue
    job.started = true
    active += 1
    api
      .get(url, { responseType: 'blob', signal: job.controller.signal })
      .then(({ data }) => {
        if (job.controller.signal.aborted) return
        cache.set(url, URL.createObjectURL(data))
      })
      .catch(() => {
        if (!job.controller.signal.aborted) failures.add(url)
      })
      .finally(() => {
        if (pending.get(url) === job) pending.delete(url)
        active -= 1
        drain()
      })
  }
}

export function usePrivateBlob() {
  const used = new Set()
  const owner = Symbol()
  function clear() {
    for (const url of used) {
      const job = pending.get(url)
      if (!job) continue
      job.owners.delete(owner)
      if (job.owners.size === 0) {
        pending.delete(url)
        job.controller.abort()
      }
    }
    used.clear()
  }
  onScopeDispose(clear)

  function resolve(url) {
    if (!url || failures.has(url)) return ''
    if (cache.has(url)) return cache.get(url)
    if (!used.has(url)) {
      used.add(url)
      if (!pending.has(url)) {
        pending.set(url, {
          owners: new Set(),
          controller: new AbortController(),
          started: false
        })
      }
      pending.get(url).owners.add(owner)
      drain()
    }
    return cache.get(url) || ''
  }
  function retry(url) {
    used.delete(url)
    failures.delete(url)
    return resolve(url)
  }

  return { resolve, clear, failed: (url) => failures.has(url), retry }
}
