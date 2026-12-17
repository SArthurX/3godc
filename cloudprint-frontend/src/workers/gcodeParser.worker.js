/**
 * G-code Parser Worker
 * CloudPrint — 解析 OrcaSlicer G-code，輸出擠出路徑線段、圓弧細分與層高供 Three.js 立體著色繪製
 *
 * 輸入：{ file: File, bedCenter: [x, y] } 或 { url: string, bedCenter: [x, y] }
 * 輸出：{
 *   ok: true,
 *   positions: Float32Array  // 每段 6 個值 (起點 xyz, 終點 xyz)，已轉為 Three.js Y-up 座標
 *   types: Uint8Array        // 每段的路徑類型 index（對應 typeNames）
 *   typeNames: string[]      // OrcaSlicer ;TYPE: 名稱
 *   layerEnds: Uint32Array   // 每層結束時的累計線段數
 *   layerZ: Float32Array     // 每層高度 (mm)
 *   layerHeight: number      // 推估主要層高 (mm)
 *   bounds: { min: [x,y,z], max: [x,y,z] }  // 不含第一層之前的起始擠出線
 * }
 */

const INITIAL_CAPACITY = 1 << 18

function extractEmbeddedThumbnail(text) {
  // 僅掃描前 512KB，尋找 OrcaSlicer / PrusaSlicer 內嵌的 PNG/JPG 縮圖（挑最大張）
  const head = text.length > 524288 ? text.slice(0, 524288) : text
  const re = /;\s*thumbnail(?:_(JPG|PNG))?\s+begin\s+(\d+)x(\d+)\s+\d+\r?\n([\s\S]*?);\s*thumbnail(?:_(?:JPG|PNG))?\s+end/gi
  let bestArea = 0
  let bestUrl = ''
  let match
  while ((match = re.exec(head)) !== null) {
    const kind = (match[1] || 'PNG').toUpperCase()
    const w = parseInt(match[2], 10) || 0
    const h = parseInt(match[3], 10) || 0
    const area = w * h
    if (area <= bestArea) continue
    const b64 = match[4].replace(/^;\s*/gm, '').replace(/\s+/g, '')
    if (b64.length < 64) continue
    const mime = kind === 'JPG' ? 'image/jpeg' : 'image/png'
    bestArea = area
    bestUrl = `data:${mime};base64,${b64}`
  }
  return bestUrl
}

self.onmessage = async (event) => {
  try {
    const { file, url, bedCenter, preferEmbeddedThumbnail } = event.data
    const text = url ? await fetchText(url) : await file.text()
    if (preferEmbeddedThumbnail) {
      const embedded = extractEmbeddedThumbnail(text)
      if (embedded) {
        self.postMessage({ ok: true, thumbnailDataUrl: embedded })
        return
      }
    }
    const result = parseGcode(text, bedCenter)
    self.postMessage({ ok: true, ...result }, [
      result.positions.buffer,
      result.types.buffer,
      result.layerEnds.buffer,
      result.layerZ.buffer,
    ])
  } catch (err) {
    self.postMessage({ ok: false, error: err?.message || String(err) })
  }
}

async function fetchText(url) {
  const resp = await fetch(url)
  if (!resp.ok) {
    throw new Error(resp.status === 404 ? '找不到切片檔案，請重新上傳' : '切片檔案下載失敗，請稍後再試')
  }
  return resp.text()
}

function estimateLayerHeight(layerZ) {
  if (!layerZ || layerZ.length < 2) return 0.2
  const buckets = new Map()
  for (let i = 1; i < layerZ.length; i++) {
    const dz = layerZ[i] - layerZ[i - 1]
    if (dz >= 0.05 && dz <= 0.6) {
      const key = Math.round(dz * 100) / 100
      buckets.set(key, (buckets.get(key) || 0) + 1)
    }
  }
  let bestHeight = 0.2
  let bestCount = 0
  for (const [h, count] of buckets.entries()) {
    if (count > bestCount) {
      bestCount = count
      bestHeight = h
    }
  }
  return Math.min(0.4, Math.max(0.08, bestHeight))
}

