export function resolutionLabel(event) {
  if (event?.status === 'done' && event.resolution_kind === 'cancel')
    return '已取消'
  if (event?.status === 'in_progress' && event.resolution_kind === 'waiting') {
    return '等待他人'
  }
  return ''
}
