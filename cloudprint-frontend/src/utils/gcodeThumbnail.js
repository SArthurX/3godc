import * as THREE from 'three'
import {
  BED_SIZE,
  EXTRUSION_WIDTH_MM,
  FALLBACK_STYLE,
  FEATURE_STYLES,
  FILAMENT_FRAGMENT_SHADER,
  FILAMENT_VERTEX_SHADER,
  SUPPORT_NAMES,
  buildUnitTubeGeometry,
  normalizeFilamentHex,
} from '../composables/useGcodeViewer.js'

const THUMB_SIZE = 384
const MAX_THUMB_SEGMENTS = 90000
const MAX_CACHE_ENTRIES = 120
const IDLE_DISPOSE_MS = 15000

const thumbCache = new Map() // key -> dataUrl | null
const inFlight = new Map() // key -> Promise<string | null>

let renderQueue = Promise.resolve()
let sharedRenderer = null
let idleTimer = null

const GCODE_JOB_RE = /^([A-Za-z0-9_-]{8,64})\.gcode$/i

/**
 * 從檔名擷取可用於 /api/v1/gcode/:jobId 的切片 job_id。
 */
export function extractJobIdFromFilename(filename) {
  const clean = String(filename || '').trim().split('/').pop() || ''
  const m = clean.match(GCODE_JOB_RE)
  return m ? m[1] : ''
}

/**
 * 從訂單物件擷取對應的切片 job_id（若無 .gcode 則回傳空字串）。
 */
export function extractJobIdFromOrder(order) {
  if (!order) return ''
  return (
    extractJobIdFromFilename(order.gcode_filename) ||
    extractJobIdFromFilename(order.filename) ||
    extractJobIdFromFilename(order.item?.filename) ||
    ''
  )
}

function getSharedRenderer() {
  if (idleTimer) {
    clearTimeout(idleTimer)
    idleTimer = null
  }
  if (!sharedRenderer) {
    const canvas = document.createElement('canvas')
    canvas.width = THUMB_SIZE
    canvas.height = THUMB_SIZE
    sharedRenderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: false,
      preserveDrawingBuffer: true,
      powerPreference: 'default',
    })
    sharedRenderer.setSize(THUMB_SIZE, THUMB_SIZE, false)
    sharedRenderer.setPixelRatio(1)
    sharedRenderer.outputColorSpace = THREE.SRGBColorSpace
    sharedRenderer.toneMapping = THREE.ACESFilmicToneMapping
    sharedRenderer.toneMappingExposure = 1.06
  }
  return sharedRenderer
}

function scheduleIdleDispose() {
  if (idleTimer) clearTimeout(idleTimer)
  idleTimer = setTimeout(() => {
    if (sharedRenderer) {
      sharedRenderer.dispose()
      sharedRenderer = null
    }
    idleTimer = null
  }, IDLE_DISPOSE_MS)
}

function parseGcodeInWorker(jobId, buildVolume) {
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL('../workers/gcodeParser.worker.js', import.meta.url), {
      type: 'module',
    })
    const bedX = Number(buildVolume?.x) || BED_SIZE
    const bedY = Number(buildVolume?.y) || BED_SIZE

    const cleanup = () => {
      try {
        worker.terminate()
      } catch (_) {}
    }

    worker.onmessage = (event) => {
      cleanup()
      if (!event.data?.ok) {
        reject(new Error(event.data?.error || 'G-code 解析失敗'))
        return
      }
      resolve(event.data)
    }

    worker.onerror = (err) => {
      cleanup()
      reject(err instanceof Error ? err : new Error('G-code Worker 執行失敗'))
    }

    worker.postMessage({
      url: `/api/v1/gcode/${encodeURIComponent(jobId)}`,
      bedCenter: [bedX / 2, bedY / 2],
      preferEmbeddedThumbnail: true,
    })
  })
}

