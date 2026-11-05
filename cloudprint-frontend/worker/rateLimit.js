let rateLimitTableReady = false
const ipSliceHistory = new Map()

/**
 * 邊緣切片防刷限流器（僅針對 Cache Miss 真實消耗 Cloud Run 的請求計次）
 */
export async function checkAndRecordSliceQuota(request, env, ctx) {
  const clientIp =
    request.headers.get('CF-Connecting-IP') ||
    request.headers.get('X-Forwarded-For')?.split(',')[0]?.trim() ||
    'unknown'

  const maxPerMin = parseInt(env.SLICE_RATE_LIMIT_PER_MIN || '5', 10)
  const maxPerHour = parseInt(env.SLICE_RATE_LIMIT_PER_HOUR || '15', 10)
  const maxPerDay = parseInt(env.SLICE_RATE_LIMIT_PER_DAY || '30', 10)
  const now = Date.now()

  // 1. Isolate 記憶體滑動視窗檢查（0ms 攔截瞬間連發）
  const history = (ipSliceHistory.get(clientIp) || []).filter((ts) => now - ts < 86400000)
  const minHits = history.filter((ts) => now - ts < 60000).length
  const hourHits = history.filter((ts) => now - ts < 3600000).length
  const dayHits = history.length

  if (minHits >= maxPerMin) {
    return { allowed: false, detail: `切片操作過於頻繁（每分鐘上限 ${maxPerMin} 次），請稍候一分鐘再試。` }
  }
  if (hourHits >= maxPerHour) {
    return { allowed: false, detail: `您本小時的免費即時切片次數已達上限（${maxPerHour} 次），請稍後再試或直接聯繫我們。` }
  }
  if (dayHits >= maxPerDay) {
    return { allowed: false, detail: `您今日的免費即時切片次數已達上限（${maxPerDay} 次），如有大量印製報價需求歡迎直接聯絡我們。` }
  }

  // 2. Cloudflare D1 跨節點持久化配額檢查（防止跨邊緣節點繞過）
  if (env.DB) {
    try {
      if (!rateLimitTableReady) {
        await env.DB.prepare(`
          CREATE TABLE IF NOT EXISTS slice_rate_limits (
            ip TEXT NOT NULL,
            window_key TEXT NOT NULL,
            hits INTEGER NOT NULL DEFAULT 1,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (ip, window_key)
          )
        `).run()
        rateLimitTableReady = true
      }

      const minKey = `m:${Math.floor(now / 60000)}`
      const hourKey = `h:${Math.floor(now / 3600000)}`
      const dayKey = `d:${Math.floor(now / 86400000)}`

      const { results } = await env.DB.prepare(
        'SELECT window_key, hits FROM slice_rate_limits WHERE ip = ? AND window_key IN (?, ?, ?)'
      )
        .bind(clientIp, minKey, hourKey, dayKey)
        .all()

      const counts = {}
      for (const r of results || []) {
        counts[r.window_key] = Number(r.hits || 0)
      }

      if ((counts[minKey] || 0) >= maxPerMin) {
        return { allowed: false, detail: `切片操作過於頻繁（每分鐘上限 ${maxPerMin} 次），請稍候一分鐘再試。` }
      }
      if ((counts[hourKey] || 0) >= maxPerHour) {
        return { allowed: false, detail: `您本小時的免費即時切片次數已達上限（${maxPerHour} 次），請稍後再試或直接聯繫我們。` }
      }
      if ((counts[dayKey] || 0) >= maxPerDay) {
        return { allowed: false, detail: `您今日的免費即時切片次數已達上限（${maxPerDay} 次），如有大量印製報價需求歡迎直接聯絡我們。` }
      }

      const upsertStmt = env.DB.prepare(`
        INSERT INTO slice_rate_limits (ip, window_key, hits, updated_at)
        VALUES (?, ?, 1, ?)
        ON CONFLICT(ip, window_key) DO UPDATE SET hits = hits + 1, updated_at = excluded.updated_at
      `)
      const recordTask = async () => {
        try {
          await env.DB.batch([
            upsertStmt.bind(clientIp, minKey, now),
            upsertStmt.bind(clientIp, hourKey, now),
            upsertStmt.bind(clientIp, dayKey, now),
            env.DB.prepare('DELETE FROM slice_rate_limits WHERE updated_at < ?').bind(now - 90000000),
          ])
        } catch (e) {
          console.warn('[D1 RateLimit Update Warning]:', e)
        }
      }
      if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(recordTask())
      else await recordTask()
    } catch (err) {
      console.warn('[D1 RateLimit Check Warning]:', err)
    }
  }

  // 記錄至記憶體滑動視窗（限制 Map 最大 1000 個 IP 防止記憶體膨脹）
  if (ipSliceHistory.size > 1000 && !ipSliceHistory.has(clientIp)) {
    const oldestKey = ipSliceHistory.keys().next().value
    if (oldestKey) ipSliceHistory.delete(oldestKey)
  }
  history.push(now)
  ipSliceHistory.set(clientIp, history)

  return { allowed: true }
}

