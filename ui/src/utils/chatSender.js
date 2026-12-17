// Current servers supply viewer identity; older servers send source direction.
export function isChatOutgoing(message) {
  return (message.viewer_direction ?? message.direction) === 'outgoing'
}

export function chatSenderLabel(message) {
  if (isChatOutgoing(message)) return '我'
  return (
    message.display_sender_name?.trim() ||
    message.sender_name?.trim() ||
    '未知发送者'
  )
}
