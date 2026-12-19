"""
CloudPrint Mailer — HTML 與純文字信件樣板渲染（全欄位 XSS 跳脫與 URL 協議過濾）
"""

from __future__ import annotations

import html

from .config import MailerConfig, sanitize_header_text, sanitize_http_url
from .schemas import ContactInquiryPayload, OrderEmailPayload, OrderFeedbackNotifyPayload


def _render_shell(
    *,
    brand_name: str,
    eyebrow: str,
    title: str,
    intro: str,
    body_html: str,
    cta_url: str,
    cta_label: str,
    contact_email: str,
) -> str:
    safe_brand = html.escape(brand_name)
    safe_eyebrow = html.escape(eyebrow)
    safe_title = html.escape(title)
    safe_intro = html.escape(intro)
    safe_contact = html.escape(contact_email)
    cta_block = ""
    if cta_url:
        safe_url = html.escape(cta_url, quote=True)
        safe_cta = html.escape(cta_label)
        cta_block = f"""
        <div style="margin:28px 0 8px 0;text-align:center;">
          <a href="{safe_url}" target="_blank" rel="noopener noreferrer"
             style="display:inline-block;background:#C4714A;color:#FAF7F2;text-decoration:none;
                    padding:12px 28px;border-radius:6px;font-size:14px;font-weight:600;
                    letter-spacing:0.06em;">{safe_cta}</a>
        </div>
        <p style="margin:10px 0 0 0;font-size:12px;color:#8A7E74;text-align:center;word-break:break-all;">
          若按鈕無法點擊，請複製連結開啟：<br/>
          <a href="{safe_url}" style="color:#A65D3B;">{safe_url}</a>
        </p>
        """
    footer_contact = (
        f'如有任何疑問，請聯絡客服信箱：<a href="mailto:{safe_contact}" style="color:#A65D3B;">{safe_contact}</a>'
        if safe_contact
        else "此信件由系統自動發送，請勿直接回覆。"
    )
    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
</head>
<body style="margin:0;padding:0;background-color:#FAF7F2;color:#2C2623;font-family:-apple-system,BlinkMacSystemFont,'Noto Sans TC','PingFang TC','Microsoft JhengHei',sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#FAF7F2;padding:28px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:580px;background:#FFFFFF;border:1px solid #E5DDD2;border-radius:10px;overflow:hidden;">
          <tr>
            <td style="background:#F3EDE2;padding:22px 28px;border-bottom:1px solid #E5DDD2;">
              <div style="font-size:11px;letter-spacing:0.18em;text-transform:uppercase;color:#A65D3B;font-weight:600;">{safe_eyebrow}</div>
              <div style="font-size:20px;font-weight:700;color:#2C2623;margin-top:6px;">{safe_brand}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:28px;">
              <h1 style="margin:0 0 12px 0;font-size:20px;line-height:1.4;color:#2C2623;">{safe_title}</h1>
              <p style="margin:0 0 20px 0;font-size:14px;line-height:1.75;color:#524943;">{safe_intro}</p>
              {body_html}
              {cta_block}
            </td>
          </tr>
          <tr>
            <td style="background:#FAF7F2;padding:18px 28px;border-top:1px solid #E5DDD2;font-size:12px;line-height:1.6;color:#8A7E74;text-align:center;">
              {footer_contact}<br/>
              &copy; {safe_brand}
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _info_row(label: str, value: str, *, mono_highlight: bool = False) -> str:
    value_style = (
        "padding:8px 0;font-size:16px;color:#2C2623;font-weight:700;"
        "font-family:ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:0.06em;"
        if mono_highlight
        else "padding:8px 0;font-size:13px;color:#2C2623;font-weight:500;"
    )
    return (
        "<tr>"
        f'<td style="padding:8px 0;font-size:13px;color:#7A6F67;width:116px;vertical-align:top;">{html.escape(label)}</td>'
        f'<td style="{value_style}">{html.escape(value)}</td>'
        "</tr>"
    )


def _info_card(rows: list[str]) -> str:
    return (
        '<div style="background:#FAF7F2;border:1px solid #E5DDD2;border-radius:8px;padding:14px 18px;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
        + "".join(rows)
        + "</table></div>"
    )


