/**
 * G-code Parser Worker
 * CloudPrint — 解析 OrcaSlicer G-code，輸出擠出路徑線段供 Three.js 繪製
 *
 * 輸入：{ file: File, bedCenter: [x, y] } 或 { url: string, bedCenter: [x, y] }
 * 輸出：{
 *   ok: true,
 *   positions: Float32Array  // 每段 6 個值 (起點 xyz, 終點 xyz)，已轉為 Three.js Y-up 座標
 *   types: Uint8Array        // 每段的路徑類型 index（對應 typeNames）
 *   typeNames: string[]      // OrcaSlicer ;TYPE: 名稱
 *   layerEnds: Uint32Array   // 每層結束時的累計線段數
 *   layerZ: Float32Array     // 每層高度 (mm)
 *   bounds: { min: [x,y,z], max: [x,y,z] }  // 不含第一層之前的起始擠出線
 * }
 */

const INITIAL_CAPACITY = 1 << 18

self.onmessage = async (event) => {
  try {
    const { file, url, bedCenter } = event.data
    const text = url ? await fetchText(url) : await file.text()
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

  let nozzleTarget = null
  let bedTarget = null
  const m190List = []
  const m140List = []
  const m109List = []
  const m104List = []

  const lines = text.split('\n')
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]
    const first = raw.charCodeAt(0)

    // ── 註解行：層變更、高度、路徑類型 ──
    if (first === 59 /* ; */) {
      if (raw.startsWith(';LAYER_CHANGE')) {
        if (layerIdx >= 0) layerEnds[layerIdx] = segCount
        layerIdx++
        layerZ[layerIdx] = z
      } else if (raw.startsWith(';Z:')) {
        if (layerIdx >= 0) layerZ[layerIdx] = parseFloat(raw.slice(3))
      } else if (raw.startsWith(';TYPE:')) {
        currentType = getTypeIndex(raw.slice(6).trim())
      } else if (i < 300) {
        // 前 300 行檢查是否有 Klipper 巨集傳入溫度參數
        const mMacroBed = raw.match(/(?:BED_TEMP|BED)=(\d+(?:\.\d+)?)/i)
        if (mMacroBed && !bedTarget) bedTarget = parseFloat(mMacroBed[1])
        const mMacroExt = raw.match(/(?:EXTRUDER_TEMP|EXTRUDER|NOZZLE)=(\d+(?:\.\d+)?)/i)
        if (mMacroExt && !nozzleTarget) nozzleTarget = parseFloat(mMacroExt[1])
      }
      continue
    }

    if (first !== 71 /* G */ && first !== 77 /* M */) continue

    const semi = raw.indexOf(';')
    const code = (semi >= 0 ? raw.slice(0, semi) : raw).trim()
    const tokens = code.split(/\s+/)
    const cmd = tokens[0]

    // 解析準備與升溫指令
    if (cmd === 'M104' || cmd === 'M109') {
      for (let t = 1; t < tokens.length; t++) {
        const tok = tokens[t]
        if (tok.startsWith('S') || tok.startsWith('s')) {
          const v = parseFloat(tok.slice(1))
          if (!Number.isNaN(v)) {
            if (cmd === 'M109') m109List.push(v)
            else m104List.push(v)
          }
        }
      }
    } else if (cmd === 'M140' || cmd === 'M190') {
      for (let t = 1; t < tokens.length; t++) {
        const tok = tokens[t]
        if (tok.startsWith('S') || tok.startsWith('s')) {
          const v = parseFloat(tok.slice(1))
          if (!Number.isNaN(v)) {
            if (cmd === 'M190') m190List.push(v)
            else m140List.push(v)
          }
        }
      }
    }

    if (cmd === 'G0' || cmd === 'G1' || cmd === 'G2' || cmd === 'G3') {
      let nx = x, ny = y, nz = z
      let de = 0
      for (let t = 1; t < tokens.length; t++) {
        const tok = tokens[t]
        const v = parseFloat(tok.slice(1))
        if (Number.isNaN(v)) continue
        switch (tok.charCodeAt(0)) {
          case 88: nx = absXYZ ? v : x + v; break // X
          case 89: ny = absXYZ ? v : y + v; break // Y
          case 90: nz = absXYZ ? v : z + v; break // Z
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
      // G2/G3 圓弧以弦線近似（OrcaSlicer 預設不輸出圓弧）
      if (de > 0 && (nx !== x || ny !== y || nz !== z)) {
        pushSegment(x, y, z, nx, ny, nz)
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

  // 確定目標溫度
  if (m190List.length > 0) bedTarget = m190List[m190List.length - 1]
  else if (m140List.length > 0) bedTarget = m140List[m140List.length - 1]

  if (m109List.length > 0) nozzleTarget = m109List[m109List.length - 1]
  else if (m104List.length > 0) {
    const valid = m104List.filter((t) => t >= 160)
    nozzleTarget = valid.length > 0 ? valid[valid.length - 1] : m104List[m104List.length - 1]
  }

  // 若開頭未找到，嘗試從結尾註解補全 (first_layer_temperature / first_layer_bed_temperature)
  if (!nozzleTarget || !bedTarget) {
    const tailLines = lines.slice(-100)
    for (const tl of tailLines) {
      if (!bedTarget) {
        const bm = tl.match(/;\s*(?:first_layer_bed_temperature|bed_temperature)\s*=\s*(\d+(?:\.\d+)?)/i)
        if (bm) bedTarget = parseFloat(bm[1])
      }
      if (!nozzleTarget) {
        const nm = tl.match(/;\s*(?:first_layer_temperature|nozzle_temperature)\s*=\s*(\d+(?:\.\d+)?)/i)
        if (nm) nozzleTarget = parseFloat(nm[1])
      }
    }
  }

  if (segCount === 0) {
    throw new Error('檔案中找不到任何擠出路徑，請確認這是有效的 G-code 檔案')
  }

  return {
    positions: positions.slice(0, segCount * 6),
    types: types.slice(0, segCount),
    typeNames,
    layerEnds: Uint32Array.from(layerEnds),
    layerZ: Float32Array.from(layerZ),
    bounds: { min, max },
    nozzleTarget: nozzleTarget && nozzleTarget > 0 ? nozzleTarget : 205,
    bedTarget: bedTarget && bedTarget > 0 ? bedTarget : 60,
  }
}
