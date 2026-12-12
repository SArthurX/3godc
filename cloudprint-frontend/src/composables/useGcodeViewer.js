import { ref, shallowRef, computed } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { LineSegments2 } from 'three/addons/lines/LineSegments2.js'
import { LineSegmentsGeometry } from 'three/addons/lines/LineSegmentsGeometry.js'
import { LineMaterial } from 'three/addons/lines/LineMaterial.js'
import { getEffectiveIsDark } from './useTheme.js'

/**
 * Three.js G-code Toolpath Viewer Composable
 * CloudPrint — 切片路徑預覽（逐層檢視、路徑類型篩選、列印過程播放）
 */

// Ender 3 V3 KE build plate: 220 × 220 mm
const BED_SIZE = 220
// 0.4mm 噴嘴的擠出線寬，以世界座標繪製讓粗細接近實際料條
const LINE_WIDTH_MM = 0.42
// 1x 速度下完整播放一次所需秒數
const PLAYBACK_SECONDS_1X = 60
// 隱藏的線段移到遠處，讓相機遠裁切面直接裁掉（避免每次切換都重建 buffer）
const HIDDEN_Y = -1e6

// OrcaSlicer ;TYPE: 名稱 → 顯示名稱與顏色
export const FEATURE_STYLES = {
  'Outer wall': { label: '外牆', color: '#E39B54' },
  'Inner wall': { label: '內牆', color: '#E6C866' },
  'Overhang wall': { label: '懸垂牆', color: '#5B7BB8' },
  'Sparse infill': { label: '稀疏填充', color: '#B0614F' },
  'Internal solid infill': { label: '內部實心填充', color: '#9B6AA6' },
  'Solid infill': { label: '實心填充', color: '#9B6AA6' },
  'Top surface': { label: '頂面', color: '#D2584B' },
  'Bottom surface': { label: '底面', color: '#8E9C62' },
  'Bridge': { label: '橋接', color: '#6E9FC6' },
  'Internal Bridge': { label: '內部橋接', color: '#9DB8CF' },
  'Gap infill': { label: '縫隙填充', color: '#EDE6DA' },
  'Ironing': { label: '熨燙', color: '#C9A9C9' },
  'Skirt': { label: '裙邊', color: '#4FA3A0' },
  'Brim': { label: '邊緣', color: '#4FA3A0' },
  'Support': { label: '支撐', color: '#6BAF73' },
  'Support interface': { label: '支撐接觸面', color: '#3F7F50' },
  'Support transition': { label: '支撐過渡', color: '#94C49A' },
  'Prime tower': { label: '擦拭塔', color: '#8C8C8C' },
  'Custom': { label: '起始擠出線', color: '#A39B90' },
}
const FALLBACK_STYLE = { color: '#B0A89E' }