def _format_store_display(store_name: str, store_id: str) -> str:
    clean_name = (store_name or "").strip()
    clean_id = (store_id or "").strip()
    if clean_id:
        return f"{clean_name}（店號 {clean_id}）" if clean_name else f"店號 {clean_id}"
    return clean_name


def _common_context(payload: OrderEmailPayload, cfg: MailerConfig) -> tuple[str, str, str, str, str, str]:
    brand = sanitize_header_text(payload.brand_name or cfg.from_name or "CloudPrint 3D", 80)
    oid = sanitize_header_text(payload.order_id, 64)
    customer_name = (payload.customer_name or "貴賓").strip()
    tracking_url = sanitize_http_url(payload.tracking_url)
    contact = (payload.contact_email or cfg.reply_to or "").strip()
    store_display = _format_store_display(payload.store_name, payload.store_id)
    return brand, oid, customer_name, tracking_url, contact, store_display


def render_payment_info_email(payload: OrderEmailPayload, cfg: MailerConfig) -> tuple[str, str, str]:
    brand, oid, customer_name, tracking_url, contact, store_display = _common_context(payload, cfg)

    kind = (payload.payment_kind or "").strip().lower()
    is_atm = kind == "atm" or (kind != "cvs" and bool(payload.v_account.strip()))
    bank_code = payload.bank_code.strip()
    v_account = payload.v_account.strip()
    payment_no = payload.payment_no.strip()
    expire_date = payload.expire_date.strip()

    rows = [_info_row("訂單編號", oid), _info_row("訂單狀態", "已取號，等待付款入帳")]
    if payload.total_price is not None:
        rows.append(_info_row("應付金額", f"NT$ {payload.total_price:,}"))
    if store_display:
        rows.append(_info_row("取件門市", store_display))

    payment_rows: list[str] = []
    if is_atm:
        if bank_code:
            payment_rows.append(_info_row("銀行代碼", bank_code))
        if v_account:
            payment_rows.append(_info_row("虛擬帳號", v_account, mono_highlight=True))
    elif payment_no:
        payment_rows.append(_info_row("繳費代碼", payment_no, mono_highlight=True))

    if payload.total_price is not None:
        payment_rows.append(_info_row("繳費金額", f"NT$ {payload.total_price:,}"))
    if expire_date:
        payment_rows.append(_info_row("繳費期限", expire_date))

    payment_box_title = "🏦 ATM 虛擬轉帳資訊" if is_atm else "🏪 超商代碼繳費資訊"
    payment_hint = (
        "請使用任一網銀、行動銀行或實體 ATM 轉入上述專屬虛擬帳號。轉帳完成後系統將於數分鐘內自動對帳，入帳後即正式排入列印佇列並寄出「已付款確認信」。"
        if is_atm
        else "請至四大超商多媒體機台輸入代碼列印繳費單完成繳費。繳費完成後系統將自動對帳、排入列印佇列並寄出「已付款確認信」。"
    )
    payment_box_html = (
        '<div style="margin-bottom:16px;padding:16px 18px;background:#F3EDE2;border-left:3px solid #C4714A;border-radius:6px;">'
        f'<div style="font-size:14px;font-weight:700;color:#2C2623;margin-bottom:8px;">{html.escape(payment_box_title)}</div>'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
        + "".join(payment_rows)
        + "</table>"
        f'<p style="margin:10px 0 0 0;font-size:12px;line-height:1.65;color:#524943;">{html.escape(payment_hint)}</p>'
        "</div>"
    )

    subject = sanitize_header_text(
        f"【{brand}】{'ATM 轉帳帳號' if is_atm else '超商繳費代碼'}已產生（請於期限內付款）— #{oid}"
    )
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="PAYMENT INFO ISSUED",
        title=f"{customer_name} 您好，您的{'轉帳帳號' if is_atm else '繳費代碼'}已產生",
        intro="我們已收到您的訂單並取得專屬繳費資訊。您可隨時透過下方訂單連結查看或一鍵複製轉帳資訊，付款入帳後將立即安排列印。",
        body_html=payment_box_html + _info_card(rows),
        cta_url=tracking_url,
        cta_label="查看訂單與複製繳費資訊",
        contact_email=contact,
    )

    text_lines = [
        f"【{brand}】{'ATM 虛擬帳號取號成功' if is_atm else '超商繳費代碼已產生'}",
        "",
        f"{customer_name} 您好，訂單 #{oid} 的專屬繳費資訊如下：",
    ]
    if is_atm:
        if bank_code:
            text_lines.append(f"- 銀行代碼：{bank_code}")
        if v_account:
            text_lines.append(f"- 虛擬帳號：{v_account}")
    elif payment_no:
        text_lines.append(f"- 超商繳費代碼：{payment_no}")
    if payload.total_price is not None:
        text_lines.append(f"- 應繳金額：NT$ {payload.total_price:,}")
    if expire_date:
        text_lines.append(f"- 繳費期限：{expire_date}")
    if store_display:
        text_lines.append(f"- 取件門市：{store_display}")
    text_lines.extend(["", "付款入帳後系統將自動排入列印佇列，並再次寄出已付款確認信通知您。"])
    if tracking_url:
        text_lines.extend(["", f"專屬訂單追蹤連結：{tracking_url}"])
    if contact:
        text_lines.extend(["", f"客服信箱：{contact}"])
    return subject, html_body, "\n".join(text_lines)


