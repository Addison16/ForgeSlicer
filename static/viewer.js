// Orthographic STL and toolpath views, in the printer's coordinate system (Z up).
// No remote dependencies. The model, contact shadow and bed share a mm/px transform.
const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x))
const rad = (angle) => (angle * Math.PI) / 180
const dimension = (x) => (Number.isFinite(+x) && +x > 0 ? Math.min(+x, 10000) : 300)
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
const unit = (v) => {
  const len = Math.hypot(...v) || 1
  return v.map((a) => a / len)
}
const times = (v, s) => v.map((a) => a * s)

function rgb(hex) {
  const match = /^#?([\da-f]{6})$/i.exec(hex)
  const n = match ? parseInt(match[1], 16) : 0xff741d
  return [n >> 16, (n >> 8) & 255, n & 255]
}

// All previews are binary STL produced from geometry by the server. File-provided
// normals, attributes and headers are ignored.
async function positions(response) {
  // A large STL can be 80 MB. Decode 50-byte facets directly into one vertex
  // array as they arrive so the whole source file never has to stay in memory.
  const reader = response.body?.getReader()
  let tail = new Uint8Array(0),
    result,
    i = 0
  function decode(chunk) {
    let bytes = chunk
    if (tail.length) {
      bytes = new Uint8Array(tail.length + chunk.length)
      bytes.set(tail)
      bytes.set(chunk, tail.length)
    }
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    let pos = 0
    if (!result) {
      if (bytes.length < 84) {
        tail = bytes
        return
      }
      const count = view.getUint32(80, true)
      if (!count || count > 2_000_000) throw Error('Cannot display this mesh')
      result = new Float32Array(count * 9)
      pos = 84
    }
    for (; pos + 50 <= bytes.length; pos += 50) {
      if (i >= result.length) throw Error('Extra geometry')
      for (let k = 12; k < 48; k += 4) {
        const v = view.getFloat32(pos + k, true)
        if (!Number.isFinite(v)) throw Error('Invalid mesh coordinates')
        result[i++] = v
      }
    }
    tail = bytes.slice(pos)
  }
  if (reader) {
    try {
      while (true) {
        const { value, done } = await reader.read()
        if (done) break
        decode(value)
      }
    } catch (e) {
      await reader.cancel().catch(() => {})
      throw e
    } finally {
      reader.releaseLock()
    }
  } else decode(new Uint8Array(await response.arrayBuffer()))
  if (tail.length || i !== result?.length) throw Error('Incomplete preview')
  return result
}
// Follow the server's intrinsic mesh placement exactly. The order of world
// rotations is X, Y, then Z. Bounds must be taken over vertices, not box corners.
function orient(src, rotation, out = new Float32Array(src.length)) {
  const [x, y, z] = [0, 1, 2].map((i) => rad(Number(rotation[i]) || 0))
  const cx = Math.cos(x),
    sx = Math.sin(x),
    cy = Math.cos(y),
    sy = Math.sin(y),
    cz = Math.cos(z),
    sz = Math.sin(z)
  let x0 = Infinity,
    y0 = Infinity,
    z0 = Infinity,
    x1 = -Infinity,
    y1 = -Infinity,
    z1 = -Infinity
  for (let i = 0; i < src.length; i += 3) {
    const a = src[i],
      b = src[i + 1],
      c = src[i + 2]
    const v = b * cx - c * sx,
      w = b * sx + c * cx,
      u = a * cy + w * sy
    const X = u * cz - v * sz,
      Y = u * sz + v * cz,
      Z = w * cy - a * sy
    x0 = Math.min(x0, X)
    y0 = Math.min(y0, Y)
    z0 = Math.min(z0, Z)
    x1 = Math.max(x1, X)
    y1 = Math.max(y1, Y)
    z1 = Math.max(z1, Z)
    out[i] = X
    out[i + 1] = Y
    out[i + 2] = Z
  }
  for (let i = 0; i < src.length; i += 3) {
    out[i] -= (x0 + x1) / 2
    out[i + 1] -= (y0 + y1) / 2
    out[i + 2] -= z0
  }
  return { points: out, size: [x1 - x0, y1 - y0, z1 - z0] }
}