export function useGcodeViewer() {
  const isLoaded = ref(false)
  const layerCount = ref(0)
  const currentLayer = ref(0) // 目前顯示到第幾層（0-based，含該層）
  const progress = ref(0) // 播放進度 0 ~ 1
  const isPlaying = ref(false)
  const playSpeed = ref(1)
  const features = ref([]) // [{ name, label, color, count, visible }]
  const layerZ = shallowRef(new Float32Array(0))

  const currentZ = computed(() => layerZ.value[currentLayer.value] ?? 0)

  let scene = null
  let camera = null
  let renderer = null
  let controls = null
  let gridHelper = null
  let toolpath = null
  let nozzle = null
  let material = null
  let animationFrameId = null
  let resizeObserver = null
  let colorSchemeQuery = null
  let container = null

  const getGridColors = () => {
    return getEffectiveIsDark() ? [0x706C65, 0x4B4843] : [0xC4B8A9, 0xE0D5C8]
  }

  const rebuildGridHelper = () => {
    if (!scene) return
    if (gridHelper) {
      scene.remove(gridHelper)
      gridHelper.geometry?.dispose()
      gridHelper.material?.dispose()
    }
    const [centerColor, lineColor] = getGridColors()
    gridHelper = new THREE.GridHelper(BED_SIZE, 22, centerColor, lineColor)
    gridHelper.position.y = -0.1
    scene.add(gridHelper)
  }

  const handleThemeChange = () => rebuildGridHelper()

  // 解析結果
  let sourcePositions = null
  let displayPositions = null
  let segmentTypes = null
  let layerEnds = null
  let lastBounds = null
  let totalSegments = 0
  let drawCount = 0

  const handleResize = () => {
    if (!container || !renderer || !camera) return
    const width = container.clientWidth
    const height = container.clientHeight
    if (width === 0 || height === 0) return

    camera.aspect = width / height
    camera.updateProjectionMatrix()
    renderer.setSize(width, height)
    if (material) material.resolution.set(width, height)
  }

  // 找出 drawCount 所在的層：第一個 layerEnds[i] >= count 的 i
  const layerAt = (count) => {
    let lo = 0
    let hi = layerEnds.length - 1
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if (layerEnds[mid] >= count) hi = mid
      else lo = mid + 1
    }
    return lo
  }

  const applyDrawCount = () => {
    if (!toolpath) return
    toolpath.geometry.instanceCount = Math.floor(drawCount)
    progress.value = totalSegments ? drawCount / totalSegments : 0

    // 噴頭位置標記：只在尚未印完時顯示
    const head = Math.floor(drawCount) - 1
    if (nozzle) {
      nozzle.visible = head >= 0 && drawCount < totalSegments
      if (nozzle.visible) {
        const o = head * 6 + 3
        nozzle.position.set(sourcePositions[o], sourcePositions[o + 1], sourcePositions[o + 2])
      }
    }
  }

  const animate = () => {
    animationFrameId = requestAnimationFrame(animate)

    if (isPlaying.value && totalSegments > 0) {
      const step = (totalSegments / (PLAYBACK_SECONDS_1X * 60)) * playSpeed.value
      drawCount = Math.min(totalSegments, drawCount + Math.max(1, step))
      applyDrawCount()
      const layer = layerAt(drawCount)
      if (layer !== currentLayer.value) currentLayer.value = layer
      if (drawCount >= totalSegments) isPlaying.value = false
    }

    if (controls) controls.update()
    if (renderer && scene && camera) renderer.render(scene, camera)
  }

  /**
   * Initializes the Three.js scene, camera, renderer and build plate.
   * @param {HTMLElement} containerEl - DOM container element
   */
  const initViewer = (containerEl) => {
    if (!containerEl) return
    cleanup()

    container = containerEl
    const width = containerEl.clientWidth || 400
    const height = containerEl.clientHeight || 400

    scene = new THREE.Scene()

    camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 2000)
    camera.position.set(180, 160, 200)

    renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: 'high-performance',
    })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    renderer.setSize(width, height)
    renderer.setClearColor(0x000000, 0)
    containerEl.appendChild(renderer.domElement)

    controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.maxPolarAngle = Math.PI - 0.01
    controls.minDistance = 10
    controls.maxDistance = 800

    // Build plate grid synced with browser light/dark theme
    rebuildGridHelper()

    // Nozzle marker: terracotta #C4956A
    nozzle = new THREE.Mesh(
      new THREE.SphereGeometry(1.1, 16, 12),
      new THREE.MeshBasicMaterial({ color: 0xC4956A })
    )
    nozzle.visible = false
    scene.add(nozzle)

    resizeObserver = new ResizeObserver(() => handleResize())
    resizeObserver.observe(containerEl)
    window.addEventListener('resize', handleResize)
    window.addEventListener('cloudprint-theme-change', handleThemeChange)
    if (typeof window !== 'undefined' && window.matchMedia) {
      colorSchemeQuery = window.matchMedia('(prefers-color-scheme: dark)')
      colorSchemeQuery.addEventListener?.('change', handleThemeChange)
    }

    animate()
  }

  /**
   * Builds toolpath geometry from the parser worker result.
   * @param {Object} data - Output of gcodeParser.worker.js
   */
  const loadToolpath = (data) => {
    if (!scene) return
    disposeToolpath()

    sourcePositions = data.positions
    displayPositions = new Float32Array(sourcePositions)
    segmentTypes = data.types
    layerEnds = data.layerEnds
    totalSegments = segmentTypes.length
    layerZ.value = data.layerZ
    layerCount.value = layerEnds.length

    // 依路徑類型上色，奇偶層微調明暗讓層紋更清楚
    const palette = data.typeNames.map((name) => new THREE.Color((FEATURE_STYLES[name] || FALLBACK_STYLE).color))
    const colors = new Float32Array(totalSegments * 6)
    let layer = 0
    for (let i = 0; i < totalSegments; i++) {
      while (i >= layerEnds[layer]) layer++
      const c = palette[segmentTypes[i]]
      const shade = layer % 2 ? 0.86 : 1
      const o = i * 6
      colors[o] = colors[o + 3] = c.r * shade
      colors[o + 1] = colors[o + 4] = c.g * shade
      colors[o + 2] = colors[o + 5] = c.b * shade
    }

    const counts = new Array(data.typeNames.length).fill(0)
    for (let i = 0; i < totalSegments; i++) counts[segmentTypes[i]]++
    features.value = data.typeNames
      .map((name, idx) => ({
        name,
        index: idx,
        label: FEATURE_STYLES[name]?.label || name,
        color: (FEATURE_STYLES[name] || FALLBACK_STYLE).color,
        count: counts[idx],
        visible: true,
      }))
      .sort((a, b) => b.count - a.count)

    const geometry = new LineSegmentsGeometry()
    geometry.setPositions(displayPositions)
    geometry.setColors(colors)

    material = new LineMaterial({
      linewidth: LINE_WIDTH_MM,
      worldUnits: true,
      vertexColors: true,
    })
    material.resolution.set(container?.clientWidth || 400, container?.clientHeight || 400)

    toolpath = new LineSegments2(geometry, material)
    scene.add(toolpath)

    lastBounds = data.bounds
    fitCamera(data.bounds)

    isPlaying.value = false
    drawCount = totalSegments
    currentLayer.value = layerCount.value - 1
    applyDrawCount()
    isLoaded.value = true
  }

  const resetCamera = () => {
    if (lastBounds) {
      fitCamera(lastBounds)
    }
  }

  const fitCamera = ({ min, max }) => {
    if (!camera || !controls) return
    const center = new THREE.Vector3((min[0] + max[0]) / 2, (min[1] + max[1]) / 2, (min[2] + max[2]) / 2)
    const maxDim = Math.max(max[0] - min[0], max[1] - min[1], max[2] - min[2], 40)
    const fov = camera.fov * (Math.PI / 180)
    const distance = Math.max(((maxDim / 2) / Math.tan(fov / 2)) * 1.6, 60)

    controls.target.copy(center)
    camera.position.set(center.x + distance * 0.75, center.y + distance * 0.75, center.z + distance * 0.95)
    camera.near = Math.max(0.1, distance / 200)
    camera.far = Math.max(2000, distance * 20)
    camera.updateProjectionMatrix()
    controls.update()
  }

  /**
   * Shows layers 0..layer (inclusive). Pauses playback.
   * @param {number} layer - 0-based layer index
   */
  const setLayer = (layer) => {
    if (!layerEnds) return
    isPlaying.value = false
    const clamped = Math.min(Math.max(0, layer), layerEnds.length - 1)
    currentLayer.value = clamped
    drawCount = layerEnds[clamped]
    applyDrawCount()
  }

  const play = () => {
    if (!totalSegments) return
    if (drawCount >= totalSegments) {
      drawCount = 0
      currentLayer.value = 0
    }
    isPlaying.value = true
  }

  const pause = () => {
    isPlaying.value = false
  }

  /**
   * Toggles visibility of one feature type (e.g. hide supports).
   * @param {string} name - OrcaSlicer ;TYPE: name
   */
  const toggleFeature = (name) => {
    const feature = features.value.find((f) => f.name === name)
    if (!feature || !toolpath) return
    feature.visible = !feature.visible

    const visible = new Uint8Array(features.value.length)
    for (const f of features.value) visible[f.index] = f.visible ? 1 : 0

    for (let i = 0; i < totalSegments; i++) {
      const o = i * 6
      if (visible[segmentTypes[i]]) {
        for (let k = 0; k < 6; k++) displayPositions[o + k] = sourcePositions[o + k]
      } else {
        displayPositions[o] = displayPositions[o + 3] = 0
        displayPositions[o + 1] = displayPositions[o + 4] = HIDDEN_Y
        displayPositions[o + 2] = displayPositions[o + 5] = 0
      }
    }
    toolpath.geometry.attributes.instanceStart.data.needsUpdate = true
  }

  const disposeToolpath = () => {
    if (toolpath) {
      if (scene) scene.remove(toolpath)
      toolpath.geometry.dispose()
      toolpath.material.dispose()
      toolpath = null
      material = null
    }
    sourcePositions = displayPositions = segmentTypes = layerEnds = lastBounds = null
    totalSegments = 0
    drawCount = 0
    isPlaying.value = false
    isLoaded.value = false
    if (nozzle) nozzle.visible = false
  }

  /**
   * Cleans up scene, renderer, listeners and animation loop.
   */
  const cleanup = () => {
    if (animationFrameId) {
      cancelAnimationFrame(animationFrameId)
      animationFrameId = null
    }

    if (resizeObserver) {
      resizeObserver.disconnect()
      resizeObserver = null
    }
    window.removeEventListener('resize', handleResize)
    window.removeEventListener('cloudprint-theme-change', handleThemeChange)
    if (colorSchemeQuery) {
      colorSchemeQuery.removeEventListener?.('change', handleThemeChange)
      colorSchemeQuery = null
    }

    disposeToolpath()

    if (nozzle) {
      nozzle.geometry.dispose()
      nozzle.material.dispose()
      nozzle = null
    }

    if (gridHelper) {
      gridHelper.geometry.dispose()
      gridHelper.material.dispose()
      gridHelper = null
    }

    if (controls) {
      controls.dispose()
      controls = null
    }

    if (renderer) {
      if (renderer.domElement?.parentElement) {
        renderer.domElement.parentElement.removeChild(renderer.domElement)
      }
      renderer.dispose()
      renderer = null
    }

    scene = null
    camera = null
    container = null
  }

  return {
    BED_SIZE,
    initViewer,
    loadToolpath,
    disposeToolpath,
    resetCamera,
    setLayer,
    play,
    pause,
    toggleFeature,
    cleanup,
    handleResize,
    isLoaded,
    layerCount,
    currentLayer,
    currentZ,
    progress,
    isPlaying,
    playSpeed,
    features,
  }
}
