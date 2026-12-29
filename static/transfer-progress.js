// Only the byte counts describe a percentage. While waiting for the printer,
// show completed steps and elapsed time instead of predicting a start time.
const stages = {
  print: ['Preflight', 'Upload', 'Verification', 'Readiness', 'Start'],
  upload: ['Upload'],
  check: ['File check'],
  import: ['Import'],
}
const labels = {
  Preflight: ['Check', 'Checking printer'],
  Upload: ['Upload', 'Uploading G-code'],
  Verification: ['Verify', 'Verifying G-code'],
  Readiness: ['Ready', 'Checking print queue'],
  Start: ['Start', 'Starting print'],
  'File check': ['Verify', 'Verifying G-code'],
  Import: ['Upload', 'Uploading file'],
}

function amount(n) {
  if (n < 1024) return n + ' B'
  const [scale, unit] = n >= 1048576 ? [1048576, 'MB'] : [1024, 'KB']
  return (n / scale).toFixed(1) + ' ' + unit
}

export function progressPanel(mode, name) {
  const steps = stages[mode]
  const panel = document.createElement('section')
  panel.className = 'transfer-panel'
  panel.innerHTML = `<div class="transfer-card">
    <div class="row"><span class="grow transfer-target"></span><time>0:00</time></div>
    <div class="row"><h3 class="grow" role="status"></h3><strong></strong></div>
    <progress value="0" max="100"></progress>
    <div class="transfer-detail"></div>
  </div>` + (steps.length > 1
    ? '<ol>' + steps.map((s) => `<li><span></span>${labels[s][0]}</li>`).join('') + '</ol>' : '')
  const find = (selector) => panel.querySelector(selector)
  const heading = find('h3'), number = find('strong'), bar = find('progress'),
    detail = find('.transfer-detail'), clock = find('time')
  find('.transfer-target').textContent = name
  const started = performance.now()
  const timer = setInterval(() => {
    const seconds = Math.floor((performance.now() - started) / 1000)
    clock.textContent = Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0')
  }, 1000)
  function update({ stage, bytes, total, notice }) {
    const index = steps.indexOf(stage)
    if (index < 0) return
    const measured = Number.isFinite(bytes) && total > 0
    const percent = measured ? Math.min(100, Math.floor(bytes * 100 / total)) : null
    let title = labels[stage][1]
    let extra = ''
    if (stage === 'Upload' && bytes == null) title = 'Preparing G-code'
    if (stage === 'Upload' && percent === 100) {
      title = 'Confirming upload'
      extra = 'Waiting for Moonraker to accept the file.'
    }
    if (stage === 'Import' && percent === 100) title = 'Processing file'
    if (stage === 'Readiness') extra = 'Checking that the printer is idle and the queue is clear.'
    if (stage === 'Start') extra = 'Waiting for Moonraker to confirm the start.'
    if (notice === 'Retry') extra = 'Connection interrupted. Retrying this check.'
    if (notice === 'Checking') {
      title = 'Checking print status'
      extra = 'The reply was lost. Checking the active file without sending another start.'
    }
    if (heading.textContent !== title) heading.textContent = title
    number.textContent = measured ? percent + '%' : ''
    bar.setAttribute('aria-label', measured ? labels[stage][1] : 'Completed steps')
    bar.max = measured ? total : steps.length
    bar.value = measured ? bytes : index
    const count = measured ? amount(bytes) + ' of ' + amount(total)
      : bytes > 0 ? amount(bytes) + ' read'
      : steps.length > 1 ? `Step ${index + 1} of ${steps.length}` : ''
    detail.textContent = [count, extra].filter(Boolean).join(' · ')
    panel.querySelectorAll('li').forEach((row, i) => {
      row.className = i < index ? 'done' : i === index ? 'current' : ''
      row.firstChild.textContent = i < index ? '✓' : i + 1
    })
  }
  update({ stage: steps[0] })
  return {
    panel, update,
    offline() { detail.textContent = 'Progress unavailable. Reconnecting to ForgeSlice…' },
    stop() { clearInterval(timer) },
  }
}

export function watchTransfer(api, job, token, mode, name) {
  const view = progressPanel(mode, name)
  const path = 'jobs/' + job + '/transfer-progress'
  let stopped = false, next, finishRecovery
  // One read at a time. A stale read or a failed poll cannot submit a command
  // or overwrite the final result from the original request.
  async function poll() {
    if (stopped) return
    // After a lost POST reply, a fresh poll can confirm the server is still
    // working on our specific request. Keep following it before reading history.
    const recovery = finishRecovery
    if (recovery || (view.panel.isConnected && !document.hidden)) {
      try {
        const current = await api(path, undefined, 'GET', AbortSignal.timeout?.(4000))
        if (stopped) return
        if (current?.active && current.request_id === token && current.mode === mode)
          view.update(current)
        else if (recovery) return recovery()
      } catch {
        if (recovery) return recovery()
        if (!stopped) view.offline()
      }
    }
    if (!stopped) next = setTimeout(poll, 500)
  }
  next = setTimeout(poll, 150)
  return {
    panel: view.panel,
    follow: () => new Promise((resolve) => { finishRecovery = resolve }),
    stop() {
      stopped = true
      clearTimeout(next)
      view.stop()
    },
  }
}

// Browsers expose progress for the phone-to-server upload via XMLHttpRequest.
// The server-to-printer leg is measured separately by the Moonraker client.
export function uploadForm(url, options, report) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest()
    request.open('POST', url)
    for (const [key, value] of Object.entries(options.headers)) request.setRequestHeader(key, value)
    request.upload.onprogress = (event) => {
      if (event.lengthComputable)
        report({ stage: 'Import', bytes: event.loaded, total: event.total })
    }
    request.onload = () => {
      if (!request.status) return reject(Error('Upload interrupted'))
      resolve(new Response(request.responseText || null, { status: request.status }))
    }
    request.onerror = request.onabort = () => reject(Error('Upload interrupted'))
    request.send(options.body)
  })
}
