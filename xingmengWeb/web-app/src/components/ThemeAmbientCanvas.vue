<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { appStore } from '../stores/app'

const route = useRoute()
const canvasRef = ref<HTMLCanvasElement | null>(null)
const theme = computed(() => appStore.theme)
const isImmersive = computed(() => route.name === 'chat' || route.name === 'stage')

interface Petal {
  x: number
  y: number
  size: number
  speedY: number
  speedX: number
  swayAmp: number
  swayFreq: number
  swayPhase: number
  rot: number
  rotSpeed: number
  tilt: number
  tiltSpeed: number
  alpha: number
  color: string
  layer: number
}

interface StarMote {
  x: number
  y: number
  r: number
  vx: number
  vy: number
  phase: number
  twinkleSpeed: number
  baseAlpha: number
  hue: 'blue' | 'gold' | 'white'
}

interface Meteor {
  x: number
  y: number
  vx: number
  vy: number
  len: number
  life: number
  maxLife: number
}

interface SunMote {
  x: number
  y: number
  r: number
  vx: number
  vy: number
  phase: number
  freq: number
  alpha: number
  warm: boolean
}

const SAKURA_COLORS = [
  'rgba(255, 198, 217, 0.92)',
  'rgba(255, 222, 234, 0.90)',
  'rgba(247, 162, 193, 0.85)',
  'rgba(255, 238, 244, 0.88)',
  'rgba(240, 134, 173, 0.78)',
]

let rafId = 0
let lastTs = 0
let reducedMotion = false
let petals: Petal[] = []
let stars: StarMote[] = []
let meteors: Meteor[] = []
let meteorCooldown = 3.2
let sunMotes: SunMote[] = []

function createPetal(w: number, h: number, randomY: boolean): Petal {
  const layer = Math.random() < 0.25 ? 2 : Math.random() < 0.65 ? 1 : 0
  const sizeBase = layer === 2 ? 12 + Math.random() * 6 : layer === 1 ? 8 + Math.random() * 4.5 : 5.5 + Math.random() * 3
  return {
    x: Math.random() * (w + 120) - 60,
    y: randomY ? Math.random() * h : -24 - Math.random() * 60,
    size: sizeBase,
    speedY: (layer === 2 ? 36 : layer === 1 ? 26 : 18) + Math.random() * 14,
    speedX: -12 - Math.random() * 18,
    swayAmp: 14 + Math.random() * 24,
    swayFreq: 0.7 + Math.random() * 0.9,
    swayPhase: Math.random() * Math.PI * 2,
    rot: Math.random() * Math.PI * 2,
    rotSpeed: (Math.random() - 0.5) * 1.4,
    tilt: Math.random() * Math.PI * 2,
    tiltSpeed: 0.9 + Math.random() * 1.2,
    alpha: layer === 2 ? 0.68 : layer === 1 ? 0.56 : 0.42,
    color: SAKURA_COLORS[Math.floor(Math.random() * SAKURA_COLORS.length)],
    layer,
  }
}

function createStar(w: number, h: number): StarMote {
  const rPick = Math.random()
  return {
    x: Math.random() * w,
    y: Math.random() * h,
    r: rPick < 0.16 ? 2.1 + Math.random() * 1.2 : 0.9 + Math.random() * 1.1,
    vx: (Math.random() - 0.5) * 7,
    vy: -4 - Math.random() * 10,
    phase: Math.random() * Math.PI * 2,
    twinkleSpeed: 1.1 + Math.random() * 2.2,
    baseAlpha: rPick < 0.16 ? 0.65 : 0.42,
    hue: rPick < 0.25 ? 'gold' : rPick < 0.72 ? 'blue' : 'white',
  }
}

function spawnMeteor(w: number, h: number): Meteor {
  const startX = w * (0.35 + Math.random() * 0.65)
  const startY = Math.random() * h * 0.32
  const speed = 520 + Math.random() * 220
  return {
    x: startX,
    y: startY,
    vx: -speed * 0.84,
    vy: speed * 0.54,
    len: 88 + Math.random() * 64,
    life: 0,
    maxLife: 0.75 + Math.random() * 0.45,
  }
}

function createSunMote(w: number, h: number): SunMote {
  const big = Math.random() < 0.22
  return {
    x: Math.random() * w,
    y: Math.random() * h,
    r: big ? 10 + Math.random() * 14 : 2.2 + Math.random() * 3.8,
    vx: 6 + Math.random() * 10,
    vy: -5 - Math.random() * 9,
    phase: Math.random() * Math.PI * 2,
    freq: 0.5 + Math.random() * 0.8,
    alpha: big ? 0.14 + Math.random() * 0.1 : 0.32 + Math.random() * 0.25,
    warm: Math.random() < 0.62,
  }
}