function parseGcode(text, [cx, cy]) {
  let positions = new Float32Array(INITIAL_CAPACITY * 6)
  let types = new Uint8Array(INITIAL_CAPACITY)
  let segCount = 0

  const typeNames = []
  const typeIndex = new Map()
  let currentType = getTypeIndex('Custom')

  const layerEnds = []
  const layerZ = []
  let layerIdx = -1

  // 機台狀態（Klipper 語意：G91 時 E 也視為相對）
  let x = 0, y = 0, z = 0, e = 0
  let absXYZ = true
  let absE = true

  const min = [Infinity, Infinity, Infinity]
  const max = [-Infinity, -Infinity, -Infinity]

  function getTypeIndex(name) {
    let idx = typeIndex.get(name)
    if (idx === undefined) {
      idx = typeNames.length
      typeNames.push(name)
      typeIndex.set(name, idx)
    }
    return idx
  }

  function grow() {
    const nextPositions = new Float32Array(positions.length * 2)
    nextPositions.set(positions)
    positions = nextPositions
    const nextTypes = new Uint8Array(types.length * 2)
    nextTypes.set(types)
    types = nextTypes
  }

  function pushSegment(x0, y0, z0, x1, y1, z1) {
    if (segCount >= types.length) grow()
    // 印表機 Z-up → Three.js Y-up，並以熱床中心為原點
    const o = segCount * 6
    const ax = x0 - cx, ay = z0, az = cy - y0
    const bx = x1 - cx, by = z1, bz = cy - y1
    positions[o] = ax
    positions[o + 1] = ay
    positions[o + 2] = az
    positions[o + 3] = bx
    positions[o + 4] = by
    positions[o + 5] = bz
    types[segCount] = currentType
    segCount++

    // 外框只計入正式層（排除起始擠出線，避免鏡頭偏移）
    if (layerIdx < 0) return
    if (bx < min[0]) min[0] = bx
    if (by < min[1]) min[1] = by
    if (bz < min[2]) min[2] = bz
    if (bx > max[0]) max[0] = bx
    if (by > max[1]) max[1] = by
    if (bz > max[2]) max[2] = bz
  }

  function pushArcSegments(x0, y0, z0, x1, y1, z1, ioff, joff, clockwise) {
    const centerX = x0 + ioff
    const centerY = y0 + joff
    const radius = Math.hypot(ioff, joff)
    if (!(radius > 0.01)) {
      pushSegment(x0, y0, z0, x1, y1, z1)
      return
    }
    const startAngle = Math.atan2(y0 - centerY, x0 - centerX)
    const endAngle = Math.atan2(y1 - centerY, x1 - centerX)
    let sweep = endAngle - startAngle
    if (clockwise) {
      if (sweep >= 0) sweep -= Math.PI * 2
      if (Math.abs(x1 - x0) < 1e-4 && Math.abs(y1 - y0) < 1e-4) sweep = -Math.PI * 2
    } else {
      if (sweep <= 0) sweep += Math.PI * 2
      if (Math.abs(x1 - x0) < 1e-4 && Math.abs(y1 - y0) < 1e-4) sweep = Math.PI * 2
    }

    const arcLen = Math.abs(sweep) * radius
    const steps = Math.max(2, Math.min(28, Math.ceil(arcLen / 1.2)))
    let px = x0, py = y0, pz = z0
    for (let s = 1; s <= steps; s++) {
      const t = s / steps
      const ang = startAngle + sweep * t
      const qx = s === steps ? x1 : centerX + Math.cos(ang) * radius
      const qy = s === steps ? y1 : centerY + Math.sin(ang) * radius
      const qz = z0 + (z1 - z0) * t
      pushSegment(px, py, pz, qx, qy, qz)
      px = qx
      py = qy
      pz = qz
    }
  }

  const lines = text.split('\n')
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]
    const first = raw.charCodeAt(0)

    // ── 註解行：層變更、高度、路徑類型（相容 Klipper/Marlin 與 Bambu Lab 註解格式） ──
    if (first === 59 /* ; */) {
      if (raw.startsWith(';LAYER_CHANGE') || raw.startsWith('; CHANGE_LAYER')) {
        if (layerIdx >= 0) layerEnds[layerIdx] = segCount
        layerIdx++
        layerZ[layerIdx] = z
      } else if (raw.startsWith(';Z:')) {
        const parsedZ = parseFloat(raw.slice(3))
        if (layerIdx >= 0 && Number.isFinite(parsedZ)) layerZ[layerIdx] = parsedZ
      } else if (raw.startsWith('; Z_HEIGHT:')) {
        const parsedZ = parseFloat(raw.slice(11))
        if (layerIdx >= 0 && Number.isFinite(parsedZ)) layerZ[layerIdx] = parsedZ
      } else if (raw.startsWith(';TYPE:')) {
        const name = raw.slice(6).trim()
        if (name) currentType = getTypeIndex(name)
      } else if (raw.startsWith('; FEATURE:')) {
        const name = raw.slice(10).trim()
        if (name) currentType = getTypeIndex(name)
      }
      continue
    }

    if (first !== 71 /* G */ && first !== 77 /* M */) continue

    const semi = raw.indexOf(';')
    const code = (semi >= 0 ? raw.slice(0, semi) : raw).trim()
    const tokens = code.split(/\s+/)
    const cmd = tokens[0]

    if (cmd === 'G0' || cmd === 'G1' || cmd === 'G2' || cmd === 'G3') {
      let nx = x, ny = y, nz = z
      let ioff = 0, joff = 0
      let hasIJ = false
      let de = 0
      for (let t = 1; t < tokens.length; t++) {
        const tok = tokens[t]
        const v = parseFloat(tok.slice(1))
        if (Number.isNaN(v)) continue
        switch (tok.charCodeAt(0)) {
          case 88: nx = absXYZ ? v : x + v; break // X
          case 89: ny = absXYZ ? v : y + v; break // Y
          case 90: nz = absXYZ ? v : z + v; break // Z
          case 73: ioff = v; hasIJ = true; break  // I
          case 74: joff = v; hasIJ = true; break  // J
          case 69: // E
            if (absXYZ && absE) {
              de = v - e
              e = v
            } else {
              de = v
              e += v
            }
            break
        }
      }
      // 只畫實際擠出且有位移的路徑（排除空跑、回抽、擦嘴）
      if (de > 0 && (nx !== x || ny !== y || nz !== z || hasIJ)) {
        if ((cmd === 'G2' || cmd === 'G3') && hasIJ) {
          pushArcSegments(x, y, z, nx, ny, nz, ioff, joff, cmd === 'G2')
        } else {
          pushSegment(x, y, z, nx, ny, nz)
        }
      }
      x = nx
      y = ny
      z = nz
    } else if (cmd === 'G92') {
      for (let t = 1; t < tokens.length; t++) {
        const tok = tokens[t]
        const v = parseFloat(tok.slice(1))
        if (Number.isNaN(v)) continue
        switch (tok.charCodeAt(0)) {
          case 88: x = v; break
          case 89: y = v; break
          case 90: z = v; break
          case 69: e = v; break
        }
      }
    } else if (cmd === 'G90') {
      absXYZ = true
    } else if (cmd === 'G91') {
      absXYZ = false
    } else if (cmd === 'M82') {
      absE = true
    } else if (cmd === 'M83') {
      absE = false
    }
  }

  if (layerIdx >= 0) {
    layerEnds[layerIdx] = segCount
  } else {
    // 沒有 ;LAYER_CHANGE 標記（非 OrcaSlicer 輸出）：視為單一層
    layerEnds.push(segCount)
    layerZ.push(z)
  }

  if (segCount === 0) {
    throw new Error('檔案中找不到任何擠出路徑，請確認這是有效的 G-code 檔案')
  }

  // 若 G-code 缺乏層標記（layerIdx < 0）導致 bounds 未更新，改從所有已解析線段計算有效外框，避免鏡頭座標變 NaN
  if (!Number.isFinite(min[0]) || !Number.isFinite(max[0])) {
    for (let i = 0; i < segCount; i++) {
      const o = i * 6
      const bx = positions[o + 3]
      const by = positions[o + 4]
      const bz = positions[o + 5]
      if (bx < min[0]) min[0] = bx
      if (by < min[1]) min[1] = by
      if (bz < min[2]) min[2] = bz
      if (bx > max[0]) max[0] = bx
      if (by > max[1]) max[1] = by
      if (bz > max[2]) max[2] = bz
    }
  }

  const finalLayerZ = Float32Array.from(layerZ)

  return {
    positions: positions.slice(0, segCount * 6),
    types: types.slice(0, segCount),
    typeNames,
    layerEnds: Uint32Array.from(layerEnds),
    layerZ: finalLayerZ,
    layerHeight: estimateLayerHeight(finalLayerZ),
    bounds: { min, max },
  }
}
