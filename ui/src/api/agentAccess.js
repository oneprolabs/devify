import api from '@/api/index'

const path = '/v1/agent-access'

export const agentAccess = {
  async integration() {
    return (await api.get(path)).data.data
  },
  async issue(choices) {
    return (await api.post(`${path}/connections`, choices)).data.data
  },
  async revoke(id) {
    await api.delete(`${path}/grants/${id}`)
  },
  async consent(request) {
    return (await api.get(`${path}/consent`, { params: { request } })).data.data
  },
  async completion(completion) {
    return (await api.get(`${path}/consent`, { params: { completion } })).data
      .data.completed
  },
  async decide(request, decision) {
    return (await api.post(`${path}/consent`, { request, ...decision })).data
      .data
  }
}