function renderToolpathToDataUrl(data, filamentColorHex) {
  const renderer = getSharedRenderer()
  const scene = new THREE.Scene()
  scene.background = new THREE.Color('#F5EFE6')

  const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 4000)

  const rawPositions = data.positions
  const rawTypes = data.types
  const rawSegCount = rawTypes.length
  const stride = rawSegCount > MAX_THUMB_SEGMENTS ? Math.ceil(rawSegCount / MAX_THUMB_SEGMENTS) : 1
  const count = Math.ceil(rawSegCount / stride)

  const positions = new Float32Array(count * 6)
  const colors = new Float32Array(count * 3)
  const supportFlags = new Float32Array(count)

  const palette = data.typeNames.map((name) => {
    const style = FEATURE_STYLES[name] || FALLBACK_STYLE
    const c = new THREE.Color(style.color)
    return [c.r, c.g, c.b]
  })
  const isSupportType = data.typeNames.map((name) => (SUPPORT_NAMES.has(name) ? 1.0 : 0.0))

  let outIdx = 0
  for (let i = 0; i < rawSegCount && outIdx < count; i += stride) {
    const srcOff = i * 6
    const dstOff = outIdx * 6
    positions[dstOff] = rawPositions[srcOff]
    positions[dstOff + 1] = rawPositions[srcOff + 1]
    positions[dstOff + 2] = rawPositions[srcOff + 2]
    positions[dstOff + 3] = rawPositions[srcOff + 3]
    positions[dstOff + 4] = rawPositions[srcOff + 4]
    positions[dstOff + 5] = rawPositions[srcOff + 5]

    const tIdx = rawTypes[i]
    const rgb = palette[tIdx] || [0.7, 0.66, 0.62]
    colors[outIdx * 3] = rgb[0]
    colors[outIdx * 3 + 1] = rgb[1]
    colors[outIdx * 3 + 2] = rgb[2]
    supportFlags[outIdx] = isSupportType[tIdx] || 0.0
    outIdx++
  }

  const geometry = buildUnitTubeGeometry(4)
  const interleaved = new THREE.InstancedInterleavedBuffer(positions, 6, 1)
  geometry.setAttribute('aStart', new THREE.InterleavedBufferAttribute(interleaved, 3, 0))
  geometry.setAttribute('aEnd', new THREE.InterleavedBufferAttribute(interleaved, 3, 3))
  geometry.setAttribute('aColor', new THREE.InstancedBufferAttribute(colors, 3))
  geometry.setAttribute('aIsSupport', new THREE.InstancedBufferAttribute(supportFlags, 1))
  geometry.instanceCount = outIdx

  const min = data.bounds?.min || [-20, 0, -20]
  const max = data.bounds?.max || [20, 30, 20]
  const minY = Number.isFinite(min[1]) ? min[1] : 0
  const maxY = Number.isFinite(max[1]) ? max[1] : 30
  const modelHeight = Math.max(10, maxY - minY)
  const layerH = Math.min(0.4, Math.max(0.08, Number(data.layerHeight) || 0.2))

  // 若使用太淺的白色線材，在米色底會對比偏低，微調至溫暖陶土／砂岩色讓輪廓更立體
  const normalizedHex = normalizeFilamentHex(filamentColorHex, '')
  const effectiveHex =
    normalizedHex && normalizedHex.toLowerCase() !== '#ffffff' && normalizedHex.toLowerCase() !== '#fff'
      ? normalizedHex
      : '#D27A54'

  const material = new THREE.ShaderMaterial({
    vertexShader: FILAMENT_VERTEX_SHADER,
    fragmentShader: FILAMENT_FRAGMENT_SHADER,
    uniforms: {
      uHalfWidth: { value: EXTRUSION_WIDTH_MM * (stride > 1 ? 0.62 : 0.52) },
      uHalfHeight: { value: layerH * (stride > 1 ? 0.7 : 0.56) },
      uFilamentColor: { value: new THREE.Color(effectiveHex) },
      uRealisticMode: { value: 1.0 },
      uMinY: { value: minY },
      uModelHeight: { value: modelHeight },
    },
    side: THREE.FrontSide,
  })

  const mesh = new THREE.Mesh(geometry, material)
  mesh.frustumCulled = false
  scene.add(mesh)

  // 極簡列印平台參考底板（讓模型有紮實落於熱床的立體感）
  const center = new THREE.Vector3(
    (min[0] + max[0]) / 2,
    (min[1] + max[1]) / 2,
    (min[2] + max[2]) / 2
  )
  const spanX = Math.max(24, max[0] - min[0])
  const spanY = Math.max(16, max[1] - min[1])
  const spanZ = Math.max(24, max[2] - min[2])
  const plateSize = Math.max(spanX, spanZ) * 1.45

  const plateGeo = new THREE.PlaneGeometry(plateSize, plateSize)
  plateGeo.rotateX(-Math.PI / 2)
  const plateMat = new THREE.MeshBasicMaterial({ color: '#EAE1D4' })
  const plateMesh = new THREE.Mesh(plateGeo, plateMat)
  plateMesh.position.set(center.x, minY - 0.15, center.z)
  scene.add(plateMesh)

  const grid = new THREE.GridHelper(plateSize, 8, '#C9BEB0', '#DDD4C7')
  grid.position.set(center.x, minY - 0.08, center.z)
  scene.add(grid)

  // 等角 3/4 棚拍視角（將模型飽滿置中）
  const radius = Math.max(Math.hypot(spanX, spanY, spanZ) * 0.5, 18)
  const fovRad = (camera.fov * Math.PI) / 180
  const dist = (radius / Math.sin(fovRad / 2)) * 1.08

  camera.position.set(
    center.x + dist * 0.64,
    center.y + dist * 0.52,
    center.z + dist * 0.68
  )
  camera.lookAt(center)
  camera.near = Math.max(0.1, dist / 200)
  camera.far = Math.max(2000, dist * 15)
  camera.updateProjectionMatrix()

  renderer.render(scene, camera)
  const dataUrl = renderer.domElement.toDataURL('image/png')

  // 立即釋放暫存幾何與材質
  scene.remove(mesh, plateMesh, grid)
  geometry.dispose()
  material.dispose()
  plateGeo.dispose()
  plateMat.dispose()
  grid.geometry.dispose()
  if (Array.isArray(grid.material)) {
    grid.material.forEach((m) => m.dispose())
  } else {
    grid.material.dispose()
  }

  scheduleIdleDispose()
  return dataUrl
}

