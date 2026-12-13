<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { fx } from './fx'

const cv = ref(null)
const red = ref(false)
const R = Math.random
const TAU = Math.PI * 2
const still = matchMedia('(prefers-reduced-motion: reduce)').matches
const N = innerWidth < 800 ? 1700 : (navigator.hardwareConcurrency || 8) <= 4 ? 2200 : 3000
const HUE = { ok: 158, warn: 40, bad: 345, idle: 235 }
const stars = Array.from({ length: 140 }, () => [R(), R(), R()])
const P = Array.from({ length: N }, () => ({ x: R() * innerWidth, y: R() * innerHeight, vx: 0, vy: 0 }))
let g, W, H, raf = 0, mx = -999, my = -999, pulse = 0, T = [], HU = null

function size() {
  const d = Math.min(devicePixelRatio, 2)
  W = innerWidth
  H = innerHeight
  cv.value.width = W * d
  cv.value.height = H * d
  g.setTransform(d, 0, 0, d, 0, 0)
  if (still) draw(0)
}

function sample(paint) {
  const c = document.createElement('canvas')
  c.width = c.height = 300
  const x = c.getContext('2d')
  x.fillStyle = x.strokeStyle = '#fff'
  paint(x)
  const d = x.getImageData(0, 0, 300, 300).data
  const p = []
  for (let y = 0; y < 300; y += 3) for (let X = 0; X < 300; X += 3) if (d[(y * 300 + X) * 4 + 3] > 128) p.push([X / 150 - 1, y / 150 - 1])
  if (!p.length) return null
  return Array.from({ length: N }, () => {
    const q = p[(R() * p.length) | 0]
    return [q[0] + R() * 0.015, q[1] + R() * 0.015, (R() - 0.5) * 0.2]
  })
}

function sphere() {
  return Array.from({ length: N }, (_, i) => {
    const y = 1 - (2 * i) / (N - 1)
    const r = Math.sqrt(1 - y * y)
    const a = i * 2.39996
    return [Math.cos(a) * r, y, Math.sin(a) * r]
  })
}

function blob(cx, cy, r) {
  const u = R() * 2 - 1
  const a = R() * TAU
  const q = Math.sqrt(1 - u * u) * r
  return [cx + Math.cos(a) * q, cy + u * r, Math.sin(a) * q]
}

function build() {
  HU = null
  const s = fx.shape
  if (s === 'ring') {
    T = Array.from({ length: N }, (_, i) => {
      const a = (i / N) * TAU - TAU / 4
      const r = 0.9 + (R() - 0.5) * 0.16
      return [Math.cos(a) * r, Math.sin(a) * r, (R() - 0.5) * 0.12]
    })
  } else if (s === 'lock') {
    T = sample((x) => {
      x.fillRect(60, 135, 180, 135)
      x.lineWidth = 28
      x.beginPath()
      x.moveTo(95, 140)
      x.lineTo(95, 95)
      x.arc(150, 95, 55, Math.PI, 0)
      x.lineTo(205, 140)
      x.stroke()
    })
  } else if (s === 'score') {
    T = sample((x) => {
      x.font = '700 118px Unbounded, sans-serif'
      x.textAlign = 'center'
      x.textBaseline = 'middle'
      x.fillText(fx.text || '0%', 150, 150, 290)
    })
  } else if (s === 'net') {
    const k = Math.max(3, fx.nodes.length)
    const st = Array.from({ length: k }, (_, j) => fx.nodes[j] || 'idle')
    const pos = st.map((_, j) => [Math.cos(-Math.PI / 2 + (TAU * j) / k) * 0.82, Math.sin(-Math.PI / 2 + (TAU * j) / k) * 0.72])
    const hubN = Math.floor(N * 0.18)
    const per = Math.floor((N * 0.5) / k)
    HU = new Array(N)
    T = Array.from({ length: N }, (_, i) => {
      if (i < hubN) {
        HU[i] = 215
        return blob(0, 0, 0.2)
      }
      const j = Math.floor((i - hubN) / per)
      if (j < k) {
        HU[i] = HUE[st[j]]
        return blob(pos[j][0], pos[j][1], 0.11)
      }
      const s2 = i % k
      HU[i] = HUE[st[s2]]
      return [0, 0, 0, pos[s2][0], pos[s2][1]]
    })
  }
  if (!T || s === 'sphere' || (s !== 'net' && s !== 'ring' && !T.length)) T = sphere()
}

function kick() {
  const w = still ? 0 : fx.calm ? 12 : 34
  P.forEach((p) => {
    p.vx += (R() - 0.5) * w
    p.vy += (R() - 0.5) * w
  })
}

