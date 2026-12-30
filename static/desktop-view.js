// Keep the canvas at noVNC's own scale. Moving and resizing its container
// preserves the mapping between browser coordinates and remote desktop pixels.
const W = 1360, H = 864
const clamp = (n, low, high) => Math.max(low, Math.min(n, high))
const offset = (n, space) => space >= 0 ? space / 2 : clamp(n, space, 0)

export function desktopView(view, rfb, afterTap) {
  const surface = view.querySelector('#desk-surface')
  const pad = view.querySelector('#desk-pan')
  const zoom = document.querySelector('[data-action="zoom"]')
  const mode = document.querySelector('[data-action="desk-mode"]')
  const contacts = new Map()
  let width, height, scale, left, top, fit
  let target, manual = false, direct = true, gesture

  function place(size, x, y, anchorX = width / 2, anchorY = height / 2) {
    const previous = scale
    scale = clamp(size, fit, Math.max(fit, 3))
    left = offset(anchorX - x * scale, width - W * scale)
    top = offset(anchorY - y * scale, height - H * scale)
    Object.assign(surface.style, {
      left: left + 'px', top: top + 'px', width: W * scale + 'px', height: H * scale + 'px',
    })
    // noVNC normally rescales a frame after ResizeObserver runs. Keep the
    // picture and the pointer transform in sync even on the very first tap.
    if (previous !== scale) rfb.scaleViewport = true
    const label = scale > fit ? 'Fit' : 'Zoom'
    if (zoom.textContent !== label) zoom.textContent = label
  }
  function inputMode(useDirect) {
    direct = useDirect
    // In direct mode, noVNC handles native mouse, touch drag and scrolling.
    pad.hidden = direct
    mode.textContent = direct ? 'Drag' : 'Pan'
    mode.setAttribute('aria-pressed', String(!direct))
    mode.title = direct ? 'Switch to panning the view' : 'Switch to dragging inside Orca'
  }
  function frame() {
    const [x, y, w, h] = target || [0, 0, W, H]
    place(Math.min(width / w, height / h, 2), x + w / 2, y + h / 2)
  }
  function cancel() {
    contacts.clear()
    gesture = null
  }
  function resize() {
    const x = (width / 2 - left) / scale, y = (height / 2 - top) / scale
    width = view.clientWidth
    height = view.clientHeight
    fit = Math.min(width / W, height / H)
    cancel()
    if (manual && Number.isFinite(x)) place(scale, x, y)
    else frame()
  }
  let resizeFrame = null
  function remeasure() {
    resizeFrame = null
    // A queued notification after focus must not cancel the first tap.
    if (width !== view.clientWidth || height !== view.clientHeight) resize()
  }
  const observer = new ResizeObserver(() => {
    // Avoid changing the canvas or toolbar inside WebKit's resize delivery.
    // Rotation and the software keyboard can cause several changes per frame.
    if (resizeFrame === null) resizeFrame = requestAnimationFrame(remeasure)
  })
  observer.observe(view)
  resize()
  inputMode(true)

  function focus(area = '', bounds) {
    manual = false
    inputMode(!area)
    target = bounds
    if (area === 'account' && bounds) {
      // Home tab, Bambu Cloud row and install link are relative to Orca's
      // top left, not the top left of the virtual display.
      const [x, y] = bounds
      target = [x - 8, y - 8, 248, 324]
    } else if (area === 'next' && bounds) {
      const [x, y, w, h] = bounds
      target = [x + w - 265, y + h - 116, 270, 120]
    } else if (bounds && ['online', 'plugin', 'fields', 'corner'].includes(area)) {
      // View shortcuts only. Let the operator see and tap each control.
      const [x, y, w, h] = bounds
      const mid = x + w / 2
      if (area === 'online') target = [x, y, w / 2 + 34, Math.min(310, h)]
      if (area === 'plugin') target = [x, y + h - 205, w / 2 + 34, 205]
      if (area === 'fields') target = [mid - 180, y + h / 2 - 200, 360, 400]
      if (area === 'corner') target = [x + w - 130, y, 140, 100]
    } else if (!bounds && area === 'login') target = [350, 0, 660, H]
    else if (!bounds && area === 'preferences') target = [250, 70, 860, 724]
    // The guide just changed the available space. Measure it now so the
    // target stays under the user's finger through the first paint.
    resize()
    surface.dataset.focus = area
  }
  function adjust(factor) {
    cancel()
    surface.dataset.focus = ''
    inputMode(false)
    manual = true
    place(scale * factor, (width / 2 - left) / scale, (height / 2 - top) / scale)
  }

  // The pad handles navigation locally. Only a released, stationary, single
  // pointer can click. Never pass a pan or pinch through as a drag or Ctrl+wheel.
  function position() {
    const [a, b = a] = contacts.values()
    const box = view.getBoundingClientRect()
    return {
      x: (a.clientX + b.clientX) / 2 - box.left,
      y: (a.clientY + b.clientY) / 2 - box.top,
      distance: Math.max(1, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)),
    }
  }
  function begin(tap) {
    const { x, y, distance } = position()
    gesture = { x, y, distance, scale, tap, u: (x - left) / scale, v: (y - top) / scale }
  }
  pad.onpointerdown = event => {
    if (event.button !== 0) return
    event.preventDefault()
    pad.setPointerCapture(event.pointerId)
    contacts.set(event.pointerId, event)
    begin(contacts.size === 1)
  }
  pad.onpointermove = event => {
    if (!contacts.has(event.pointerId)) return
    contacts.set(event.pointerId, event)
    const { x, y, distance } = position()
    if (gesture.tap && Math.hypot(x - gesture.x, y - gesture.y) < 7) return
    gesture.tap = false
    surface.dataset.focus = ''
    manual = true
    place(gesture.scale * distance / gesture.distance, gesture.u, gesture.v, x, y)
  }
  pad.onpointerup = event => {
    if (!contacts.delete(event.pointerId)) return
    if (contacts.size) return begin(false)
    const { tap, x, y } = gesture
    const viewBox = view.getBoundingClientRect()
    cancel()
    const canvas = surface.querySelector('canvas')
    if (!tap || !canvas) return
    const box = canvas.getBoundingClientRect()
    const clientX = x + viewBox.left, clientY = y + viewBox.top
    if (Math.hypot(clientX - event.clientX, clientY - event.clientY) >= 7 ||
        clientX < box.left || clientX >= box.right || clientY < box.top || clientY >= box.bottom) return
    for (const type of ['mousemove', 'mousedown', 'mouseup']) {
      // noVNC installs a window-level mouse capture on press. Deliver the
      // release through it so the next tap doesn't hit its invisible overlay.
      const receiver = type === 'mouseup' && document.captureElement === canvas ? window : canvas
      receiver.dispatchEvent(new MouseEvent(type, {
        clientX, clientY, bubbles: true, cancelable: true, buttons: type === 'mousedown' ? 1 : 0,
      }))
    }
    if (event.pointerType === 'touch') afterTap()
  }
  pad.onpointercancel = cancel
  pad.onlostpointercapture = event => {
    if (contacts.has(event.pointerId)) cancel()
  }
  pad.oncontextmenu = event => event.preventDefault()
  return {
    focus, adjust,
    toggle() {
      if (scale > fit) {
        const pan = !direct
        focus()
        if (pan) inputMode(false)
      } else adjust(Math.max(2, 1 / scale))
    },
    mode() {
      cancel()
      inputMode(!direct)
    },
    destroy() {
      cancel()
      observer.disconnect()
      if (resizeFrame !== null) cancelAnimationFrame(resizeFrame)
    },
  }
}