function drawPetal(ctx: CanvasRenderingContext2D, p: Petal, dimMul: number) {
  const s = p.size
  const squeeze = 0.45 + 0.55 * Math.abs(Math.cos(p.tilt))
  ctx.save()
  ctx.translate(p.x, p.y)
  ctx.rotate(p.rot)
  ctx.scale(1, squeeze)
  ctx.globalAlpha = p.alpha * dimMul

  const grad = ctx.createLinearGradient(-s, -s * 0.6, s, s * 0.6)
  grad.addColorStop(0, p.color)
  grad.addColorStop(1, 'rgba(255, 248, 251, 0.96)')
  ctx.fillStyle = grad

  ctx.beginPath()
  ctx.moveTo(0, s * 0.72)
  ctx.bezierCurveTo(-s * 0.78, s * 0.35, -s * 0.85, -s * 0.45, -s * 0.18, -s * 0.82)
  ctx.lineTo(0, -s * 0.56)
  ctx.lineTo(s * 0.18, -s * 0.82)
  ctx.bezierCurveTo(s * 0.85, -s * 0.45, s * 0.78, s * 0.35, 0, s * 0.72)
  ctx.closePath()
  ctx.fill()
  ctx.restore()
}

function drawDarkFrame(ctx: CanvasRenderingContext2D, w: number, h: number, dt: number, dimMul: number) {
  for (const s of stars) {
    if (!reducedMotion) {
      s.phase += s.twinkleSpeed * dt
      s.x += s.vx * dt
      s.y += s.vy * dt
      if (s.y < -12) {
        s.y = h + 10
        s.x = Math.random() * w
      }
      if (s.x < -12) s.x = w + 10
      if (s.x > w + 12) s.x = -10
    }
    const tw = 0.45 + 0.55 * Math.sin(s.phase)
    const alpha = s.baseAlpha * tw * dimMul
    const rgb = s.hue === 'gold' ? '255, 224, 172' : s.hue === 'blue' ? '131, 223, 255' : '235, 244, 255'

    ctx.save()
    ctx.globalAlpha = alpha
    if (s.r > 2) {
      // Soft halo starlight mote
      const g = ctx.createRadialGradient(s.x, s.y, 0, s.x, s.y, s.r * 3.4)
      g.addColorStop(0, `rgba(${rgb}, 0.95)`)
      g.addColorStop(0.45, `rgba(${rgb}, 0.32)`)
      g.addColorStop(1, `rgba(${rgb}, 0)`)
      ctx.fillStyle = g
      ctx.beginPath()
      ctx.arc(s.x, s.y, s.r * 3.4, 0, Math.PI * 2)
      ctx.fill()
    } else {
      ctx.fillStyle = `rgb(${rgb})`
      ctx.beginPath()
      ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2)
      ctx.fill()
    }
    ctx.restore()
  }

  // Occasional subtle shooting star in dark starlight mode
  if (!reducedMotion && !isImmersive.value) {
    meteorCooldown -= dt
    if (meteorCooldown <= 0 && meteors.length < 2) {
      meteors.push(spawnMeteor(w, h))
      meteorCooldown = 4.2 + Math.random() * 5.2
    }
    for (let i = meteors.length - 1; i >= 0; i--) {
      const m = meteors[i]
      m.life += dt
      m.x += m.vx * dt
      m.y += m.vy * dt
      const progress = m.life / m.maxLife
      if (progress >= 1) {
        meteors.splice(i, 1)
        continue
      }
      const fade = Math.sin(progress * Math.PI) * 0.72 * dimMul
      const tailX = m.x - (m.vx / Math.hypot(m.vx, m.vy)) * m.len
      const tailY = m.y - (m.vy / Math.hypot(m.vx, m.vy)) * m.len
      const g = ctx.createLinearGradient(m.x, m.y, tailX, tailY)
      g.addColorStop(0, `rgba(235, 248, 255, ${fade})`)
      g.addColorStop(0.35, `rgba(131, 223, 255, ${fade * 0.65})`)
      g.addColorStop(1, 'rgba(131, 223, 255, 0)')
      ctx.save()
      ctx.strokeStyle = g
      ctx.lineWidth = 1.6
      ctx.lineCap = 'round'
      ctx.beginPath()
      ctx.moveTo(m.x, m.y)
      ctx.lineTo(tailX, tailY)
      ctx.stroke()
      ctx.restore()
    }
  }
}