def render_order_confirmed_email(payload: OrderEmailPayload, cfg: MailerConfig) -> tuple[str, str, str]:
    brand, oid, customer_name, tracking_url, contact, store_display = _common_context(payload, cfg)

    rows = [
        _info_row("訂單編號", oid),
        _info_row("付款與狀態", f"{payload.payment_label}，已排入列印佇列"),
    ]
    if payload.queue_position is not None and payload.queue_position > 0:
        rows.append(_info_row("目前排隊順位", f"第 {payload.queue_position} 位"))
    if payload.weight_g is not None and payload.weight_g > 0:
        rows.append(_info_row("預估耗材克重", f"{round(payload.weight_g, 1)} g"))
    if payload.total_price is not None:
        price_note = f"NT$ {payload.total_price:,}"
        if payload.discount > 0:
            price_note += f"（已折抵 NT$ {payload.discount:,}）"
        rows.append(_info_row("訂單金額", price_note))
    if store_display:
        rows.append(_info_row("取件門市", store_display))
    if payload.store_address.strip():
        rows.append(_info_row("門市地址", payload.store_address.strip()))

    subject = sanitize_header_text(f"【{brand}】已付款確認！訂單已排入列印佇列 — #{oid}")
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="ORDER CONFIRMED",
        title=f"{customer_name} 您好，我們已收到您的款項與訂單",
        intro="您的款項已確認入帳，訂單正式排入 3D 列印佇列。開印時我們會寄信通知您，屆時可透過專屬追蹤連結觀看即時畫面與進度，完工時也會附上高畫質縮時影片連結。",
        body_html=_info_card(rows),
        cta_url=tracking_url,
        cta_label="查看訂單進度與即時監控",
        contact_email=contact,
    )

    text_lines = [
        f"【{brand}】訂單已確認並排入列印佇列",
        "",
        f"{customer_name} 您好，我們已收到您的 3D 列印訂單並排入佇列：",
        f"- 訂單編號：{oid}",
        f"- 訂單狀態：已確認（{payload.payment_label}）",
    ]
    if payload.queue_position:
        text_lines.append(f"- 排隊順位：第 {payload.queue_position} 位")
    if payload.total_price is not None:
        text_lines.append(f"- 訂單金額：NT$ {payload.total_price:,}")
    if store_display:
        text_lines.append(f"- 取件門市：{store_display}")
    if tracking_url:
        text_lines.extend(["", f"專屬訂單追蹤連結：{tracking_url}"])
    if contact:
        text_lines.extend(["", f"客服信箱：{contact}"])
    return subject, html_body, "\n".join(text_lines)


