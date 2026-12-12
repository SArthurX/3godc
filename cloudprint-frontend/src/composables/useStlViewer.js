import { ref, computed } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { STLLoader } from 'three/addons/loaders/STLLoader.js'

/**
 * Three.js STL Viewer Composable
 * CloudPrint — Japanese Atelier & Ceramic Craft Design System
 */
export function useStlViewer(buildVolumeRef = null) {
  // 原始（100%）尺寸與目前縮放比例；dimensions 為縮放後尺寸
  const baseDimensions = ref({ x: 0, y: 0, z: 0 })
  const scalePercent = ref(100)
  const dimensions = computed(() => {
    const k = scalePercent.value / 100
    const round = (v) => Math.round(v * k * 10) / 10
    return {
      x: round(baseDimensions.value.x),
      y: round(baseDimensions.value.y),
      z: round(baseDimensions.value.z),
    }
  })

  // 依據目前啟用 3MF 設定檔之成型體積判定是否超限（未設定時不觸發誤報）
  const isOversize = computed(() => {
    const limit = buildVolumeRef?.value
    if (!limit || !(limit.x > 0) || !(limit.y > 0) || !(limit.z > 0)) return false
    return dimensions.value.x > limit.x || dimensions.value.y > limit.y || dimensions.value.z > limit.z
  })

  let scene = null
  let camera = null
  let renderer = null
  let controls = null
  let currentMesh = null
  let baseHeight = 0 // 100% 時模型在 Three.js Y 軸的高度
  let baseFootprint = { x: 80, z: 80 } // 100% 時模型在 Three.js X/Z 軸的水平範圍
  let gridHelper = null
  let shadowPlane = null
  let scanGroup = null
  let scanLight = null
  let isSlicingState = false
  let currentColorHex = 0xD4C4B0
  let scanStartTime = 0
  let animationFrameId = null
  let resizeObserver = null
  let container = null

  const handleResize = () => {
    if (!container || !renderer || !camera) return
    const width = container.clientWidth
    const height = container.clientHeight
    if (width === 0 || height === 0) return

    camera.aspect = width / height
    camera.updateProjectionMatrix()
    renderer.setSize(width, height)
  }

  const animate = () => {
    animationFrameId = requestAnimationFrame(animate)
    if (controls) {
      controls.update()
    }
    if (scanGroup && isSlicingState && currentMesh) {
      const elapsed = (performance.now() - scanStartTime) / 1000
      const k = scalePercent.value / 100
      const maxH = Math.max(baseHeight * k, 10)
      // 使用餘弦波在模型底部 (0) 與頂部 (maxH) 之間平滑上下來回掃描
      const t = 0.5 - 0.5 * Math.cos(elapsed * 2.6)
      scanGroup.position.y = t * maxH
    }
    if (renderer && scene && camera) {
      renderer.render(scene, camera)
    }
  }

  /**
   * Initializes the Three.js scene, camera, renderer, and lighting.
   * @param {HTMLElement} containerEl - DOM container element
   */
  const initViewer = (containerEl) => {
    if (!containerEl) return
    cleanup()

    container = containerEl
    const width = containerEl.clientWidth || 400
    const height = containerEl.clientHeight || 400

    // ── Scene Setup ────────────────────────────────
    scene = new THREE.Scene()

    // ── Camera ────────────────────────────────────
    camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 2000)
    camera.position.set(180, 160, 200)

    // ── Renderer ──────────────────────────────────
    renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true, // Transparent background so CSS handles styling
      powerPreference: 'high-performance',
    })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    renderer.setSize(width, height)
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFSoftShadowMap
    renderer.setClearColor(0x000000, 0)

    containerEl.appendChild(renderer.domElement)

    // ── OrbitControls ─────────────────────────────
    controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.autoRotate = true
    controls.autoRotateSpeed = 0.5
    // 允許相機完全旋轉到底面仰視視角（0 ~ 179.4°），便於檢視挖洞模型內部與底層幾何
    controls.maxPolarAngle = Math.PI - 0.01
    controls.minDistance = 15
    controls.maxDistance = 800

    // 使用者手動拖曳旋轉時停止自動自轉，避免干擾細部觀察
    controls.addEventListener('start', () => {
      controls.autoRotate = false
    })

    // ── Warm Lighting (POPEYE & Ceramic Atelier) ───
    // Ambient light: warm cream #FDF8F0
    const ambientLight = new THREE.AmbientLight(0xFDF8F0, 1.3)
    scene.add(ambientLight)

    // Key directional light: warm gentle sunlight #FFF5E6
    const dirLight = new THREE.DirectionalLight(0xFFF5E6, 1.8)
    dirLight.position.set(160, 240, 140)
    dirLight.castShadow = true
    dirLight.shadow.mapSize.width = 1024
    dirLight.shadow.mapSize.height = 1024
    dirLight.shadow.camera.near = 10
    dirLight.shadow.camera.far = 700
    dirLight.shadow.bias = -0.0005
    const shadowBound = 160
    dirLight.shadow.camera.left = -shadowBound
    dirLight.shadow.camera.right = shadowBound
    dirLight.shadow.camera.top = shadowBound
    dirLight.shadow.camera.bottom = -shadowBound
    scene.add(dirLight)

    // Secondary fill light for soft dimensional depth #F5EBE1
    const fillLight = new THREE.DirectionalLight(0xF5EBE1, 0.8)
    fillLight.position.set(-160, 120, -120)
    scene.add(fillLight)

    // Bottom upward fill light: 自底部向上打光，讓從下往上看模型底面與挖洞時輪廓清晰立體
    const bottomLight = new THREE.DirectionalLight(0xF8F1E8, 1.2)
    bottomLight.position.set(40, -220, 40)
    scene.add(bottomLight)

    // ── Grid Floor (同步啟用 3MF 熱床跨距) ──────
    // Center line: stone #C4B8A9, grid lines: clay #E0D5C8
    // 微微下移 0.1mm 避免與模型底面 (y=0) 發生 Z-fighting 閃爍
    const limit = buildVolumeRef?.value
    const plateSize = Math.max(limit?.x || 220, limit?.y || 220)
    const divisions = Math.max(10, Math.round(plateSize / 10))
    gridHelper = new THREE.GridHelper(plateSize, divisions, 0xC4B8A9, 0xE0D5C8)
    gridHelper.position.y = -0.1
    scene.add(gridHelper)

    // Subtle soft shadow ground plane
    const shadowGeo = new THREE.PlaneGeometry(300, 300)
    const shadowMat = new THREE.ShadowMaterial({ opacity: 0.12 })
    shadowPlane = new THREE.Mesh(shadowGeo, shadowMat)
    shadowPlane.rotation.x = -Math.PI / 2
    shadowPlane.position.y = -0.15
    shadowPlane.receiveShadow = true
    scene.add(shadowPlane)

    // ── Resize Observer & Window Resize ───────────
    resizeObserver = new ResizeObserver(() => handleResize())
    resizeObserver.observe(containerEl)
    window.addEventListener('resize', handleResize)

    // ── Animation Loop ────────────────────────────
    animate()
  }

  const disposeCurrentGroup = () => {
    if (!currentMesh) return
    if (scene) scene.remove(currentMesh)
    currentMesh.traverse((child) => {
      if (child.geometry) child.geometry.dispose()
      if (child.material) {
        if (Array.isArray(child.material)) {
          child.material.forEach((m) => m.dispose())
        } else {
          child.material.dispose()
        }
      }
    })
    currentMesh = null
  }

  /**
   * Loads and displays one or multiple STL models from ArrayBuffers,
   * automatically arranging multiple models on the build plate grid.
   * @param {ArrayBuffer[]} arrayBuffers - List of STL binary buffers
   */
  const loadStls = (arrayBuffers) => {
    if (!scene) return
    const buffers = Array.isArray(arrayBuffers) ? arrayBuffers.filter(Boolean) : [arrayBuffers].filter(Boolean)
    if (buffers.length === 0) return

    disposeCurrentGroup()

    const loader = new STLLoader()
    const parsedItems = []

    for (const buf of buffers) {
      try {
        const geometry = loader.parse(buf)
        geometry.computeVertexNormals()
        // Convert STL Z-up to Three.js Y-up so the model stands as it will be printed
        geometry.rotateX(-Math.PI / 2)
        geometry.computeBoundingBox()

        const bbox = geometry.boundingBox
        const size = new THREE.Vector3()
        const center = new THREE.Vector3()
        bbox.getSize(size)
        bbox.getCenter(center)

        // 將每個模型水平置中於 (0, 0)，底部貼齊 y = 0（方便整個 Group 直接自 y = 0 等比例縮放）
        geometry.translate(-center.x, -bbox.min.y, -center.z)
        geometry.computeBoundingBox()

        parsedItems.push({ geometry, size })
      } catch (err) {
        console.warn('Skipped non-STL or invalid buffer in 3D preview:', err)
      }
    }

    if (parsedItems.length === 0) return

    // Warm clay-like material (default #D4C4B0, dynamically tintable via setColor)
    const material = new THREE.MeshPhysicalMaterial({
      color: currentColorHex,
      roughness: 0.65,
      metalness: 0.05,
      clearcoat: 0.08,
      clearcoatRoughness: 0.2,
      side: THREE.DoubleSide,
    })

    const group = new THREE.Group()
    const count = parsedItems.length
    const cols = Math.ceil(Math.sqrt(count))
    const rows = Math.ceil(count / cols)
    const gap = count > 1 ? 8 : 0

    const colWidths = new Array(cols).fill(0)
    const rowDepths = new Array(rows).fill(0)

    parsedItems.forEach((item, idx) => {
      const r = Math.floor(idx / cols)
      const c = idx % cols
      colWidths[c] = Math.max(colWidths[c], item.size.x)
      rowDepths[r] = Math.max(rowDepths[r], item.size.z)
    })

    const totalGridW = colWidths.reduce((a, b) => a + b, 0) + Math.max(0, cols - 1) * gap
    const totalGridD = rowDepths.reduce((a, b) => a + b, 0) + Math.max(0, rows - 1) * gap

    const colCenters = []
    let curX = -totalGridW / 2
    for (let c = 0; c < cols; c++) {
      colCenters.push(curX + colWidths[c] / 2)
      curX += colWidths[c] + gap
    }

    const rowCenters = []
    let curZ = -totalGridD / 2
    for (let r = 0; r < rows; r++) {
      rowCenters.push(curZ + rowDepths[r] / 2)
      curZ += rowDepths[r] + gap
    }

    let maxH = 0
    parsedItems.forEach((item, idx) => {
      const r = Math.floor(idx / cols)
      const c = idx % cols
      const mesh = new THREE.Mesh(item.geometry, material)
      mesh.castShadow = true
      mesh.receiveShadow = true
      mesh.position.set(colCenters[c], 0, rowCenters[r])
      group.add(mesh)
      maxH = Math.max(maxH, item.size.y)
    })

    // Printer coordinates (X = width, Y = depth, Z = height)
    baseDimensions.value = {
      x: totalGridW,
      y: totalGridD,
      z: maxH,
    }
    baseHeight = maxH
    baseFootprint = {
      x: Math.max(totalGridW, 30),
      z: Math.max(totalGridD, 30),
    }

    group.scale.setScalar(scalePercent.value / 100)
    group.position.set(0, 0, 0)
    currentMesh = group
    scene.add(currentMesh)

    // 建立或更新 3D 雷射切片掃描平面
    buildScanPlane()

    // Auto-fit camera to arranged models
    if (camera && controls) {
      const maxDim = Math.max(totalGridW, maxH, totalGridD, 40)
      const fov = camera.fov * (Math.PI / 180)
      let distance = ((maxDim / 2) / Math.tan(fov / 2)) * 1.85
      distance = Math.max(distance, 80)

      const targetY = maxH / 2
      controls.target.set(0, targetY, 0)

      camera.position.set(distance * 0.95, targetY + distance * 0.7, distance * 1.1)
      camera.near = Math.max(0.1, distance / 100)
      camera.far = Math.max(2000, distance * 20)
      camera.updateProjectionMatrix()
      controls.update()
    }
  }

  /**
   * Loads and displays a single STL model from an ArrayBuffer.
   * @param {ArrayBuffer} arrayBuffer - STL file binary content
   */
  const loadStl = (arrayBuffer) => {
    loadStls([arrayBuffer])
  }

  /**
   * 切換至底面仰視視角（從下往上看模型底部與內部挖洞）
   */
  const viewBottom = () => {
    if (!camera || !controls) return
    const targetY = (baseHeight * (scalePercent.value / 100)) / 2
    const maxDim = Math.max(dimensions.value.x, dimensions.value.y, dimensions.value.z, 40)
    const distance = Math.max(maxDim * 1.8, 100)

    controls.autoRotate = false
    controls.target.set(0, targetY, 0)
    // 仰角視角：相機置於模型下方偏前方，自下往上仰視底面與孔洞
    camera.position.set(0, targetY - distance * 0.95, distance * 0.3)
    controls.update()
  }

  /**
   * 重置回預設等角斜視俯角
   */
  const resetCamera = () => {
    if (!camera || !controls) return
    const targetY = (baseHeight * (scalePercent.value / 100)) / 2
    const maxDim = Math.max(dimensions.value.x, dimensions.value.y, dimensions.value.z, 40)
    const distance = Math.max(maxDim * 1.8, 100)

    controls.target.set(0, targetY, 0)
    camera.position.set(distance * 0.95, targetY + distance * 0.7, distance * 1.1)
    controls.update()
  }

  /**
   * 建立 3D 切片雷射掃描光平面與動態點光源（隨模型尺寸自適應）
   */
  const buildScanPlane = () => {
    if (!scene) return
    if (scanGroup) {
      scene.remove(scanGroup)
      scanGroup.traverse((child) => {
        if (child.geometry) child.geometry.dispose()
        if (child.material) child.material.dispose()
      })
      scanGroup = null
      scanLight = null
    }

    const k = scalePercent.value / 100
    const planeW = Math.min(220, Math.max(baseFootprint.x * k * 1.35, 50))
    const planeD = Math.min(220, Math.max(baseFootprint.z * k * 1.35, 50))

    scanGroup = new THREE.Group()
    scanGroup.visible = isSlicingState

    // 半透明琥珀陶土色雷射切面
    const planeGeo = new THREE.PlaneGeometry(planeW, planeD)
    const planeMat = new THREE.MeshBasicMaterial({
      color: 0xc4956a,
      transparent: true,
      opacity: 0.22,
      side: THREE.DoubleSide,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    })
    const planeMesh = new THREE.Mesh(planeGeo, planeMat)
    planeMesh.rotation.x = -Math.PI / 2
    scanGroup.add(planeMesh)

    // 切面外框高亮掃描線
    const edgesGeo = new THREE.EdgesGeometry(planeGeo)
    const edgesMat = new THREE.LineBasicMaterial({
      color: 0xd97736,
      transparent: true,
      opacity: 0.85,
    })
    const edgesLine = new THREE.LineSegments(edgesGeo, edgesMat)
    edgesLine.rotation.x = -Math.PI / 2
    scanGroup.add(edgesLine)

    // 隨切面移動的暖色掃描光，照亮模型當前被掃過的層紋表面
    scanLight = new THREE.PointLight(0xd97736, 3.2, Math.max(planeW, planeD) * 1.4, 1.5)
    scanLight.position.set(0, 2, 0)
    scanGroup.add(scanLight)

    scene.add(scanGroup)
  }

  /**
   * 切換 3D 切片雷射掃描動畫狀態
   * @param {boolean} active
   */
  const setSlicing = (active) => {
    isSlicingState = Boolean(active)
    if (isSlicingState) {
      scanStartTime = performance.now()
    }
    if (scanGroup) {
      scanGroup.visible = isSlicingState
    }
  }

  /**
   * 即時調整模型縮放比例（百分比），模型底部維持貼齊成型平台。
   * @param {number} percent
   */
  const setScale = (percent) => {
    scalePercent.value = percent
    if (!currentMesh) return
    const k = percent / 100
    currentMesh.scale.setScalar(k)
    currentMesh.position.y = 0
    buildScanPlane()
  }

  /**
   * 即時切換模型線材預覽顏色（例：切換 PLA/PETG 材質設定檔時免重載模型直接變色）。
   * @param {string|number} colorValue - Hex 色碼（例 '#D4C5B3'）
   */
  const setColor = (colorValue) => {
    const clean = typeof colorValue === 'string' ? colorValue.trim() : colorValue
    const parsed = clean ? new THREE.Color(clean) : new THREE.Color(0xD4C4B0)
    currentColorHex = parsed.getHex()
    if (!currentMesh) return
    currentMesh.traverse((child) => {
      if (child.isMesh && child.material && child.material.color) {
        child.material.color.copy(parsed)
      }
    })
  }

  /**
   * 切換材質或機台設定檔時動態更新熱床格線跨距。
   * @param {{ x?: number, y?: number, z?: number } | null} volume
   */
  const updateBuildPlate = (volume) => {
    if (!scene) return
    const plateSize = Math.max(Number(volume?.x) || 220, Number(volume?.y) || 220)
    const divisions = Math.max(10, Math.round(plateSize / 10))
    if (gridHelper) {
      scene.remove(gridHelper)
      if (gridHelper.geometry) gridHelper.geometry.dispose()
      if (gridHelper.material) gridHelper.material.dispose()
    }
    gridHelper = new THREE.GridHelper(plateSize, divisions, 0xC4B8A9, 0xE0D5C8)
    gridHelper.position.y = -0.1
    scene.add(gridHelper)
  }

  /**
   * Cleans up scene, meshes, renderer, listeners, and animation loop.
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

    disposeCurrentGroup()

    if (gridHelper) {
      if (scene) scene.remove(gridHelper)
      if (gridHelper.geometry) gridHelper.geometry.dispose()
      if (gridHelper.material) gridHelper.material.dispose()
      gridHelper = null
    }

    if (shadowPlane) {
      if (scene) scene.remove(shadowPlane)
      if (shadowPlane.geometry) shadowPlane.geometry.dispose()
      if (shadowPlane.material) shadowPlane.material.dispose()
      shadowPlane = null
    }

    if (scanGroup) {
      if (scene) scene.remove(scanGroup)
      scanGroup.traverse((child) => {
        if (child.geometry) child.geometry.dispose()
        if (child.material) child.material.dispose()
      })
      scanGroup = null
      scanLight = null
    }

    if (controls) {
      controls.dispose()
      controls = null
    }

    if (renderer) {
      if (renderer.domElement && renderer.domElement.parentElement) {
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
    initViewer,
    loadStl,
    loadStls,
    dimensions,
    baseDimensions,
    handleResize,
    setScale,
    setColor,
    updateBuildPlate,
    setSlicing,
    isOversize,
    viewBottom,
    resetCamera,
    cleanup,
  }
}
