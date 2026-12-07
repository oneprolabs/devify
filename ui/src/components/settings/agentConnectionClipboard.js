export async function copyText(pendingText) {
  const clipboard = navigator.clipboard
  if (clipboard?.write && typeof ClipboardItem === 'function') {
    // Safari needs the clipboard write to start while the click is active.
    const blob = pendingText.then(
      (text) => new Blob([text], { type: 'text/plain' })
    )
    await Promise.all([
      blob,
      Promise.resolve().then(() =>
        clipboard.write([new ClipboardItem({ 'text/plain': blob })])
      )
    ])
  } else {
    const text = await pendingText
    await clipboard.writeText(text)
  }
}
