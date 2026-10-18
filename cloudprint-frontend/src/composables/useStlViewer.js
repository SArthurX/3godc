import { ref, computed } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { STLLoader } from 'three/addons/loaders/STLLoader.js'

/**
 * Three.js STL Viewer Composable
 * CloudPrint — Japanese Atelier & Ceramic Craft Design System
 */
export function useStlViewer() {
  const dimensions = ref({ x: 0, y: 0, z: 0 })

  // Ender 3 V3 KE build plate limits: 220 × 220 × 240 mm
  const isOversize = computed(() => {
    return dimensions.value.x > 220 || dimensions.value.y > 220 || dimensions.value.z > 240
  })

  let scene = null
  let camera = null
  let renderer = null
  let controls = null
  let currentMesh = null
  let gridHelper = null
  let shadowPlane = null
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
    controls.maxPolarAngle = Math.PI / 2 + 0.05 // Prevent camera from going too far below bed
    controls.minDistance = 30
    controls.maxDistance = 800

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

    // ── Grid Floor (Build Plate 220 × 220 mm) ──────
    // Center line: stone #C4B8A9, grid lines: clay #E0D5C8
    gridHelper = new THREE.GridHelper(220, 22, 0xC4B8A9, 0xE0D5C8)
    gridHelper.position.y = 0
    scene.add(gridHelper)

    // Subtle soft shadow ground plane
    const shadowGeo = new THREE.PlaneGeometry(300, 300)
    const shadowMat = new THREE.ShadowMaterial({ opacity: 0.12 })
    shadowPlane = new THREE.Mesh(shadowGeo, shadowMat)
    shadowPlane.rotation.x = -Math.PI / 2
    shadowPlane.position.y = -0.05
    shadowPlane.receiveShadow = true
    scene.add(shadowPlane)

    // ── Resize Observer & Window Resize ───────────
    resizeObserver = new ResizeObserver(() => handleResize())
    resizeObserver.observe(containerEl)
    window.addEventListener('resize', handleResize)

    // ── Animation Loop ────────────────────────────
    animate()
  }

  /**
   * Loads and displays an STL model from an ArrayBuffer.
   * @param {ArrayBuffer} arrayBuffer - STL file binary content
   */
  const loadStl = (arrayBuffer) => {
    if (!scene) return

    // Clean up previous mesh
    if (currentMesh) {
      scene.remove(currentMesh)
      if (currentMesh.geometry) currentMesh.geometry.dispose()
      if (currentMesh.material) currentMesh.material.dispose()
      currentMesh = null
    }

    const loader = new STLLoader()
    const geometry = loader.parse(arrayBuffer)
    geometry.computeVertexNormals()
    geometry.computeBoundingBox()

    const box = geometry.boundingBox
    const size = new THREE.Vector3()
    box.getSize(size)

    // Update dimensions ref (rounded to 1 decimal place in mm)
    dimensions.value = {
      x: Math.round(size.x * 10) / 10,
      y: Math.round(size.y * 10) / 10,
      z: Math.round(size.z * 10) / 10,
    }

    // Center model at its origin
    geometry.center()

    // Warm clay-like material (#D4C4B0, roughness 0.7, metalness 0.05)
    const material = new THREE.MeshPhysicalMaterial({
      color: 0xD4C4B0,
      roughness: 0.7,
      metalness: 0.05,
      clearcoat: 0.08,
      clearcoatRoughness: 0.2,
    })

    currentMesh = new THREE.Mesh(geometry, material)
    currentMesh.castShadow = true
    currentMesh.receiveShadow = true

    // Place the bottom of the model flush on the build plate grid (y = 0)
    currentMesh.position.y = size.y / 2
    scene.add(currentMesh)

    // Auto-fit camera to model
    if (camera && controls) {
      const maxDim = Math.max(size.x, size.y, size.z, 40)
      const fov = camera.fov * (Math.PI / 180)
      let distance = (maxDim / 2) / Math.tan(fov / 2) * 1.8
      distance = Math.max(distance, 80)

      const targetY = size.y / 2
      controls.target.set(0, targetY, 0)

      camera.position.set(distance * 0.95, targetY + distance * 0.7, distance * 1.1)
      camera.near = Math.max(0.1, distance / 100)
      camera.far = Math.max(2000, distance * 20)
      camera.updateProjectionMatrix()
      controls.update()
    }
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

    if (currentMesh) {
      if (scene) scene.remove(currentMesh)
      if (currentMesh.geometry) currentMesh.geometry.dispose()
      if (currentMesh.material) currentMesh.material.dispose()
      currentMesh = null
    }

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
    dimensions,
    isOversize,
    cleanup,
  }
}