def render_order_printing_email(payload: OrderEmailPayload, cfg: MailerConfig) -> tuple[str, str, str]:
    brand, oid, customer_name, tracking_url, contact, store_display = _common_context(payload, cfg)

    rows = [_info_row("訂單編號", oid), _info_row("列印狀態", "已上機開印中")]
    if payload.printer_name.strip():
        rows.append(_info_row("執印機台", payload.printer_name.strip()))
    if payload.weight_g is not None and payload.weight_g > 0:
        rows.append(_info_row("預估耗材克重", f"{round(payload.weight_g, 1)} g"))
    if payload.estimated_print_time_human.strip():
        rows.append(_info_row("預估列印時間", payload.estimated_print_time_human.strip()))
    if store_display:
        rows.append(_info_row("取件門市", store_display))

    subject = sanitize_header_text(f"【{brand}】您的 3D 作品已開始列印！— #{oid}")
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="PRINTING STARTED",
        title=f"{customer_name} 您好，您的 3D 作品已開始列印！",
        intro="您的模型已正式送入 3D 列印機並開始加熱製作。現在點開下方專屬訂單連結即可觀看即時監控畫面與列印進度；完工後我們會立即寄信通知您並附上專屬縮時影片。",
        body_html=_info_card(rows),
        cta_url=tracking_url,
        cta_label="觀看即時影像與列印進度",
        contact_email=contact,
    )

    text_lines = [
        f"【{brand}】您的 3D 作品已開始列印！",
        "",
        f"{customer_name} 您好，訂單 #{oid} 已正式上機開始列印：",
        f"- 訂單編號：{oid}",
        "- 列印狀態：已上機開印中",
    ]
    if payload.printer_name.strip():
        text_lines.append(f"- 執印機台：{payload.printer_name.strip()}")
    if payload.weight_g is not None and payload.weight_g > 0:
        text_lines.append(f"- 預估耗材克重：{round(payload.weight_g, 1)} g")
    if payload.estimated_print_time_human.strip():
        text_lines.append(f"- 預估列印時間：{payload.estimated_print_time_human.strip()}")
    if store_display:
        text_lines.append(f"- 取件門市：{store_display}")
    if tracking_url:
        text_lines.extend(["", f"即時監控與訂單連結：{tracking_url}"])
    if contact:
        text_lines.extend(["", f"客服信箱：{contact}"])
    return subject, html_body, "\n".join(text_lines)


def render_order_completed_email(payload: OrderEmailPayload, cfg: MailerConfig) -> tuple[str, str, str]:
    brand, oid, customer_name, tracking_url, contact, store_display = _common_context(payload, cfg)
    timelapse_url = sanitize_http_url(payload.timelapse_url)
    retention_days = int(payload.timelapse_retention_days or 30)

    rows = [_info_row("訂單編號", oid), _info_row("列印狀態", "列印完成，準備品檢與出貨")]
    if store_display:
        rows.append(_info_row("取件門市", store_display))
    if payload.total_price is not None:
        rows.append(_info_row("訂單金額", f"NT$ {payload.total_price:,}"))

    timelapse_html = ""
    if timelapse_url:
        safe_tl_url = html.escape(timelapse_url, quote=True)
        timelapse_html = (
            '<div style="margin-top:18px;padding:16px 18px;background:#F3EDE2;border-left:3px solid #C4714A;border-radius:6px;font-size:13px;line-height:1.7;color:#3D3530;">'
            "<strong>🎬 專屬高畫質縮時影片已就緒</strong><br/>"
            f"我們已為您保存本次 3D 列印過程的完整高畫質縮時影片（保留 {retention_days} 天），點擊下方按鈕即可線上播放或下載分享：<br/>"
            '<div style="margin-top:12px;">'
            f'<a href="{safe_tl_url}" target="_blank" rel="noopener noreferrer" '
            'style="display:inline-block;background:#2C2623;color:#FAF7F2;text-decoration:none;padding:10px 20px;border-radius:5px;font-size:13px;font-weight:600;letter-spacing:0.04em;">'
            "▶ 觀看／下載縮時影片 (.mp4)</a>"
            "</div>"
            "</div>"
        )

    subject = sanitize_header_text(f"【{brand}】您的 3D 列印作品已完成！— #{oid}")
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="PRINT COMPLETED",
        title=f"{customer_name} 您好，您的 3D 列印作品已完成！",
        intro="您的模型已順利完成列印並冷卻脫模中。我們將盡快進行外觀品檢與妥善包裝，寄出至您指定的取件門市。",
        body_html=_info_card(rows) + timelapse_html,
        cta_url=tracking_url,
        cta_label="查看訂單詳情",
        contact_email=contact,
    )

    text_lines = [
        f"【{brand}】您的 3D 列印作品已完成！",
        "",
        f"{customer_name} 您好，訂單 #{oid} 的 3D 列印已完成，我們將盡快完成品檢包裝並寄出。",
    ]
    if store_display:
        text_lines.append(f"- 取件門市：{store_display}")
    if timelapse_url:
        text_lines.extend(["", f"專屬縮時影片（保留 {retention_days} 天）：{timelapse_url}"])
    if tracking_url:
        text_lines.extend(["", f"訂單追蹤連結：{tracking_url}"])
    if contact:
        text_lines.extend(["", f"客服信箱：{contact}"])
    return subject, html_body, "\n".join(text_lines)