// Shared input and sizing. Redraw on demand instead of keeping a phone GPU active.
function stage(container, model, paint, onFace) {
  const box = document.createElement('div'),
    bed = document.createElement('canvas')
  Object.assign(box.style, {
    position: 'relative',
    width: '100%',
    height: '100%',
    overflow: 'hidden',
    touchAction: 'none',
    userSelect: 'none',
    WebkitUserSelect: 'none',
    cursor: 'grab',
  })
  box.tabIndex = 0
  box.setAttribute('role', 'application')
  box.setAttribute(
    'aria-label',
    (model ? '3D model. Drag or use arrows to orbit. ' : 'Print layer. Drag or use arrows to pan. ') +
      'Pinch or use plus and minus to zoom. Home to reset.',
  )
  function addCanvas(canvas) {
    Object.assign(canvas.style, {
      position: 'absolute',
      inset: '0',
      width: '100%',
      height: '100%',
      pointerEvents: 'none',
    })
    box.append(canvas)
  }
  addCanvas(bed)
  container.append(box)

  const state = { yaw: 0, pitch: 0, zoom: 1, x: 0, y: 0, whole: false }
  const ctx = bed.getContext('2d')
  let frame,
    lastFace,
    dead = false
  function draw() {
    frame = 0
    const w = box.clientWidth,
      h = box.clientHeight
    if (!w || !h || dead) return
    const face = state.pitch === Math.PI / 2 ? 'top' : state.pitch === -Math.PI / 2 ? 'bottom' : ''
    if (face !== lastFace) {
      lastFace = face
      onFace?.(face)
    }
    const ratio = Math.min(
      window.devicePixelRatio || 1,
      2.5,
      Math.sqrt(2_000_000 / (w * h)),
      4096 / Math.max(w, h),
    )
    const W = Math.round(w * ratio),
      H = Math.round(h * ratio)
    if (bed.width !== W || bed.height !== H) {
      bed.width = W
      bed.height = H
    }
    ctx.resetTransform()
    ctx.clearRect(0, 0, W, H)
    ctx.setTransform(W / w, 0, 0, H / h, 0, 0)
    paint(ctx, w, h, state)
  }
  function invalidate() {
    if (!dead && !frame) frame = requestAnimationFrame(draw)
  }
  function view(name) {
    const [yaw, pitch] = {
      top: [0, 90], bottom: [0, -90], front: [0, 0], side: [90, 0], iso: [28, 31],
    }[name] || [28, 31]
    Object.assign(state, { yaw: rad(yaw), pitch: rad(pitch), x: 0, y: 0, zoom: 1, whole: false })
    invalidate()
  }
  function reset() {
    view(model ? 'iso' : 'top')
  }
  function fitBed() {
    reset()
    state.whole = true
  }
  function zoom(factor, x = 0, y = 0) {
    if (!Number.isFinite(factor)) return
    const k = clamp(state.zoom * factor, 0.025, 60) / state.zoom
    state.x = x + (state.x - x) * k
    state.y = y + (state.y - y) * k
    state.zoom *= k
    invalidate()
  }
  function move(x, y, pan = false) {
    if (!model || pan) {
      state.x += x
      state.y += y
    } else {
      state.yaw -= x * 0.011
      state.pitch = clamp(state.pitch + y * 0.009, -Math.PI / 2, Math.PI / 2)
    }
    invalidate()
  }
  const pointers = new Map()
  const dist = (a, b) => Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)
  box.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 && e.button !== 1) return
    box.setPointerCapture(e.pointerId)
    pointers.set(e.pointerId, e)
    box.style.cursor = 'grabbing'
  })
  function release(e) {
    pointers.delete(e.pointerId)
    if (!pointers.size) box.style.cursor = 'grab'
  }
  for (const event of ['pointerup', 'pointercancel', 'lostpointercapture'])
    box.addEventListener(event, release)
  box.addEventListener('pointermove', (e) => {
    const prev = pointers.get(e.pointerId)
    if (!prev) return
    const dx = e.clientX - prev.clientX,
      dy = e.clientY - prev.clientY
    pointers.set(e.pointerId, e)
    if (pointers.size === 1) move(dx, dy, e.shiftKey || e.buttons & 4)
    if (pointers.size === 2) {
      const other = [...pointers.values()].find((p) => p !== e)
      const r = box.getBoundingClientRect()
      zoom(
        dist(e, other) / Math.max(1, dist(prev, other)),
        (other.clientX + prev.clientX - r.width) / 2 - r.left,
        (other.clientY + prev.clientY - r.height) / 2 - r.top,
      )
      move(dx / 2, dy / 2, true)
    }
  })
  box.addEventListener('dblclick', reset)
  box.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault()
      const r = box.getBoundingClientRect()
      zoom(
        Math.exp(-clamp(e.deltaY * (e.deltaMode ? 15 : 1), -160, 160) * 0.0025),
        e.clientX - r.left - r.width / 2,
        e.clientY - r.top - r.height / 2,
      )
    },
    { passive: false },
  )
  box.addEventListener('keydown', (e) => {
    const arrows = { ArrowLeft: [-16, 0], ArrowRight: [16, 0], ArrowUp: [0, -16], ArrowDown: [0, 16] }
    if (Object.hasOwn(arrows, e.key)) move(...arrows[e.key], e.shiftKey)
    else if (e.key === 'Home' || e.key === '0') reset()
    else if (e.key === '+' || e.key === '=') zoom(1.25)
    else if (e.key === '-') zoom(0.8)
    else return
    e.preventDefault()
  })
  const observer = new ResizeObserver(invalidate)
  observer.observe(box)
  reset()
  return {
    box,
    addCanvas,
    invalidate,
    reset,
    zoom,
    fitBed,
    view,
    dispose() {
      dead = true
      cancelAnimationFrame(frame)
      observer.disconnect()
      pointers.clear()
      box.remove()
      bed.width = bed.height = 1
    },
  }
}

