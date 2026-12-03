// @vitest-environment happy-dom
import { flushPromises } from '@vue/test-utils'
import { effectScope } from 'vue'
import { expect, it, vi } from 'vitest'
import api from '@/api'
import { usePrivateBlob } from './usePrivateBlob'

vi.mock('@/api', () => ({ default: { get: vi.fn() } }))

it('deduplicates shared media, limits concurrency, and cancels on disposal', async () => {
  api.get.mockImplementation(
    (_url, { signal }) =>
      new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new Error('cancelled')), {
          once: true
        })
      })
  )
  const first = effectScope()
  const second = effectScope()
  try {
    const a = first.run(usePrivateBlob)
    const b = second.run(usePrivateBlob)
    a.resolve('/fixture-1')
    b.resolve('/fixture-1')
    a.resolve('/fixture-2')
    a.resolve('/fixture-3')
    b.resolve('/fixture-4')
    expect(api.get.mock.calls.map(([url]) => url)).toEqual([
      '/fixture-1',
      '/fixture-2',
      '/fixture-3'
    ])
    first.stop()
    expect(api.get.mock.calls[0][1].signal.aborted).toBe(false)
    expect(api.get.mock.calls[1][1].signal.aborted).toBe(true)
    expect(api.get.mock.calls[2][1].signal.aborted).toBe(true)
    await flushPromises()
    expect(api.get.mock.calls[3][0]).toBe('/fixture-4')
    second.stop()
    expect(api.get.mock.calls[0][1].signal.aborted).toBe(true)
    expect(api.get.mock.calls[3][1].signal.aborted).toBe(true)
    await flushPromises()
  } finally {
    first.stop()
    second.stop()
  }
})