def render_order_shipped_email(payload: OrderEmailPayload, cfg: MailerConfig) -> tuple[str, str, str]:
    brand, oid, customer_name, tracking_url, contact, store_display = _common_context(payload, cfg)
    tracking_no = payload.tracking_number.strip()
    cvs_query_url = "https://eservice.7-11.com.tw/e-tracking/search.aspx"

    rows = [_info_row("訂單編號", oid), _info_row("配送狀態", "已出貨，交由 7-ELEVEN 店到店配送中")]
    if store_display:
        rows.append(_info_row("取件門市", store_display))
    if payload.store_address.strip():
        rows.append(_info_row("門市地址", payload.store_address.strip()))
    if payload.total_price is not None:
        rows.append(_info_row("訂單金額", f"NT$ {payload.total_price:,}"))

    shipping_box_html = ""
    if tracking_no:
        shipping_box_html = (
            '<div style="margin-bottom:16px;padding:16px 18px;background:#F3EDE2;border-left:3px solid #C4714A;border-radius:6px;">'
            '<div style="font-size:14px;font-weight:700;color:#2C2623;margin-bottom:8px;">📦 7-ELEVEN 交貨便物流追蹤</div>'
            '<table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
            + _info_row("交貨便單號", tracking_no, mono_highlight=True)
            + "</table>"
            '<div style="margin-top:12px;">'
            f'<a href="{cvs_query_url}" target="_blank" rel="noopener noreferrer" '
            'style="display:inline-block;background:#2C2623;color:#FAF7F2;text-decoration:none;padding:9px 18px;border-radius:5px;font-size:13px;font-weight:600;letter-spacing:0.04em;">'
            "查詢 7-ELEVEN 貨態 ↗</a>"
            "</div>"
            '<p style="margin:10px 0 0 0;font-size:12px;line-height:1.65;color:#524943;">'
            "包裹通常於寄出後 2–3 個工作天送達指定門市，到店時超商亦會發送簡訊通知，請攜帶證件前往取貨。"
            "</p>"
            "</div>"
        )

    subject = sanitize_header_text(f"【{brand}】您的 3D 列印作品已出貨！— #{oid}")
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="ORDER SHIPPED",
        title=f"{customer_name} 您好，您的 3D 作品已寄出！",
        intro="我們已將您的 3D 列印成品妥善包裝並交付 7-ELEVEN 店到店寄出，預計 2–3 天內抵達您指定的取件門市。",
        body_html=shipping_box_html + _info_card(rows),
        cta_url=tracking_url,
        cta_label="查看訂單詳情",
        contact_email=contact,
    )

    text_lines = [
        f"【{brand}】您的 3D 列印作品已出貨！",
        "",
        f"{customer_name} 您好，訂單 #{oid} 已妥善包裝並交由 7-ELEVEN 門市物流寄出：",
        f"- 訂單編號：{oid}",
        "- 配送狀態：已出貨（預計 2–3 天抵達取件門市）",
    ]
    if tracking_no:
        text_lines.append(f"- 交貨便單號：{tracking_no}")
        text_lines.append(f"- 7-ELEVEN 貨態查詢：{cvs_query_url}")
    if store_display:
        text_lines.append(f"- 取件門市：{store_display}")
    if payload.store_address.strip():
        text_lines.append(f"- 門市地址：{payload.store_address.strip()}")
    if tracking_url:
        text_lines.extend(["", f"專屬訂單連結：{tracking_url}"])
    if contact:
        text_lines.extend(["", f"客服信箱：{contact}"])
    return subject, html_body, "\n".join(text_lines)