// The actual build area is bounded by the four orange registration marks.
// Cache vector paths rather than a large texture so the 10 mm grid stays
// sharp while zooming. Plate-local Y runs from the back edge to the front.
function sheet(w, d) {
  const outline = new Path2D()
  outline.roundRect(-10, -10, w + 20, d + 20, 8)
  const grids = [false, true].map((major) => {
    const path = new Path2D()
    for (let x = 10; x < w; x += 10)
      if ((x % 50 === 0) === major) {
        path.moveTo(x, 0)
        path.lineTo(x, d)
      }
    for (let y = 10; y < d; y += 10)
      if ((y % 50 === 0) === major) {
        path.moveTo(0, d - y)
        path.lineTo(w, d - y)
      }
    return path
  })
  return { w, d, outline, grids }
}

function drawSheet(ctx, plate, x, y, px, right, up, shadow = null, footprint = null) {
  const { w, d, outline, grids } = plate
  const elevation = Math.hypot(up[0], up[1])
  if (elevation < 0.002) return
  const cornerX = x + px * (-right[0] * w + right[1] * d) * 0.5
  const cornerY = y - px * (-up[0] * w + up[1] * d) * 0.5
  const bottom = px * 4 * up[2]
  ctx.save()
  ctx.translate(cornerX, cornerY)
  // The front edge is a shallow graphite bevel, seen only at an angle.
  if (bottom > 0.1) {
    ctx.save()
    ctx.transform(px * right[0], -px * up[0], -px * right[1], px * up[1], 0, bottom)
    ctx.fillStyle = '#111419'
    ctx.strokeStyle = '#343945'
    ctx.lineWidth = 1
    ctx.fill(outline)
    ctx.stroke(outline)
    ctx.restore()
  }
  ctx.transform(px * right[0], -px * up[0], -px * right[1], px * up[1], 0, 0)
  const grad = ctx.createLinearGradient(0, 0, w, d)
  grad.addColorStop(0, '#3c444e')
  grad.addColorStop(0.54, '#252b33')
  grad.addColorStop(1, '#1b1e25')
  ctx.fillStyle = grad
  ctx.fill(outline)
  ctx.lineWidth = 1.1
  ctx.strokeStyle = '#59606b'
  ctx.stroke(outline)
  ctx.lineWidth = 0.6
  ctx.strokeStyle = '#88939d'
  ctx.strokeRect(0, 0, w, d)
  ctx.lineWidth = clamp(0.46 / px, 0.1, 0.8)
  ctx.strokeStyle = '#ffffff25'
  ctx.stroke(grids[0])
  ctx.lineWidth = clamp(0.83 / px, 0.17, 1.1)
  ctx.strokeStyle = '#ffffff40'
  ctx.stroke(grids[1])
  ctx.fillStyle = '#bfc5ce'
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.font = 'bold 5px monospace'
  for (let i = 0; i <= w; i += 50) ctx.fillText(i, i, -5)
  for (let i = 0; i <= d; i += 50) ctx.fillText(i, -5, d - i)
  ctx.strokeStyle = '#ff8339'
  ctx.lineWidth = 1.9
  for (const a of [0, w])
    for (const b of [0, d]) {
      ctx.beginPath()
      ctx.moveTo(a + (a ? -14 : 14), b)
      ctx.lineTo(a, b)
      ctx.lineTo(a, b + (b ? -14 : 14))
      ctx.stroke()
    }
  ctx.textAlign = 'center'
  ctx.font = 'bold 8px Arial, sans-serif'
  ctx.fillStyle = '#f4f5f9'
  ctx.fillText('ForgeSlice', w / 2, d + 5.5)
  ctx.fillStyle = '#ff8439'
  for (let i = 0; i < 3; i++) {
    ctx.fillRect(w / 2 - 35 + i * 3, d + 4, 2, 3)
    ctx.fillRect(w / 2 + 27 + i * 3, d + 4, 2, 3)
  }
  if (shadow) {
    const [sx, sy] = footprint,
      pad = 0.125
    ctx.beginPath()
    ctx.rect(0, 0, w, d)
    ctx.clip()
    ctx.drawImage(
      shadow,
      w / 2 - sx * (0.5 + pad),
      d / 2 - sy * (0.5 + pad),
      sx * (1 + pad * 2),
      sy * (1 + pad * 2),
    )
  }
  ctx.restore()
}

