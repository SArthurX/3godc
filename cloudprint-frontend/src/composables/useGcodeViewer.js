import { ref, shallowRef, computed } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { getEffectiveIsDark } from './useTheme.js'

/**
 * Three.js Studio-Shaded 3D G-code Filament Viewer Composable
 * CloudPrint — 仿 Bambu Studio / OrcaSlicer 質感之 3D 立體料條切片預覽：
 * - 以 InstancedBufferGeometry 繪製具真實橢圓斷面與法線的 3D 擠出料條（非平面線段）
 * - 三點棚拍方向光 + 霧面絲光高光 + 層縫微陰影 + 熱床環境光遮蔽
 * - 支援 0ms 即時切換「路徑類型」與「成品質感（真實線材色＋層紋）」模式
 */

export const BED_SIZE = 220
export const EXTRUSION_WIDTH_MM = 0.46
const PLAYBACK_SECONDS_1X = 60
const HIDDEN_Y = -1e6

export function normalizeFilamentHex(hex, fallback = '#D8CFC2') {
  if (typeof hex !== 'string') return fallback
  const trimmed = hex.trim()
  if (!trimmed) return fallback
  const bare = trimmed.startsWith('#') ? trimmed.slice(1) : trimmed
  if (/^[0-9a-fA-F]{8}$/.test(bare)) {
    return `#${bare.slice(0, 6)}`
  }
  if (/^[0-9a-fA-F]{6}$/.test(bare) || /^[0-9a-fA-F]{3}$/.test(bare)) {
    return `#${bare}`
  }
  return trimmed
}

// OrcaSlicer ;TYPE: 名稱 → 顯示名稱與精修工藝色票
export const FEATURE_STYLES = {
  'Outer wall': { label: '外牆', color: '#E09B5B' },
  'Inner wall': { label: '內牆', color: '#E5C66B' },
  'Overhang wall': { label: '懸垂牆', color: '#5D80BD' },
  'Sparse infill': { label: '稀疏填充', color: '#B36252' },
  'Internal solid infill': { label: '內部實心填充', color: '#996CA6' },
  'Solid infill': { label: '實心填充', color: '#996CA6' },
  'Top surface': { label: '頂面', color: '#D15B4E' },
  'Bottom surface': { label: '底面', color: '#8C9E63' },
  'Bridge': { label: '橋接', color: '#6AA0C9' },
  'Internal Bridge': { label: '內部橋接', color: '#98B7CF' },
  'Gap infill': { label: '縫隙填充', color: '#E6DDD0' },
  'Ironing': { label: '熨燙', color: '#C7A6C7' },
  'Skirt': { label: '裙邊', color: '#53A19E' },
  'Brim': { label: '邊緣', color: '#53A19E' },
  'Support': { label: '支撐', color: '#6CAE74' },
  'Support interface': { label: '支撐接觸面', color: '#428052' },
  'Support transition': { label: '支撐過渡', color: '#91C297' },
  'Prime tower': { label: '擦拭塔', color: '#8F8B85' },
  'Custom': { label: '起始擠出線', color: '#A39B90' },
}
export const FALLBACK_STYLE = { color: '#B0A89E' }
export const SUPPORT_NAMES = new Set(['Support', 'Support interface', 'Support transition', 'Skirt', 'Brim'])

export const FILAMENT_VERTEX_SHADER = /* glsl */ `
  attribute vec3 aStart;
  attribute vec3 aEnd;
  attribute vec3 aColor;
  attribute float aIsSupport;

  uniform float uHalfWidth;
  uniform float uHalfHeight;

  varying vec3 vNormal;
  varying vec3 vWorldPos;
  varying vec3 vColor;
  varying float vTubeV;
  varying float vIsSupport;

  void main() {
    vec3 seg = aEnd - aStart;
    float segLen = length(seg);

    if (segLen < 0.0001 || aStart.y < -1000.0) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      vNormal = vec3(0.0, 1.0, 0.0);
      vWorldPos = vec3(0.0);
      vColor = aColor;
      vTubeV = 0.0;
      vIsSupport = aIsSupport;
      return;
    }

    vec3 dir = seg / segLen;
    vec3 worldUp = vec3(0.0, 1.0, 0.0);
    vec3 side = cross(worldUp, dir);
    float sideLen = length(side);
    if (sideLen < 0.001) {
      side = vec3(1.0, 0.0, 0.0);
    } else {
      side /= sideLen;
    }
    vec3 up = normalize(cross(dir, side));

    // 兩端略微延伸 0.34 個半寬，讓轉角無縫銜接不破洞
    float pad = uHalfWidth * 0.34;
    vec3 centerPos = mix(aStart - dir * pad, aEnd + dir * pad, position.z);
    vec3 localOffset = side * (position.x * uHalfWidth) + up * (position.y * uHalfHeight);
    vec3 worldPos = centerPos + localOffset - vec3(0.0, uHalfHeight * 0.45, 0.0);

    // 真實橢圓斷面法線，讓每條層紋曲面呈現立體光影與邊緣高光
    vec3 n = normalize(
      side * (position.x / max(uHalfWidth, 0.01)) +
      up * (position.y / max(uHalfHeight, 0.01))
    );

    vNormal = n;
    vWorldPos = worldPos;
    vColor = aColor;
    vTubeV = position.y;
    vIsSupport = aIsSupport;

    gl_Position = projectionMatrix * viewMatrix * vec4(worldPos, 1.0);
  }
`