def render_test_email(brand_name: str, cfg: MailerConfig) -> tuple[str, str, str]:
    brand = sanitize_header_text(brand_name or cfg.from_name or "CloudPrint 3D", 80)
    subject = sanitize_header_text(f"【{brand}】Email 微服務測試通知")
    body_html = (
        '<div style="background:#FAF7F2;border:1px solid #E5DDD2;border-radius:8px;padding:14px 18px;font-size:13px;line-height:1.7;color:#3D3530;">'
        f"發信驅動：<strong>{html.escape(cfg.provider)}</strong><br/>"
        f"寄件地址：<strong>{html.escape(cfg.from_email or '（未設定）')}</strong><br/>"
        "縮時交付模式：<strong>Cloudflare R2 高畫質雲端連結</strong>"
        "</div>"
    )
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="MAILER TEST",
        title="郵件微服務連線測試成功",
        intro="這是一封由管理後台觸發的測試信件。如果您看到這封信，代表發信驅動與寄件設定已可正常運作。",
        body_html=body_html,
        cta_url="",
        cta_label="",
        contact_email=cfg.reply_to,
    )
    text_body = f"【{brand}】Email 微服務測試成功（provider={cfg.provider}）。"
    return subject, html_body, text_body


def render_contact_inquiry_email(payload: ContactInquiryPayload, cfg: MailerConfig) -> tuple[str, str, str]:
    brand = sanitize_header_text(payload.brand_name or cfg.from_name or "CloudPrint 3D", 80)
    sender_name = sanitize_header_text(payload.sender_name, 64)
    sender_email = sanitize_header_text(payload.sender_email, 254)
    raw_subject = sanitize_header_text(payload.subject, 120)
    display_subject = raw_subject or "網站聯絡表單諮詢"
    clean_message = (payload.message or "").strip()

    rows = [
        _info_row("寄件人姓名", sender_name),
        _info_row("回覆信箱", sender_email),
        _info_row("來信主旨", display_subject),
    ]
    escaped_msg = html.escape(clean_message).replace("\n", "<br/>")
    message_box_html = (
        '<div style="margin-top:16px;padding:16px 18px;background:#F3EDE2;border-left:3px solid #C4714A;border-radius:6px;">'
        '<div style="font-size:13px;font-weight:700;color:#2C2623;margin-bottom:8px;">✉️ 訊息內容</div>'
        f'<div style="font-size:14px;line-height:1.75;color:#3D3530;word-break:break-word;">{escaped_msg}</div>'
        "</div>"
    )

    subject = sanitize_header_text(f"【{brand} 聯絡我們】{display_subject} — {sender_name}")
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="CONTACT INQUIRY",
        title=f"收到來自 {sender_name} 的聯絡表單訊息",
        intro="以下為訪客透過網站「聯絡我們」表單提交的訊息。直接回覆此信即可寄送到對方的聯絡信箱。",
        body_html=_info_card(rows) + message_box_html,
        cta_url="",
        cta_label="",
        contact_email="",
    )

    text_lines = [
        f"【{brand} 聯絡我們】{display_subject}",
        "",
        f"- 寄件人姓名：{sender_name}",
        f"- 回覆信箱：{sender_email}",
        f"- 來信主旨：{display_subject}",
        "",
        "訊息內容：",
        clean_message,
    ]
    return subject, html_body, "\n".join(text_lines)


def render_order_feedback_email(payload: OrderFeedbackNotifyPayload, cfg: MailerConfig) -> tuple[str, str, str]:
    brand = sanitize_header_text(payload.brand_name or cfg.from_name or "CloudPrint 3D", 80)
    oid = sanitize_header_text(payload.order_id, 64)
    customer_name = (payload.customer_name or "貴賓").strip()
    clean_tags = [str(t).strip()[:24] for t in (payload.tags or []) if str(t).strip()][:8]
    comment = (payload.comment or "").strip()
    admin_url = sanitize_http_url(payload.admin_url)

    rows = [
        _info_row("訂單編號", oid),
        _info_row("顧客稱呼", customer_name),
    ]
    if clean_tags:
        rows.append(_info_row("回饋標籤", "、".join(clean_tags)))

    comment_box_html = ""
    if comment:
        escaped_comment = html.escape(comment).replace("\n", "<br/>")
        comment_box_html = (
            '<div style="margin-top:16px;padding:16px 18px;background:#F3EDE2;border-left:3px solid #C4714A;border-radius:6px;">'
            '<div style="font-size:13px;font-weight:700;color:#2C2623;margin-bottom:8px;">💬 顧客留言內容</div>'
            f'<div style="font-size:14px;line-height:1.75;color:#3D3530;word-break:break-word;">{escaped_comment}</div>'
            "</div>"
        )

    subject = sanitize_header_text(f"【{brand}】顧客成品回饋 — #{oid}")
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="ORDER FEEDBACK",
        title=f"訂單 #{oid} 收到新的顧客成品回饋",
        intro=f"顧客 {customer_name} 剛為已完成列印的作品留下回饋，歡迎前往後台檢視詳情。",
        body_html=_info_card(rows) + comment_box_html,
        cta_url=admin_url,
        cta_label="前往管理後台查看",
        contact_email="",
    )

    text_lines = [
        f"【{brand}】訂單 #{oid} 收到顧客成品回饋",
        "",
        f"- 訂單編號：{oid}",
        f"- 顧客稱呼：{customer_name}",
    ]
    if clean_tags:
        text_lines.append(f"- 回饋標籤：{'、'.join(clean_tags)}")
    if comment:
        text_lines.extend(["", "顧客留言內容：", comment])
    if admin_url:
        text_lines.extend(["", f"管理後台連結：{admin_url}"])
    return subject, html_body, "\n".join(text_lines)


