/**
 * Persist an order's access token in sessionStorage so /order/:id can attach
 * X-Order-Token even after returning from an external payment gateway redirect.
 */
export function rememberOrderToken(orderId, accessToken) {
  if (!orderId || !accessToken) return
  try {
    sessionStorage.setItem(`order_token_${orderId}`, accessToken)
    sessionStorage.setItem('latest_order_id', orderId)
  } catch (_) {
    // Ignore storage quota / privacy mode failures
  }
}

/**
 * Submit a hidden HTTP POST form to an external payment gateway (e.g. ECPay AioCheckOut).
 * Defaults to `_self` so same-tab redirects return cleanly via ClientBackURL without popup blockers.
 */
export function submitGatewayPostForm(checkoutUrl, formFields, target = '_self') {
  const form = document.createElement('form')
  form.method = 'POST'
  form.action = checkoutUrl
  form.target = target

  Object.entries(formFields || {}).forEach(([key, val]) => {
    const input = document.createElement('input')
    input.type = 'hidden'
    input.name = key
    input.value = val ?? ''
    form.appendChild(input)
  })

  document.body.appendChild(form)
  form.submit()
  form.remove()
}

