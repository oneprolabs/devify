// @vitest-environment happy-dom
import { flushPromises } from '@vue/test-utils'
import { effectScope } from 'vue'
import { expect, it, vi } from 'vitest'
import api, { authSessionKey } from '@/api'
import { usePrivateBlob } from './usePrivateBlob'

vi.mock('@/api', () => ({
  default: { get: vi.fn() },
  authSessionKey: vi.fn(() => 1)
}))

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

it('revokes cached media and cancels in-flight reads when the login changes', async () => {
  api.get.mockClear()
  authSessionKey.mockReturnValue(10)
  const factory = vi
    .spyOn(URL, 'createObjectURL')
    .mockReturnValueOnce('blob:old')
    .mockReturnValueOnce('blob:new')
  const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  const session = effectScope()
  let finishOldRequest
  try {
    const media = session.run(usePrivateBlob)
    const asset = '/fixture-private-video'
    api.get.mockResolvedValueOnce({ data: new Blob(['old']) })
    media.resolve(asset)
    await flushPromises()
    expect(media.resolve(asset)).toBe('blob:old')

    api.get.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishOldRequest = resolve
        })
    )
    media.resolve('/fixture-old-in-flight')
    const oldSignal = api.get.mock.calls[1][1].signal

    authSessionKey.mockReturnValue(null)
    expect(media.resolve(asset)).toBe('')
    expect(oldSignal.aborted).toBe(true)
    expect(revoke).toHaveBeenCalledWith('blob:old')

    authSessionKey.mockReturnValue(11)
    api.get.mockResolvedValueOnce({ data: new Blob(['new']) })
    expect(media.resolve(asset)).toBe('')
    finishOldRequest({ data: new Blob(['stale']) })
    await flushPromises()
    expect(media.resolve(asset)).toBe('blob:new')
    expect(factory).toHaveBeenCalledTimes(2)
  } finally {
    session.stop()
    revoke.mockRestore()
    factory.mockRestore()
    authSessionKey.mockReturnValue(1)
  }
})