// A camera-space depth pass gives recessed detail and the inside of vessels
// soft occlusion without uploading a second copy of a potentially large STL.
const meshVertex = `#version 300 es
layout(location=0) in vec3 point;
uniform vec3 right, up, towards;
uniform vec2 center;
out vec3 pos;
void main(){
  pos=point;
  gl_Position=vec4(center.x+dot(right,point),center.y+dot(up,point),dot(towards,point),1.);
}`
const meshFragment = `#version 300 es
precision highp float;
in vec3 pos;
uniform vec3 pigment, eye, key, rim;
uniform float modelHeight, lightZ;
out vec4 color;
void main(){
  vec3 n=normalize(cross(dFdx(pos),dFdy(pos)));
  float diffuse=max(0.,dot(n,key)*.85+.15);
  float bounce=max(0.,dot(n,rim));
  float gloss=pow(max(0.,dot(n,normalize(key+eye))),22.);
  float edge=pow(1.-clamp(dot(n,eye),0.,1.),3.);
  float floorAO=1.-.30*max(0.,lightZ)*exp(-max(0.,pos.z)/modelHeight*32.);
  vec3 plastic=pigment*(.49+.18*n.z*lightZ+.66*diffuse+.38*bounce);
  plastic+=vec3(1.,.94,.82)*(.19*gloss+.12*bounce*bounce+.07*edge+.09*diffuse*diffuse);
  // A slight stippled finish keeps large flat faces readable.
  float grain=fract(52.982*fract(dot(gl_FragCoord.xy,vec2(.06711,.00583))))-.5;
  // Roll off highlights without bleaching lighter filament colors.
  vec3 reflected=plastic*floorAO;
  reflected=min(reflected,vec3(.83))+.17*(1.-exp(-max(vec3(0.),reflected-.83)/.17));
  color=vec4(reflected+grain*.022,1.);
}`
const quadVertex = `#version 300 es
out vec2 uv;
void main(){
  uv=vec2(gl_VertexID==1 ? 2. : 0.,gl_VertexID==2 ? 2. : 0.);
  gl_Position=vec4(uv*2.-1.,0.,1.);
}`
const quadFragment = `#version 300 es
precision highp float;
in vec2 uv;
uniform highp sampler2D colors;
uniform highp sampler2D depths;
uniform vec2 pixel;
uniform float zPixels, radius;
out vec4 color;
float horizon(vec2 coord, float depth, float r){
  float h=(depth-texture(depths,coord).r)*zPixels;
  return clamp(h/r,-1.,1.)*(1.-smoothstep(radius*.25,radius*2.,abs(h)));
}
void main() {
  vec4 base=texture(colors,uv);
  if(base.a<.5) discard;
  float depth=texture(depths,uv).r;
  float shade=0.;
  float spin=fract(52.982*fract(dot(gl_FragCoord.xy,vec2(.06711,.00583))));
  vec2 axis=vec2(cos(spin),sin(spin));
  for(int i=1;i<=9;i++){
    float r=1.+radius*pow((float(i)+spin-.5)/9.,2.);
    vec2 offset=pixel*axis*r;
    float angle=horizon(uv+offset,depth,r)+horizon(uv-offset,depth,r);
    shade+=max(0.,angle-.08);
    axis=mat2(.362,.932,-.932,.362)*axis;
  }
  color=vec4(base.rgb*max(.46,1.-.052*shade),1.);
}`