function drawLightFrame(ctx: CanvasRenderingContext2D, w: number, h: number, dt: number, dimMul: number) {
  // Subtle diagonal sunlit beam wash at top-right corner
  const beam = ctx.createRadialGradient(w * 0.88, -h * 0.08, 20, w * 0.85, h * 0.1, Math.max(w, h) * 0.55)
  beam.addColorStop(0, `rgba(255, 232, 182, ${0.22 * dimMul})`)
  beam.addColorStop(0.45, `rgba(186, 228, 255, ${0.1 * dimMul})`)
  beam.addColorStop(1, 'rgba(255, 255, 255, 0)')
  ctx.fillStyle = beam
  ctx.fillRect(0, 0, w, h)

  for (const m of sunMotes) {
    if (!reducedMotion) {
      m.phase += m.freq * dt
      m.x += (m.vx + Math.sin(m.phase) * 8) * dt
      m.y += m.vy * dt
      if (m.y < -30 || m.x > w + 30) {
        m.x = Math.random() * w * 0.85 - 20
        m.y = h + 20 + Math.random() * 40
      }
    }
    const pulse = 0.65 + 0.35 * Math.sin(m.phase)
    const rgb = m.warm ? '245, 184, 88' : '96, 178, 238'
    const g = ctx.createRadialGradient(m.x, m.y, 0, m.x, m.y, m.r * 2.2)
    g.addColorStop(0, `rgba(${rgb}, ${m.alpha * pulse * dimMul})`)
    g.addColorStop(0.55, `rgba(${rgb}, ${m.alpha * 0.35 * pulse * dimMul})`)
    g.addColorStop(1, `rgba(${rgb}, 0)`)
    ctx.fillStyle = g
    ctx.beginPath()
    ctx.arc(m.x, m.y, m.r * 2.2, 0, Math.PI * 2)
    ctx.fill()
  }
}

function drawSakuraFrame(ctx: CanvasRenderingContext2D, w: number, h: number, dt: number, dimMul: number) {
  for (const p of petals) {
    if (!reducedMotion) {
      p.swayPhase += p.swayFreq * dt
      p.y += p.speedY * dt
      p.x += (p.speedX + Math.sin(p.swayPhase) * p.swayAmp) * dt
      p.rot += p.rotSpeed * dt
      p.tilt += p.tiltSpeed * dt
      if (p.y > h + 30 || p.x < -80) {
        Object.assign(p, createPetal(w, h, false))
        if (Math.random() < 0.35) {
          p.x = w + 20 + Math.random() * 40
          p.y = Math.random() * h * 0.55
        }
      }
    }
    drawPetal(ctx, p, dimMul)
  }
}

function initCanvas() {
  const canvas = canvasRef.value
  if (!canvas) return
  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  const w = window.innerWidth
  const h = window.innerHeight
  canvas.width = Math.floor(w * dpr)
  canvas.height = Math.floor(h * dpr)
  canvas.style.width = `${w}px`
  canvas.style.height = `${h}px`
  const ctx = canvas.getContext('2d')
  if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

  const compact = w < 760
  petals = Array.from({ length: compact ? 18 : 34 }, () => createPetal(w, h, true))
  stars = Array.from({ length: compact ? 28 : 54 }, () => createStar(w, h))
  sunMotes = Array.from({ length: compact ? 18 : 32 }, () => createSunMote(w, h))
  meteors = []
  meteorCooldown = 2.4
}

function step(ts: number) {
  const canvas = canvasRef.value
  if (!canvas) {
    rafId = 0
    return
  }
  const ctx = canvas.getContext('2d')
  if (!ctx) return

  const dt = lastTs ? Math.min(0.05, (ts - lastTs) / 1000) : 0.016
  lastTs = ts
  const w = window.innerWidth
  const h = window.innerHeight
  ctx.clearRect(0, 0, w, h)

  const dimMul = isImmersive.value ? 0.38 : 1
  if (theme.value === 'sakura') drawSakuraFrame(ctx, w, h, dt, dimMul)
  else if (theme.value === 'light') drawLightFrame(ctx, w, h, dt, dimMul)
  else drawDarkFrame(ctx, w, h, dt, dimMul)

  if (!reducedMotion) {
    rafId = requestAnimationFrame(step)
  }
}

function startLoop() {
  stopLoop()
  initCanvas()
  lastTs = 0
  rafId = requestAnimationFrame(step)
}

function stopLoop() {
  if (rafId) {
    cancelAnimationFrame(rafId)
    rafId = 0
  }
}

function onResize() {
  initCanvas()
}

function onVisChange() {
  if (document.hidden) stopLoop()
  else startLoop()
}

watch(theme, () => {
  initCanvas()
  if (reducedMotion) {
    lastTs = 0
    requestAnimationFrame(step)
  }
})

onMounted(() => {
  reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches || false
  window.addEventListener('resize', onResize, { passive: true })
  document.addEventListener('visibilitychange', onVisChange)
  startLoop()
})

onBeforeUnmount(() => {
  stopLoop()
  window.removeEventListener('resize', onResize)
  document.removeEventListener('visibilitychange', onVisChange)
})
</script>

<template>
  <canvas ref="canvasRef" class="sakura-canvas" aria-hidden="true"></canvas>
</template>