def render_admin_new_order_email(payload: OrderEmailPayload, cfg: MailerConfig) -> tuple[str, str, str]:
    brand = sanitize_header_text(payload.brand_name or cfg.from_name or "CloudPrint 3D", 80)
    oid = sanitize_header_text(payload.order_id, 64)
    customer_name = (payload.customer_name or "貴賓").strip()
    admin_url = sanitize_http_url(payload.admin_url)

    rows = [
        _info_row("訂單編號", oid),
        _info_row("訂購人", customer_name),
        _info_row("付款狀態", payload.payment_label or "已付款確認"),
    ]
    if payload.total_price is not None:
        rows.append(_info_row("實付總金額", f"NT$ {payload.total_price:,}"))
    if payload.weight_g is not None:
        rows.append(_info_row("模型克重", f"{payload.weight_g:.1f} g"))
    if payload.estimated_print_time_human:
        rows.append(_info_row("預估列印工時", payload.estimated_print_time_human))
    if payload.material_label:
        rows.append(_info_row("指定線材", payload.material_label))
    if payload.printer_name:
        rows.append(_info_row("分配機台", payload.printer_name))
    if payload.combine_order_id:
        rows.append(_info_row("合併寄送", f"併入 #{payload.combine_order_id}（本單免運，請一併包裝寄出）"))
    store_line = " ".join(p for p in (payload.store_name, f"({payload.store_id})" if payload.store_id else "") if p)
    if store_line:
        rows.append(_info_row("7-11 取件門市", store_line))

    subject = sanitize_header_text(
        f"【{brand} 後台通知】新訂單成立 #{oid}"
        + (f"（NT$ {payload.total_price:,}）" if payload.total_price is not None else "")
    )
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="NEW PAID ORDER",
        title=f"新訂單 #{oid} 已付款進入佇列",
        intro=f"顧客 {customer_name} 已完成付款。請前往管理後台檢視 3D 切片預覽，確認模型結構無誤後安排上機列印。",
        body_html=_info_card(rows),
        cta_url=admin_url,
        cta_label="前往管理後台審單開印",
        contact_email="",
    )

    text_lines = [
        f"【{brand} 後台通知】新訂單成立 #{oid}",
        "",
        f"- 訂單編號：{oid}",
        f"- 訂購人：{customer_name}",
        f"- 付款狀態：{payload.payment_label or '已付款確認'}",
    ]
    if payload.total_price is not None:
        text_lines.append(f"- 實付總金額：NT$ {payload.total_price:,}")
    if payload.weight_g is not None:
        text_lines.append(f"- 模型克重：{payload.weight_g:.1f} g")
    if payload.estimated_print_time_human:
        text_lines.append(f"- 預估工時：{payload.estimated_print_time_human}")
    if payload.material_label:
        text_lines.append(f"- 指定線材：{payload.material_label}")
    if payload.combine_order_id:
        text_lines.append(f"- 合併寄送：併入 #{payload.combine_order_id}（本單免運，請一併包裝寄出）")
    if store_line:
        text_lines.append(f"- 7-11 取件門市：{store_line}")
    if admin_url:
        text_lines.extend(["", f"管理後台連結：{admin_url}"])
    return subject, html_body, "\n".join(text_lines)