function gpuRenderer(canvas, gl) {
  function program(vert, frag) {
    const p = gl.createProgram()
    for (const [kind, src] of [
      [gl.VERTEX_SHADER, vert],
      [gl.FRAGMENT_SHADER, frag],
    ]) {
      const s = gl.createShader(kind)
      gl.shaderSource(s, src)
      gl.compileShader(s)
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s))
      gl.attachShader(p, s)
      gl.deleteShader(s)
    }
    gl.linkProgram(p)
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(p))
    return { p, at: (name) => gl.getUniformLocation(p, name) }
  }
  const mesh = program(meshVertex, meshFragment),
    quad = program(quadVertex, quadFragment)
  const buffer = gl.createBuffer(),
    fbo = gl.createFramebuffer()
  const color = gl.createTexture(),
    depth = gl.createTexture()
  let cached = null,
    W = 0,
    H = 0
  function attach(texture, format, component, type, attachment) {
    gl.bindTexture(gl.TEXTURE_2D, texture)
    gl.texImage2D(gl.TEXTURE_2D, 0, format, W, H, 0, component, type, null)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
    gl.framebufferTexture2D(gl.FRAMEBUFFER, attachment, gl.TEXTURE_2D, texture, 0)
  }
  function draw({ points, size, tint, right, up, eye, w, h, x, y, s }) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo)
    if (canvas.width !== W || canvas.height !== H) {
      W = canvas.width
      H = canvas.height
      gl.viewport(0, 0, W, H)
      attach(color, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, gl.COLOR_ATTACHMENT0)
      attach(depth, gl.DEPTH_COMPONENT24, gl.DEPTH_COMPONENT, gl.UNSIGNED_INT, gl.DEPTH_ATTACHMENT)
      if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE)
        throw Error('No depth buffer')
    }
    gl.enable(gl.DEPTH_TEST)
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT)
    gl.useProgram(mesh.p)
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
    // The positions array is reused on rotation. Its distinct bounds record
    // signals when the GPU actually needs fresh geometry.
    if (cached !== size) {
      if (cached) gl.bufferSubData(gl.ARRAY_BUFFER, 0, points)
      else gl.bufferData(gl.ARRAY_BUFFER, points, gl.DYNAMIC_DRAW)
      if (gl.getError() !== gl.NO_ERROR) throw Error('Insufficient graphics memory')
      cached = size
    }
    const span = Math.hypot(...size) || 1
    // Bring the lights under the model as the camera passes below the plate.
    const lightZ = 1 - 2 * clamp(-eye[2] * 2, 0, 1)
    const light = (r, f, z) => unit([r * right[0] + f * right[1], r * right[1] - f * right[0], z * lightZ])
    gl.uniform2f(mesh.at('center'), (2 * x) / w - 1, 1 - (2 * y) / h)
    gl.uniform3fv(mesh.at('right'), times(right, (2 * s) / w))
    gl.uniform3fv(mesh.at('up'), times(up, (2 * s) / h))
    gl.uniform3fv(mesh.at('towards'), times(eye, -0.96 / span))
    gl.uniform3fv(mesh.at('eye'), eye)
    gl.uniform1f(mesh.at('lightZ'), lightZ)
    gl.uniform3fv(mesh.at('key'), light(-0.62, 0.58, 0.97))
    gl.uniform3fv(mesh.at('rim'), light(0.9, -0.86, 0.46))
    gl.uniform1f(mesh.at('modelHeight'), size[2] || 1)
    gl.uniform3fv(mesh.at('pigment'), times(tint, 1 / 255))
    gl.enableVertexAttribArray(0)
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0)
    gl.drawArrays(gl.TRIANGLES, 0, points.length / 3)
    gl.disableVertexAttribArray(0)
    gl.bindFramebuffer(gl.FRAMEBUFFER, null)
    gl.disable(gl.DEPTH_TEST)
    gl.clear(gl.COLOR_BUFFER_BIT)
    gl.useProgram(quad.p)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, color)
    gl.activeTexture(gl.TEXTURE1)
    gl.bindTexture(gl.TEXTURE_2D, depth)
    gl.uniform1i(quad.at('colors'), 0)
    gl.uniform1i(quad.at('depths'), 1)
    gl.uniform2f(quad.at('pixel'), 1 / W, 1 / H)
    gl.uniform1f(quad.at('zPixels'), (2 * span * s * W) / w / 0.96)
    gl.uniform1f(quad.at('radius'), clamp(((span * s * W) / w) * 0.05, 6, 40))
    gl.drawArrays(gl.TRIANGLES, 0, 3)
  }
  function dispose() {
    gl.deleteTexture(color)
    gl.deleteTexture(depth)
    gl.deleteFramebuffer(fbo)
    gl.deleteBuffer(buffer)
    gl.deleteProgram(mesh.p)
    gl.deleteProgram(quad.p)
    cached = null
  }
  return { draw, dispose }
}