export const FILAMENT_FRAGMENT_SHADER = /* glsl */ `
  precision highp float;

  uniform vec3 uFilamentColor;
  uniform float uRealisticMode;
  uniform float uMinY;
  uniform float uModelHeight;

  varying vec3 vNormal;
  varying vec3 vWorldPos;
  varying vec3 vColor;
  varying float vTubeV;
  varying float vIsSupport;

  void main() {
    vec3 N = normalize(vNormal);
    vec3 V = normalize(cameraPosition - vWorldPos);

    // 三點棚拍光影：暖主光（前右上）+ 柔補光（後左）+ 熱床微弱底反光
    vec3 L1 = normalize(vec3(0.58, 0.80, 0.62));
    vec3 L2 = normalize(vec3(-0.72, 0.36, -0.56));
    vec3 L3 = normalize(vec3(0.12, -0.88, 0.32));

    float diff1 = max(dot(N, L1), 0.0);
    float diff2 = max(dot(N, L2), 0.0);
    float diff3 = max(dot(N, L3), 0.0);

    // 霧面絲光 PLA Blinn-Phong 高光 + 細緻邊緣輪廓光
    vec3 H1 = normalize(L1 + V);
    float spec = pow(max(dot(N, H1), 0.0), 26.0) * 0.22;
    float rim = pow(1.0 - max(dot(N, V), 0.0), 3.0) * 0.13;

    // 層縫微陰影：上下層交界自然加深，料條側弧微亮，還原真實 3D 列印層紋質感
    float layerCrease = mix(0.83, 1.05, 1.0 - 0.58 * vTubeV * vTubeV);

    // 貼近熱床的輕微環境光遮蔽，讓模型穩固落於平台上
    float hNorm = clamp((vWorldPos.y - uMinY) / max(uModelHeight, 12.0), 0.0, 1.0);
    float bedAO = mix(0.87, 1.0, smoothstep(0.0, 0.16, hNorm));

    // 實物線材模式 vs 路徑類型模式（實物模式下支撐材仍以柔和鼠尾草綠區隔）
    vec3 realisticBase = vIsSupport > 0.5
      ? mix(uFilamentColor, vec3(0.52, 0.66, 0.54), 0.58)
      : uFilamentColor;
    vec3 baseColor = mix(vColor, realisticBase, uRealisticMode);

    vec3 ambient = baseColor * 0.36;
    vec3 keyLight = baseColor * diff1 * 0.62 * vec3(1.03, 1.0, 0.96);
    vec3 fillLight = baseColor * diff2 * 0.26 * vec3(0.94, 0.96, 1.02);
    vec3 bounceLight = baseColor * diff3 * 0.14 * vec3(1.0, 0.97, 0.93);

    vec3 color = (ambient + keyLight + fillLight + bounceLight) * layerCrease * bedAO;
    color += vec3(1.0, 0.98, 0.94) * (spec + rim);

    gl_FragColor = vec4(color, 1.0);
  }
`

export function buildUnitTubeGeometry(sides = 6) {
  const positions = []
  const indices = []
  for (let i = 0; i <= sides; i++) {
    const theta = (i / sides) * Math.PI * 2
    const cx = Math.cos(theta)
    const sy = Math.sin(theta)
    positions.push(cx, sy, 0) // ring at start (t = 0)
    positions.push(cx, sy, 1) // ring at end   (t = 1)
  }
  for (let i = 0; i < sides; i++) {
    const a = i * 2
    const b = a + 1
    const c = a + 2
    const d = a + 3
    // Outward CCW winding
    indices.push(a, c, d, a, d, b)
  }
  const geo = new THREE.InstancedBufferGeometry()
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
  geo.setIndex(indices)
  return geo
}

