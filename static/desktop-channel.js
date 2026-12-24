// noVNC accepts a WebSocket-like binary channel. Use the authenticated web API
// when a proxy or browser rejects the WebSocket before the desktop opens.
export class DesktopChannel {
  readyState = 'connecting'
  protocol = ''
  binaryType = 'arraybuffer'
  onopen = null
  onmessage = null
  onclose = null
  onerror = null
  status = 0
  token = ''
  abort = new AbortController()
  pending = new Uint8Array(65536)
  length = 0
  sending = false

  async request(action, body) {
    const headers = { 'X-ForgeSlice': '1' }
    if (this.token) headers['X-ForgeSlice-Desktop'] = this.token
    const timeout = AbortSignal.timeout(12000)
    const response = await fetch('/api/studio/relay/' + action, {
      method: 'POST', headers, body, credentials: 'same-origin', redirect: 'error', cache: 'no-store',
      keepalive: action === 'close',
      signal: action === 'read' || action === 'write' ? AbortSignal.any([timeout, this.abort.signal]) : timeout,
    })
    if (!response.ok) {
      if (this.readyState !== 'closed') this.status = response.status
      throw Error('Desktop request failed')
    }
    return response
  }

  async start() {
    try {
      const response = await this.request('open')
      const { token } = await response.json()
      if (!token) throw Error('Missing desktop session')
      this.token = token
      if (this.readyState === 'closed') return this.release()
      this.readyState = 'open'
      this.onopen()
      while (this.readyState === 'open') {
        const result = await this.request('read')
        if (result.status === 204) continue
        const data = await result.arrayBuffer()
        if (this.readyState === 'open') this.onmessage({ data })
      }
    } catch {
      this.close()
    }
  }

  send(bytes) {
    if (this.readyState !== 'open') return
    if (this.length + bytes.length > this.pending.length) return this.close()
    // noVNC reuses its send buffer immediately. Copy, batch and send in order.
    this.pending.set(bytes, this.length)
    this.length += bytes.length
    if (!this.sending) {
      this.sending = true
      queueMicrotask(() => this.flush())
    }
  }

  async flush() {
    try {
      while (this.length && this.readyState === 'open') {
        const body = this.pending.slice(0, this.length)
        this.pending.fill(0, 0, this.length)
        this.length = 0
        await this.request('write', body)
      }
    } catch {
      this.close() // Never replay a keypress after an uncertain write.
    } finally {
      this.sending = false
    }
  }

  release() {
    if (this.token) this.request('close').catch(() => {})
    this.token = ''
  }

  close() {
    if (this.readyState === 'closed') return
    this.readyState = 'closed'
    this.abort.abort()
    this.pending.fill(0)
    this.length = 0
    this.release()
    queueMicrotask(() => this.onclose?.({ code: 1000 }))
  }
}
