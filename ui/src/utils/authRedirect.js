export function safeReturnPath(next) {
  if (typeof next !== 'string' || !next.startsWith('/')) return ''
  try {
    const { origin } = window.location
    return new URL(next, origin).origin === origin && !/^\/[/\\]/.test(next)
      ? next
      : ''
  } catch {
    return ''
  }
}