// CPU depth-buffer fallback for devices without WebGL. It also computes the
// nearest distance of the model from the sheet for its soft contact shadow.
function rasterize(points, W, H, ox, oy, X, Y, Z, surface = null) {
  const depth = new Float32Array(W * H).fill(-Infinity)
  const key = unit([-0.6, -0.7, 0.8]),
    gain = surface?.tint,
    pixels = surface?.pixels
  const a = X[0],
    xb = X[1],
    c = X[2],
    d = Y[0],
    e = Y[1],
    f = Y[2],
    g = Z[0],
    h = Z[1],
    j = Z[2]
  const v = new Float64Array(9)
  // Guard against pathological files containing millions of overlapping planes.
  let budget = 80_000_000
  for (let i = 0; i < points.length; i += 9) {
    for (let k = 0; k < 9; k += 3) {
      const x = points[i + k],
        y = points[i + k + 1],
        z = points[i + k + 2]
      v[k] = ox + x * a + y * xb + z * c
      v[k + 1] = oy + x * d + y * e + z * f
      v[k + 2] = x * g + y * h + z * j
    }
    const x0 = v[0],
      y0 = v[1],
      z0 = v[2]
    const x1 = v[3] - x0,
      y1 = v[4] - y0,
      z1 = v[5] - z0,
      x2 = v[6] - x0,
      y2 = v[7] - y0,
      z2 = v[8] - z0
    const det = x1 * y2 - x2 * y1
    if (Math.abs(det) < 0.000001) continue
    const l = Math.max(0, Math.ceil(Math.min(x0, v[3], v[6]))),
      r = Math.min(W - 1, Math.floor(Math.max(x0, v[3], v[6])))
    const t = Math.max(0, Math.ceil(Math.min(y0, v[4], v[7]))),
      b = Math.min(H - 1, Math.floor(Math.max(y0, v[4], v[7])))
    if (l > r || t > b) continue
    budget -= (r - l + 1) * (b - t + 1)
    if (budget < 0) return null
    const dx = y2 / det,
      dy = -x2 / det,
      ex = -y1 / det,
      ey = x1 / det
    let R, G, B
    if (surface) {
      const normal = unit([-(dx * z1 + ex * z2), -(dy * z1 + ey * z2), 1])
      const diffuse = Math.max(0, dot(normal, key))
      const value = 0.5 + 0.57 * diffuse + 0.21 * Math.max(0, normal[0])
      const highlight = diffuse * diffuse * 38
      R = gain[0] * value + highlight
      G = gain[1] * value + highlight
      B = gain[2] * value + highlight
    }
    for (let y = t; y <= b; y++) {
      let u = (l - x0) * dx + (y - y0) * dy,
        w = (l - x0) * ex + (y - y0) * ey
      for (let x = l; x <= r; x++, u += dx, w += ex) {
        if (u < -0.00001 || w < -0.00001 || u + w > 1.00001) continue
        const k = y * W + x,
          z = z0 + u * z1 + w * z2
        if (z <= depth[k]) continue
        depth[k] = z
        if (surface) {
          pixels[k * 4] = R
          pixels[k * 4 + 1] = G
          pixels[k * 4 + 2] = B
          pixels[k * 4 + 3] = 255
        }
      }
    }
  }
  return depth
}

function contact({ size, points }) {
  const n = 192,
    [w, d] = size
  if (!w || !d) return null
  const depth = rasterize(
    points,
    n,
    n,
    n / 2,
    n / 2,
    [(n * 0.8) / w, 0, 0],
    [0, (-n * 0.8) / d, 0],
    [0, 0, -1],
  )
  if (!depth) return null
  let alpha = depth.map((v) => Math.exp((7 * v) / Math.max(w, d)) * 228)
  const c = document.createElement('canvas'),
    ctx = c.getContext('2d')
  c.width = c.height = n
  const img = ctx.createImageData(n, n)
  // Multiple box blurs approximate a tight and a diffuse shadow. CSS blur
  // filters on a canvas are not consistently supported across Safari versions.
  function blur(radius) {
    for (const step of [1, n]) {
      const buf = new Float32Array(n * n)
      for (let i = 0; i < n; i++) {
        let sum = 0
        for (let j = -radius; j < n; j++) {
          const k = i * (step === 1 ? n : 1) + j * step
          if (j + radius < n) sum += alpha[k + radius * step]
          if (j > radius) sum -= alpha[k - (radius + 1) * step]
          if (j >= 0) buf[k] = sum / (2 * radius + 1)
        }
      }
      alpha = buf
    }
  }
  blur(3)
  blur(3)
  const tight = alpha
  blur(12)
  blur(12)
  for (let i = 0; i < alpha.length; i++) img.data[i * 4 + 3] = 0.45 * tight[i] + 0.69 * alpha[i]
  ctx.putImageData(img, 0, 0)
  return c
}

function fallback(ctx, camera) {
  const { points, right, up, eye, w, h, x, y, s, tint } = camera
  const canvas = document.createElement('canvas')
  const ratio = Math.min(2, Math.sqrt(500000 / (w * h)))
  canvas.width = Math.round(w * ratio)
  canvas.height = Math.round(h * ratio)
  const c = canvas.getContext('2d'),
    frame = c.createImageData(canvas.width, canvas.height)
  const depth = rasterize(
    points,
    canvas.width,
    canvas.height,
    x * ratio,
    y * ratio,
    times(right, s * ratio),
    times(up, -s * ratio),
    times(eye, s * ratio),
    { pixels: frame.data, tint },
  )
  if (!depth) return false
  c.putImageData(frame, 0, 0)
  ctx.drawImage(canvas, 0, 0, w, h)
  return true
}