function draw(ms) {
  const t = still ? 0 : ms / 1000
  const wide = W > 800
  const calm = fx.calm
  const dockOn = fx.dock && wide
  const boost = fx.boost && !calm
  const ck = dockOn ? Math.min(W * 0.075, 84) : 0
  const cx = dockOn ? W - W * 0.06 - ck - 8 : W * (wide ? 0.72 : 0.5)
  const cy = dockOn ? 78 + ck + 4 : H * (wide ? 0.5 : 0.2)
  const k = (dockOn ? Math.min(W * 0.075, 84) : Math.min(W * (wide ? 0.23 : 0.34), H * (wide ? 0.36 : 0.17))) * (1 + 0.05 * pulse)
  pulse *= 0.94
  g.globalCompositeOperation = 'source-over'
  g.clearRect(0, 0, W, H)
  g.fillStyle = '#8890c8'
  stars.forEach(([x, y, z]) => g.fillRect((x * W + t * z * 12) % W, y * H, z * 1.6, z * 1.6))
  g.globalCompositeOperation = 'lighter'
  const sh = fx.shape
  const spin = sh === 'sphere' ? t * (calm ? 0.1 : 0.28) : sh === 'ring' ? 0 : Math.sin(t * 0.6) * 0.3
  const co = Math.cos(spin)
  const si = Math.sin(spin)
  const ks = calm ? 0.009 : 0.014
  const dm = calm ? 0.9 : 0.86
  const am = calm ? 0.5 : dockOn ? 0.75 : boost ? 1.3 : 1
  const rp = calm ? 0.4 : 1
  P.forEach((p, i) => {
    const q = T[i]
    const X = q[0] * co + q[2] * si
    const Z = q[2] * co - q[0] * si
    const s = 3 / (3 - Z)
    let tx = cx + X * k * s
    let ty = cy + q[1] * k * s
    if (q.length > 3) {
      const u = (i / 800 + t * 0.35) % 1
      tx = cx + (q[0] + (q[3] - q[0]) * u) * k
      ty = cy + (q[1] + (q[4] - q[1]) * u) * k
    }
    const dx = p.x - mx
    const dy = p.y - my
    const d = dx * dx + dy * dy
    if (d < 9000) {
      const f = ((9000 - d) / 9000) * 3 * rp
      const l = Math.sqrt(d) || 1
      p.vx += (dx / l) * f
      p.vy += (dy / l) * f
    }
    if (still) {
      p.x = tx
      p.y = ty
    } else {
      p.vx = (p.vx + (tx - p.x) * ks) * dm
      p.vy = (p.vy + (ty - p.y) * ks) * dm
      p.x += p.vx
      p.y += p.vy
    }
    const spent = sh === 'ring' && i / N > fx.frac
    const hue = HU ? HU[i] : sh === 'lock' ? 340 + (i % 25) : 190 + (i % 90) + Z * 20
    if (calm && i % 5 > 2) return
    g.fillStyle = 'hsl(' + hue + ' 100% ' + (spent ? 25 : boost ? 72 : 66) + '%)'
    g.globalAlpha = Math.min(1, (0.55 + 0.4 * Math.max(0, Z)) * am)
    const r = (calm ? 1.5 : boost ? 2.3 : dockOn ? 1.4 : 1.8) * s
    g.fillRect(p.x, p.y, r, r)
  })
  g.globalAlpha = 1
}

function loop(ms) {
  draw(ms)
  raf = requestAnimationFrame(loop)
}

function onMove(e) {
  mx = e.clientX
  my = e.clientY
}

function onDown(e) {
  if (still || (e.target.closest && e.target.closest('input,textarea,select'))) return
  P.forEach((p) => {
    const dx = p.x - e.clientX
    const dy = p.y - e.clientY
    const d = dx * dx + dy * dy
    if (d < 70000) {
      const l = Math.sqrt(d) || 1
      const f = (1 - d / 70000) * 16
      p.vx += (dx / l) * f
      p.vy += (dy / l) * f
    }
  })
}

function onVis() {
  cancelAnimationFrame(raf)
  if (!document.hidden && !still) raf = requestAnimationFrame(loop)
}

watch(() => fx.shape + '|' + fx.text + '|' + fx.nodes.join(), () => {
  build()
  kick()
  red.value = fx.shape === 'lock'
  if (still) draw(0)
})
watch(() => fx.bump, () => { pulse = 1 })
watch(() => [fx.frac, fx.calm], () => { if (still) draw(0) })

onMounted(() => {
  g = cv.value.getContext('2d')
  size()
  build()
  red.value = fx.shape === 'lock'
  window.addEventListener('resize', size)
  window.addEventListener('pointermove', onMove, { passive: true })
  window.addEventListener('pointerdown', onDown, { passive: true })
  document.addEventListener('visibilitychange', onVis)
  if (document.fonts) document.fonts.load('700 118px Unbounded').then(() => { if (fx.shape === 'score') build() })
  if (still) draw(0)
  else raf = requestAnimationFrame(loop)
})

onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  window.removeEventListener('resize', size)
  window.removeEventListener('pointermove', onMove)
  window.removeEventListener('pointerdown', onDown)
  document.removeEventListener('visibilitychange', onVis)
})
</script>

<template>
  <div class="glow" :class="{ red: red }"></div>
  <canvas ref="cv" class="fx" aria-hidden="true"></canvas>
</template>