export function useGcodeViewer() {
  const isLoaded = ref(false)
  const layerCount = ref(0)
  const currentLayer = ref(0) // 目前顯示到第幾層（0-based，含該層）
  const progress = ref(0) // 播放進度 0 ~ 1
  const isPlaying = ref(false)
  const playSpeed = ref(1)
  const viewMode = ref('feature') // 'feature' (路徑類型) | 'realistic' (成品質感)
  const features = ref([]) // [{ name, label, color, count, visible }]
  const layerZ = shallowRef(new Float32Array(0))

  const currentZ = computed(() => layerZ.value[currentLayer.value] ?? 0)

  let scene = null
  let camera = null
  let renderer = null
  let controls = null
  let bedGroup = null
  let toolpath = null
  let nozzle = null
  let material = null
  let interleavedPositions = null
  let animationFrameId = null
  let resizeObserver = null
  let colorSchemeQuery = null
  let container = null
  let currentBedX = BED_SIZE
  let currentBedY = BED_SIZE
  let filamentColorHex = '#D8CFC2'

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
  }

  const disposeBedGroup = () => {
    if (!bedGroup) return
    if (scene) scene.remove(bedGroup)
    bedGroup.traverse((child) => {
      child.geometry?.dispose()
      if (Array.isArray(child.material)) {
        child.material.forEach((m) => m.dispose())
      } else {
        child.material?.dispose()
      }
    })
    bedGroup = null
  }

  const rebuildBuildPlate = () => {
    if (!scene) return
    disposeBedGroup()

    const isDark = getEffectiveIsDark()
    const plateSize = Math.max(100, currentBedX, currentBedY)
    const half = plateSize / 2

    bedGroup = new THREE.Group()

    // 1. 溫潤霧面底板（模擬工藝 PEI 熱床）
    const plateMesh = new THREE.Mesh(
      new THREE.PlaneGeometry(plateSize, plateSize),
      new THREE.MeshBasicMaterial({
        color: isDark ? 0x353330 : 0xF4EFE8,
        transparent: true,
        opacity: isDark ? 0.65 : 0.72,
        depthWrite: false,
      })
    )
    plateMesh.rotation.x = -Math.PI / 2
    plateMesh.position.y = -0.22
    bedGroup.add(plateMesh)

    // 2. 細格線 (10mm) 與主格線 (50mm)
    const minorDivs = Math.max(10, Math.round(plateSize / 10))
    const minorGrid = new THREE.GridHelper(
      plateSize,
      minorDivs,
      isDark ? 0x5B5751 : 0xD2C6B8,
      isDark ? 0x45423E : 0xE5DDD2
    )
    minorGrid.position.y = -0.14
    bedGroup.add(minorGrid)

    const majorStep = 50
    const majorCount = Math.floor(plateSize / majorStep)
    if (majorCount >= 2) {
      const majorSpan = majorCount * majorStep
      const majorGrid = new THREE.GridHelper(
        majorSpan,
        majorCount,
        isDark ? 0x767169 : 0xBFAEA0,
        isDark ? 0x5E5953 : 0xD2C6B8
      )
      majorGrid.position.y = -0.11
      bedGroup.add(majorGrid)
    }

    // 3. 熱床外框收邊線
    const borderPts = [
      new THREE.Vector3(-half, -0.09, -half),
      new THREE.Vector3(half, -0.09, -half),
      new THREE.Vector3(half, -0.09, half),
      new THREE.Vector3(-half, -0.09, half),
    ]
    const borderGeo = new THREE.BufferGeometry().setFromPoints(borderPts)
    const borderLine = new THREE.LineLoop(
      borderGeo,
      new THREE.LineBasicMaterial({ color: isDark ? 0x6E6962 : 0xC4B8A9 })
    )
    bedGroup.add(borderLine)

    // 4. 左前原點標記（細緻陶土 X/Y 刻度）
    const originLen = Math.min(18, plateSize * 0.08)
    const originGeo = new THREE.BufferGeometry().setFromPoints([
      new THREE.Vector3(-half + originLen, -0.06, half),
      new THREE.Vector3(-half, -0.06, half),
      new THREE.Vector3(-half, -0.06, half - originLen),
    ])
    const originLine = new THREE.Line(
      originGeo,
      new THREE.LineBasicMaterial({ color: 0xC4956A })
    )
    bedGroup.add(originLine)

    scene.add(bedGroup)
  }

  const buildNozzleMarker = () => {
    const group = new THREE.Group()

    // 黃銅錐形噴嘴（尖端精準對齊 y = 0 擠出點）
    const cone = new THREE.Mesh(
      new THREE.ConeGeometry(1.35, 3.4, 16),
      new THREE.MeshStandardMaterial({
        color: 0xC9975E,
        roughness: 0.35,
        metalness: 0.65,
      })
    )
    cone.rotation.x = Math.PI
    cone.position.y = 1.7
    group.add(cone)

    // 迷你深炭加熱塊
    const block = new THREE.Mesh(
      new THREE.BoxGeometry(3.6, 1.9, 3.6),
      new THREE.MeshStandardMaterial({
        color: 0x4A4540,
        roughness: 0.55,
        metalness: 0.35,
      })
    )
    block.position.y = 4.35
    group.add(block)

    group.visible = false
    return group
  }

  const handleThemeChange = () => rebuildBuildPlate()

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

  const initViewer = (containerEl, options = {}) => {
    if (!containerEl) return
    cleanup()

    currentBedX = Math.max(100, Number(options?.bedSizeX || options?.bedSize || BED_SIZE))
    currentBedY = Math.max(100, Number(options?.bedSizeY || options?.bedSize || BED_SIZE))

    container = containerEl
    const width = containerEl.clientWidth || 400
    const height = containerEl.clientHeight || 400

    scene = new THREE.Scene()

    // 棚拍基礎光源（供立體黃銅噴嘴使用）
    scene.add(new THREE.AmbientLight(0xFDF8F0, 1.4))
    const keyLight = new THREE.DirectionalLight(0xFFF5E6, 1.8)
    keyLight.position.set(140, 220, 140)
    scene.add(keyLight)

    camera = new THREE.PerspectiveCamera(42, width / height, 0.1, 2500)
    camera.position.set(170, 145, 190)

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
    controls.minDistance = 8
    controls.maxDistance = 900

    rebuildBuildPlate()

    nozzle = buildNozzleMarker()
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

    const palette = data.typeNames.map((name) => new THREE.Color((FEATURE_STYLES[name] || FALLBACK_STYLE).color))
    const isSupportType = data.typeNames.map((name) => (SUPPORT_NAMES.has(name) ? 1.0 : 0.0))

    // 每段只需 3 個 float（RGB），比舊 LineSegments2 節省一半色彩記憶體
    const colors = new Float32Array(totalSegments * 3)
    const supportFlags = new Float32Array(totalSegments)
    let layer = 0
    for (let i = 0; i < totalSegments; i++) {
      while (i >= layerEnds[layer]) layer++
      const tIdx = segmentTypes[i]
      const c = palette[tIdx]
      // 極細微奇偶層明暗差，搭配著色器 3D 法線讓層理更真實自然
      const shade = layer % 2 ? 0.94 : 1.0
      const o = i * 3
      colors[o] = c.r * shade
      colors[o + 1] = c.g * shade
      colors[o + 2] = c.b * shade
      supportFlags[i] = isSupportType[tIdx]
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

    // 依總段數自適應 6 面橢圓（高精細）或 4 面切角（超大檔維持 60fps）
    const sides = totalSegments > 350000 ? 4 : 6
    const geometry = buildUnitTubeGeometry(sides)
    interleavedPositions = new THREE.InstancedInterleavedBuffer(displayPositions, 6, 1)
    geometry.setAttribute('aStart', new THREE.InterleavedBufferAttribute(interleavedPositions, 3, 0))
    geometry.setAttribute('aEnd', new THREE.InterleavedBufferAttribute(interleavedPositions, 3, 3))
    geometry.setAttribute('aColor', new THREE.InstancedBufferAttribute(colors, 3))
    geometry.setAttribute('aIsSupport', new THREE.InstancedBufferAttribute(supportFlags, 1))
    geometry.instanceCount = totalSegments

    const layerH = Math.min(0.4, Math.max(0.08, Number(data.layerHeight) || 0.2))
    const minY = Number.isFinite(data.bounds?.min?.[1]) ? data.bounds.min[1] : 0
    const maxY = Number.isFinite(data.bounds?.max?.[1]) ? data.bounds.max[1] : 40
    const modelHeight = Math.max(10, maxY - minY)

    material = new THREE.ShaderMaterial({
      vertexShader: FILAMENT_VERTEX_SHADER,
      fragmentShader: FILAMENT_FRAGMENT_SHADER,
      uniforms: {
        uHalfWidth: { value: EXTRUSION_WIDTH_MM * 0.5 },
        uHalfHeight: { value: layerH * 0.54 },
        uFilamentColor: { value: new THREE.Color(normalizeFilamentHex(filamentColorHex)) },
        uRealisticMode: { value: viewMode.value === 'realistic' ? 1.0 : 0.0 },
        uMinY: { value: minY },
        uModelHeight: { value: modelHeight },
      },
      side: THREE.FrontSide,
    })

    toolpath = new THREE.Mesh(geometry, material)
    toolpath.frustumCulled = false
    scene.add(toolpath)

    lastBounds = data.bounds
    fitCamera(data.bounds)

    isPlaying.value = false
    drawCount = totalSegments
    currentLayer.value = layerCount.value - 1
    applyDrawCount()
    isLoaded.value = true
  }

  const setViewMode = (mode) => {
    const next = mode === 'realistic' ? 'realistic' : 'feature'
    viewMode.value = next
    if (material?.uniforms?.uRealisticMode) {
      material.uniforms.uRealisticMode.value = next === 'realistic' ? 1.0 : 0.0
    }
  }

  const setFilamentColor = (hex) => {
    const clean = normalizeFilamentHex(hex)
    filamentColorHex = clean
    if (material?.uniforms?.uFilamentColor) {
      material.uniforms.uFilamentColor.value.set(clean)
    }
  }

  const updateBuildPlateSize = (volume) => {
    const nx = Math.max(100, Number(volume?.x || BED_SIZE))
    const ny = Math.max(100, Number(volume?.y || BED_SIZE))
    if (nx === currentBedX && ny === currentBedY) return
    currentBedX = nx
    currentBedY = ny
    rebuildBuildPlate()
  }

  const resetCamera = () => {
    if (lastBounds) {
      fitCamera(lastBounds)
    }
  }

  const fitCamera = ({ min, max }) => {
    if (!camera || !controls) return
    const valid =
      Array.isArray(min) &&
      Array.isArray(max) &&
      min.length >= 3 &&
      max.length >= 3 &&
      min.slice(0, 3).every(Number.isFinite) &&
      max.slice(0, 3).every(Number.isFinite)
    const safeMin = valid ? min : [-20, 0, -20]
    const safeMax = valid ? max : [20, 20, 20]
    const center = new THREE.Vector3(
      (safeMin[0] + safeMax[0]) / 2,
      (safeMin[1] + safeMax[1]) / 2,
      (safeMin[2] + safeMax[2]) / 2
    )
    const maxDim = Math.max(
      safeMax[0] - safeMin[0],
      safeMax[1] - safeMin[1],
      safeMax[2] - safeMin[2],
      32
    )
    const fov = camera.fov * (Math.PI / 180)
    const distance = Math.max(((maxDim / 2) / Math.tan(fov / 2)) * 1.55, 52)

    controls.target.copy(center)
    camera.position.set(center.x + distance * 0.72, center.y + distance * 0.68, center.z + distance * 0.92)
    camera.near = Math.max(0.1, distance / 250)
    camera.far = Math.max(2000, distance * 20)
    camera.updateProjectionMatrix()
    controls.update()
  }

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

  const toggleFeature = (name) => {
    const feature = features.value.find((f) => f.name === name)
    if (!feature || !toolpath || !interleavedPositions) return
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
    interleavedPositions.needsUpdate = true
  }

  const disposeToolpath = () => {
    if (toolpath) {
      if (scene) scene.remove(toolpath)
      toolpath.geometry.dispose()
      toolpath = null
    }
    if (material) {
      material.dispose()
      material = null
    }
    interleavedPositions = null
    sourcePositions = null
    displayPositions = null
    segmentTypes = null
    layerEnds = null
    totalSegments = 0
    drawCount = 0
    isLoaded.value = false
    isPlaying.value = false
    features.value = []
  }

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
    disposeBedGroup()

    if (nozzle) {
      if (scene) scene.remove(nozzle)
      nozzle.traverse((child) => {
        child.geometry?.dispose()
        child.material?.dispose()
      })
      nozzle = null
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
    setViewMode,
    setFilamentColor,
    updateBuildPlateSize,
    resetCamera,
    setLayer,
    play,
    pause,
    toggleFeature,
    cleanup,
    handleResize,
    isLoaded,
    viewMode,
    layerCount,
    currentLayer,
    currentZ,
    progress,
    isPlaying,
    playSpeed,
    features,
  }
}