export function mountModel(container, url, options = {}) {
  const opts = { rotate: [0, 0, 0], scale: 1, ...options }
  let source,
    model,
    shadow,
    plate,
    gpu,
    referenceScale,
    appliedRotation,
    loading = true,
    dead = false
  const stageUI = stage(container, true, paint, options.onFace)
  const note = document.createElement('span')
  Object.assign(note.style, {
    position: 'absolute',
    top: '45%',
    left: '50%',
    transform: 'translate(-50%,-50%)',
    color: '#fafafa',
    background: '#15191ede',
    borderRadius: '10px',
    padding: '.65rem .9rem',
    fontSize: '13px',
    textAlign: 'center',
  })
  note.setAttribute('role', 'status')
  note.textContent = 'Loading preview…'
  stageUI.box.append(note)
  const canvas = document.createElement('canvas')
  // This preview renders only on demand. Preserve the last frame so WebKit
  // composites the model with the current bed on first load and after gestures.
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: false, preserveDrawingBuffer: true })
  const disableGPU = () => {
    gpu?.dispose()
    gpu = null
    canvas.remove()
    if (!dead) stageUI.invalidate()
  }
  if (gl) {
    try {
      gpu = gpuRenderer(canvas, gl)
      stageUI.addCanvas(canvas)
      canvas.addEventListener('webglcontextlost', disableGPU, { once: true })
    } catch {
      disableGPU()
    }
  }
  const factor = () => (Number.isFinite(+opts.scale) && +opts.scale > 0 ? +opts.scale : 1)
  const bounds = () => (model ? times(model.size, factor()) : null)
  function update(delta = {}) {
    if (dead) return
    Object.assign(opts, delta)
    const w = dimension(opts.width),
      d = dimension(opts.depth)
    if (!plate || w !== plate.w || d !== plate.d) plate = sheet(w, d)
    if (source && (!model || appliedRotation !== String(opts.rotate))) {
      appliedRotation = String(opts.rotate)
      referenceScale ??= factor()
      model = orient(source, opts.rotate ?? [0, 0, 0], model?.points)
      shadow = contact(model)
    }
    stageUI.invalidate()
  }
  function paint(ctx, w, h, state) {
    const { yaw, pitch, zoom, whole } = state
    const u = Math.cos(yaw),
      v = Math.sin(yaw),
      cp = Math.cos(pitch),
      sp = Math.sin(pitch)
    const right = [u, v, 0],
      up = [-v * sp, u * sp, cp],
      eye = [v * cp, -u * cp, sp]
    const [sx, sy, sz] = bounds() || [0, 0, 0]
    const span = (axis, a, b) => Math.abs(axis[0]) * a + Math.abs(axis[1]) * b
    const bedX = span(right, plate.w + 24, plate.d + 24),
      bedY = span(up, plate.w + 24, plate.d + 24)
    const mx = span(right, sx, sy),
      my = span(up, sx, sy)
    const top = my * 0.5 + cp * sz,
      bottom = my * 0.5
    const availableW = w * 0.93,
      availableH = h * 0.9
    const limit = Math.min(
      availableW / Math.max(mx, bedX),
      availableH / (Math.max(top, bedY / 2) + Math.max(bottom, bedY / 2)),
    )
    // Fit small objects once at their original scale. Changing print scale must
    // visibly change the model size, even when it is much smaller than the bed.
    const objectFit = Math.min(availableW / Math.max(mx, 0.0001), availableH / Math.max(top + bottom, 0.0001))
    const detail = model ? objectFit * Math.min(0.98, (0.53 * factor()) / referenceScale) : 0
    const px = (whole ? limit : Math.max(limit, detail)) * zoom
    const blend = whole ? 0 : clamp((detail / limit - 0.9) * 2, 0, 1)
    const fullCenter = (Math.max(top, bedY / 2) - Math.max(bottom, bedY / 2)) * 0.5
    const center = fullCenter + (cp * sz * 0.5 - fullCenter) * blend
    const x = w / 2 + state.x,
      y = h / 2 + state.y + center * px
    // Hide the separate bed canvas too. Some compositors retain its last grid
    // during a drag. The fallback draws the model into this same canvas.
    ctx.canvas.hidden = !!gpu && pitch <= 0
    if (pitch > 0) drawSheet(ctx, plate, x, y, px, right, up, shadow, [sx, sy])
    if (!model) return
    const params = { ...model, w, h, x, y, s: px * factor(), right, up, eye, tint: rgb(opts.color) }
    if (gpu) {
      // Only increase supersampling on low-DPI displays.
      const ratio = Math.min(
        Math.max(2, devicePixelRatio),
        Math.sqrt(2_000_000 / (w * h)),
        4096 / Math.max(w, h),
      )
      const width = Math.round(w * ratio),
        height = Math.round(h * ratio)
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width
        canvas.height = height
      }
      try {
        gpu.draw(params)
      } catch {
        disableGPU()
      }
    }
    if (!gpu && !loading) {
      note.hidden = fallback(ctx, params)
      if (!note.hidden) note.textContent = 'This mesh needs a device with WebGL.'
    }
  }
  const controller = new AbortController()
  async function load() {
    try {
      const response = await fetch(url, { signal: controller.signal, credentials: 'same-origin' })
      if (!response.ok) throw Error('Preview unavailable')
      const data = await positions(response)
      if (dead) return false
      source = data
      update()
      loading = false
      note.hidden = true
      return true
    } catch (error) {
      if (!dead) note.textContent = 'Preview unavailable. Check the model and try again.'
      return false
    }
  }
  function dispose() {
    if (dead) return
    dead = true
    controller.abort()
    disableGPU()
    gl?.getExtension('WEBGL_lose_context')?.loseContext()
    stageUI.dispose()
    source = model = plate = shadow = null
    canvas.width = canvas.height = 1
  }
  update()
  const { zoom, reset, fitBed, view } = stageUI
  return { ready: load(), update, reset, zoom, fitBed, view, bounds, dispose }
}

