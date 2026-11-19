-- CloudPrint Cloudflare D1 Database Schema
-- 執行方式：npx wrangler d1 execute cloudprint-storage --remote --file=./schema.sql

-- 1. 切片試算快取表 (Slice Estimate Cache)
-- 用於 0ms 命定性查詢，重複切片時無需喚醒 Cloud Run
CREATE TABLE IF NOT EXISTS slice_cache (
    job_id TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    scale INTEGER NOT NULL DEFAULT 100,
    orientation TEXT NOT NULL DEFAULT 'original',
    model_weight_g REAL NOT NULL,
    estimated_print_time_sec INTEGER NOT NULL,
    estimated_print_time_human TEXT NOT NULL,
    material_cost INTEGER NOT NULL,
    shipping_cost INTEGER NOT NULL DEFAULT 60,
    total_price INTEGER NOT NULL,
    stl_filename TEXT,
    remote_job_id TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_slice_cache_content ON slice_cache(content_hash);

-- 2. 訂單主表 (Orders)
-- 儲存客戶代印訂單、指派列印機、門市資料與狀態
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    printer_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued', -- pending_payment | queued | printing | completed | shipped | payment_failed | cancelled | failed | stopped
    customer_name TEXT,
    customer_phone TEXT,
    customer_email TEXT,
    shipping_method TEXT DEFAULT '7-ELEVEN',
    shipping_store_name TEXT,
    shipping_store_id TEXT,
    material_cost INTEGER NOT NULL,
    shipping_cost INTEGER NOT NULL DEFAULT 60,
    total_price INTEGER NOT NULL,
    raw_order_json TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_printer ON orders(printer_id);
CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at);

-- 3. IP 切片頻率與配額限制表 (Slice Rate Limits)
-- 僅記錄未命中快取、實際呼叫 Cloud Run 的切片次數，防止單一 IP 惡意消耗雲端預算
CREATE TABLE IF NOT EXISTS slice_rate_limits (
    ip TEXT NOT NULL,
    window_key TEXT NOT NULL,
    hits INTEGER NOT NULL DEFAULT 1,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (ip, window_key)
);