function putCache(key, value) {
  if (thumbCache.size >= MAX_CACHE_ENTRIES) {
    const oldestKey = thumbCache.keys().next().value
    if (oldestKey !== undefined) thumbCache.delete(oldestKey)
  }
  thumbCache.set(key, value)
}

/**
 * 取得指定切片 job_id 的 3D 靜態縮圖 Data URL（帶記憶體快取與單一共用 WebGL 佇列）。
 */
export function getGcodeThumbnail(jobId, { buildVolume = null, filamentColor = '' } = {}) {
  const cleanId = String(jobId || '').trim()
  if (!cleanId) return Promise.resolve(null)

  const normColor = normalizeFilamentHex(filamentColor, '')
  const cacheKey = `${cleanId}:${normColor}`
  if (thumbCache.has(cacheKey)) {
    return Promise.resolve(thumbCache.get(cacheKey))
  }
  if (inFlight.has(cacheKey)) {
    return inFlight.get(cacheKey)
  }

  const promise = new Promise((resolve) => {
    renderQueue = renderQueue
      .then(async () => {
        if (thumbCache.has(cacheKey)) {
          resolve(thumbCache.get(cacheKey))
          return
        }
        try {
          const parsed = await parseGcodeInWorker(cleanId, buildVolume)
          if (parsed.thumbnailDataUrl) {
            putCache(cacheKey, parsed.thumbnailDataUrl)
            resolve(parsed.thumbnailDataUrl)
            return
          }
          const url = renderToolpathToDataUrl(parsed, normColor)
          putCache(cacheKey, url)
          resolve(url)
        } catch (err) {
          console.warn(`[gcodeThumbnail] 無法產生 ${cleanId} 縮圖:`, err?.message || err)
          putCache(cacheKey, null)
          resolve(null)
        }
      })
      .finally(() => {
        inFlight.delete(cacheKey)
      })
  })

  inFlight.set(cacheKey, promise)
  return promise
}
