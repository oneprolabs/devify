import { expect, it, vi } from 'vitest'
import api from '@/api/index'
import { agentAccess } from './agentAccess'

vi.mock('@/api/index', () => ({ default: { post: vi.fn() } }))

it('issues a connection without putting a credential in the request URL', async () => {
  const choices = { space_id: 'personal', scopes: ['events:read'], days: 30 }
  api.post.mockResolvedValue({ data: { data: { code: 'one-use' } } })
  expect(await agentAccess.issue(choices)).toEqual({ code: 'one-use' })
  expect(api.post).toHaveBeenCalledWith('/v1/agent-access/connections', choices)
})
