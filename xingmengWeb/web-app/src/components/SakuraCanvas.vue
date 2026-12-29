<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { appStore } from '../stores/app'

const route = useRoute()
const canvasRef = ref<HTMLCanvasElement | null>(null)
const active = computed(() => appStore.theme === 'sakura')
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

const COLORS = [
  'rgba(255, 198, 217, 0.92)',
  'rgba(255, 222, 234, 0.90)',
  'rgba(247, 162, 193, 0.85)',
  'rgba(255, 238, 244, 0.88)',
  'rgba(240, 134, 173, 0.78)',
]

let rafId = 0
let petals: Petal[] = []
let lastTs = 0
let reducedMotion = false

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
    color: COLORS[Math.floor(Math.random() * COLORS.length)],
    layer,
  }
}

function drawPetal(ctx: CanvasRenderingContext2D, p: Petal, scaleMul: number) {
  const s = p.size
  const squeeze = 0.45 + 0.55 * Math.abs(Math.cos(p.tilt))
  ctx.save()
  ctx.translate(p.x, p.y)
  ctx.rotate(p.rot)
  ctx.scale(1, squeeze)
  ctx.globalAlpha = p.alpha * scaleMul

  // Organic notched cherry blossom petal silhouette
  const grad = ctx.createLinearGradient(-s, -s * 0.6, s, s * 0.6)
  grad.addColorStop(0, p.color)
  grad.addColorStop(1, 'rgba(255, 248, 251, 0.96)')
  ctx.fillStyle = grad

  ctx.beginPath()
  ctx.moveTo(0, s * 0.72)
  ctx.bezierCurveTo(-s * 0.78, s * 0.35, -s * 0.85, -s * 0.45, -s * 0.18, -s * 0.82)
  // Signature sakura top notch
  ctx.lineTo(0, -s * 0.56)
  ctx.lineTo(s * 0.18, -s * 0.82)
  ctx.bezierCurveTo(s * 0.85, -s * 0.45, s * 0.78, s * 0.35, 0, s * 0.72)
  ctx.closePath()
  ctx.fill()

  ctx.restore()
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

  const targetCount = w < 760 ? 18 : 34
  petals = Array.from({ length: targetCount }, () => createPetal(w, h, true))
}

function step(ts: number) {
  if (!active.value) {
    rafId = 0
    return
  }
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
  const dimFactor = isImmersive.value ? 0.38 : 1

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
    drawPetal(ctx, p, dimFactor)
  }

  if (!reducedMotion) {
    rafId = requestAnimationFrame(step)
  }
}

function startLoop() {
  stopLoop()
  if (!active.value) return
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
  if (active.value) initCanvas()
}

function onVisChange() {
  if (!active.value) return
  if (document.hidden) stopLoop()
  else startLoop()
}

watch(active, (val) => {
  if (val) setTimeout(startLoop, 20)
  else stopLoop()
})

onMounted(() => {
  reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches || false
  window.addEventListener('resize', onResize, { passive: true })
  document.addEventListener('visibilitychange', onVisChange)
  if (active.value) startLoop()
})

onBeforeUnmount(() => {
  stopLoop()
  window.removeEventListener('resize', onResize)
  document.removeEventListener('visibilitychange', onVisChange)
})
</script>

<template>
  <canvas v-if="active" ref="canvasRef" class="sakura-canvas" aria-hidden="true"></canvas>
</template>