export function mountLayer(container, options = {}) {
  let plate,
    lines,
    overflow,
    initial,
    extent,
    dead = false
  const opts = { ...options }
  const stageUI = stage(container, false, paint, options.onFace)
  const note = document.createElement('span')
  Object.assign(note.style, {
    position: 'absolute',
    bottom: '4px',
    left: '50%',
    transform: 'translateX(-50%)',
    color: '#f9d398',
    background: '#201c18ee',
    borderRadius: '6px',
    padding: '3px 6px',
    fontSize: '11px',
    textAlign: 'center',
    width: 'max-content',
    maxWidth: '95%',
  })
  note.setAttribute('role', 'status')
  note.hidden = true
  stageUI.box.append(note)
  function update(delta = {}) {
    if (dead) return
    Object.assign(opts, delta)
    const w = dimension(opts.width),
      d = dimension(opts.depth)
    if (!plate || w !== plate.w || d !== plate.d) {
      plate = sheet(w, d)
      initial = null
    }
    lines = new Path2D()
    overflow = new Path2D()
    let x0 = Infinity,
      x1 = -Infinity,
      y0 = Infinity,
      y1 = -Infinity
    let outside = false
    for (const [x, y, u, v] of opts.segments || []) {
      if (!Number.isFinite(x + y + u + v)) continue
      x0 = Math.min(x0, x, u)
      x1 = Math.max(x1, x, u)
      y0 = Math.min(y0, y, v)
      y1 = Math.max(y1, y, v)
      const off = Math.min(x, u) < 0 || Math.max(x, u) > w || Math.min(y, v) < 0 || Math.max(y, v) > d
      const path = off ? overflow : lines
      if (off) outside = true
      path.moveTo(x, y)
      path.lineTo(u, v)
    }
    if (x0 <= x1) {
      if (!initial) initial = { x0, x1, y0, y1 }
      // Never zoom in while the slider is moving. Relative motion between
      // successive layers stays meaningful as parts taper or disappear.
      initial.x0 = Math.min(initial.x0, x0)
      initial.x1 = Math.max(initial.x1, x1)
      initial.y0 = Math.min(initial.y0, y0)
      initial.y1 = Math.max(initial.y1, y1)
      extent = initial
    } else extent = null
    note.textContent = [outside && 'Red paths extend past the bed', opts.simplified && 'Simplified preview']
      .filter(Boolean)
      .join(' · ')
    note.hidden = !note.textContent
    stageUI.invalidate()
  }
  function paint(ctx, w, h, state) {
    const bedFit = Math.min(w / (plate.w + 24), h / (plate.d + 24)) * 0.95
    let cx = plate.w / 2,
      cy = plate.d / 2,
      fit = bedFit
    if (extent && !state.whole) {
      const { x0, x1, y0, y1 } = extent
      fit = Math.max(bedFit, 0.77 * Math.min(w / Math.max(4, x1 - x0), h / Math.max(4, y1 - y0)))
      cx = (x0 + x1) * 0.5
      cy = (y0 + y1) * 0.5
    }
    // Looking up from the front reverses Y, just like the model's bottom view.
    const below = state.pitch < 0
    const px = fit * state.zoom,
      screenY = below ? px : -px,
      originX = w / 2 + state.x - px * cx,
      originY = h / 2 + state.y - screenY * cy
    if (!below) {
      drawSheet(
        ctx,
        plate,
        originX + (px * plate.w) / 2,
        originY - (px * plate.d) / 2,
        px,
        [1, 0, 0],
        [0, 1, 0],
      )
    }
    ctx.save()
    ctx.translate(originX, originY)
    ctx.scale(px, screenY)
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    const diameter = clamp(+opts.lineWidth || 0.42, 0.05, 2)
    ctx.lineWidth = Math.max(0.75 / px, diameter)
    ctx.strokeStyle = '#f87924'
    ctx.stroke(lines)
    if (diameter * px > 1.45) {
      ctx.lineWidth = diameter * 0.38
      ctx.strokeStyle = '#ffbe61'
      ctx.stroke(lines)
    }
    ctx.lineWidth = Math.max(1.25 / px, diameter)
    ctx.strokeStyle = '#ff4254'
    ctx.stroke(overflow)
    ctx.restore()
  }
  update()
  const { reset, fitBed, zoom, view } = stageUI
  return {
    update,
    reset,
    fitBed,
    zoom,
    view,
    dispose() {
      dead = true
      stageUI.dispose()
      plate = lines = overflow = initial = extent = opts.segments = null
    },
  }
}
