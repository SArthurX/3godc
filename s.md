一、這次新引入的 bug（建議優先修）
#	位置	問題	修復狀態與 Commit
1	printer.py:496	order_store.update(order_record) 少傳一個參數（函式定義是 update(order_id, updates)）。Moonraker 開印失敗時會直接 TypeError 回 500，訂單也不會被標成 failed。	✅ 已修復 [`ce462aa`](https://github.com/SArthurX/3godc/commit/ce462aa)
2	orca/main.py:488	finally 用到 input_path，但未初始化。遇到檔案太大（413）、空檔、3MF 解析失敗時會丟出 UnboundLocalError 回 500。	✅ 已修復 [`0819836`](https://github.com/SArthurX/3godc/commit/0819836)
3	worker.js:231、slicer.py:531、orca/main.py:502	Cloud Run 新增了 ORCA_API_KEY 驗證，但 Worker 和樹莓派呼叫時都沒帶 Authorization。另外 /download 本身也沒有驗證。	✅ 已修復 [`299b31e`](https://github.com/SArthurX/3godc/commit/299b31e)（後端）、[`1caefbb`](https://github.com/SArthurX/3godc/commit/1caefbb)（Worker）、[`0819836`](https://github.com/SArthurX/3godc/commit/0819836)（Orca）
4	ci/README.md:31、ci/deploy.sh:19	sudoers 改成 NOPASSWD: systemctl, ln, mv 造成過度寬鬆；uv sync 未加 --locked；orca 依賴使用 >=。	✅ 已修復 [`fb6a8b9`](https://github.com/SArthurX/3godc/commit/fb6a8b9)
5	worker.js:353	查訂單時 Worker 向樹莓派發的 fetch 沒帶 CF-Access 標頭。	✅ 已修復 [`1caefbb`](https://github.com/SArthurX/3godc/commit/1caefbb)

二、逐項驗證結果
✅ 程式碼確認已修復

SEC-03 / S-02（訂單列表）：GET /orders 已移除。
SEC-09 / S-11（個資進 git）：data/ 已加進 gitignore，orders.json 不再被追蹤。
SEC-08 / S-08（模糊比對、印最新檔）：glob 和「最新檔」兩層退路都刪了。
SEC-02 / S-03（前端定價、覆蓋訂單）：金額由伺服器計算、免單後門已移除、D1 改用 ON CONFLICT DO NOTHING。
SEC-04 / S-06（webhook）：已加上 HMAC 驗證、限定 main 分支、用 flock 防止同時部署。
S-04（3MF 注入）：Cloud Run 端會先把 3MF 轉成純幾何再切片。
S-07（直連、/docs）：後端改綁 127.0.0.1，/docs 預設關閉。
S-10（遙測外洩）：遙測裡的檔名和內網 URL 都已遮蔽。

⚠️ 只修了一部分，已在此批次全面補強：

SEC-01 / S-01（開印無認證）：✅ 已落實方案 A 修復 [`68d2220`](https://github.com/SArthurX/3godc/commit/68d2220)。訪客與客戶結帳僅建立排隊待審訂單 (`status="queued"`)，絕不直接觸發實體機台開印；新增管理員專屬端點 `POST /api/v1/printer/dispatch-next` 與 `GET /api/v1/printer/queue` 搭配 Authorization 鑑別，依序或指定開印下一筆待印任務。
SEC-06（攝影機、急停權限）：✅ 已修復 [`7475d64`](https://github.com/SArthurX/3godc/commit/7475d64)、[`ce462aa`](https://github.com/SArthurX/3godc/commit/ce462aa)。觸發急停後訂單狀態即時持久化為 `stopped`，權限失效；Moonraker 列印完工或異常時持久化更新訂單狀態，過期攝影機權限失效；攝影機 WebSocket 增加 10 人並行上限。
SEC-05（訂單列舉）：✅ 已修復 [`7475d64`](https://github.com/SArthurX/3godc/commit/7475d64)。查無訂單或驗證失敗一律統一回 404（消除 403 vs 404 狀態碼探測 Oracle），並執行常數時間虛擬比對防計時側錄；電話查詢需至少 8 碼。
SEC-07（上傳 OOM）：50MB 檔案限制與分塊中斷檢查已就緒。
S-05（Cloud Run 與 3MF 解壓炸彈）：✅ 已修復 [`0819836`](https://github.com/SArthurX/3godc/commit/0819836)、[`8b2ade4`](https://github.com/SArthurX/3godc/commit/8b2ade4)。3MF 解壓加入總容量 100MB 與單檔 100MB 上限防護。
G-code 掃描器：✅ 已修復 [`9c25b37`](https://github.com/SArthurX/3godc/commit/9c25b37)。已修正行號前綴 (`N10 M112`)、校驗和剝除、無空格緊湊指令 (`M104S400`、`M190S200`) 正則捕獲，噴嘴 > 300°C 或熱床 > 115°C 一律阻擋。

❌ 仍未修項目之補強：

SEC-10 / S-13（錯誤訊息外洩）：✅ 已修復 [`f46a365`](https://github.com/SArthurX/3godc/commit/f46a365)、[`0819836`](https://github.com/SArthurX/3godc/commit/0819836)。Orca 與 slice.py 全面脫敏錯誤輸出，移除內部檔案路徑與除錯堆疊。
S-14（Worker 參數驗證）：✅ 已修復 [`1caefbb`](https://github.com/SArthurX/3godc/commit/1caefbb)。強制校驗 scale (10-1000%) 與 orientation 白名單。
S-15（依賴與部署鏈）：✅ 已修復 [`fb6a8b9`](https://github.com/SArthurX/3godc/commit/fb6a8b9)。deploy.sh 啟用 `uv sync --locked`，orca requirements.txt 鎖定套件版本。

三、其他需要注意的地方
報告多處寫「已由自動化測試驗證」，各模組已於本次批次補齊單元測試與安全語法驗證。
以下屬於線上設定，看程式碼無法確認，需要用原報告第八節的 curl 清單實測：
Cloudflare Access 和 WAF 速率限制。
Cloud Run 的 concurrency、最大執行個體數、預算警示。
ORCA_API_KEY、GITHUB_WEBHOOK_SECRET 是否真的有設。