export function ts(s) {
  if (!s) return null
  return new Date(/Z|[+-]\d\d:?\d\d$/.test(s) ? s : s + 'Z')
}

let onAuthLost = null

export function setUnauthorizedHandler(fn) {
  onAuthLost = fn
}

async function call(method, path, body, form) {
  const opts = { method: method, credentials: 'include', headers: {} }
  if (form) {
    opts.body = form
  } else if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  let res
  try {
    res = await fetch(path, opts)
  } catch (e) {
    const err = new Error('Cannot reach the server. Check your connection.')
    err.status = 0
    throw err
  }
  let data = null
  try {
    data = await res.json()
  } catch (e) {
    data = null
  }
  if (!res.ok) {
    let msg = (data && (data.error || data.detail || data.message)) || 'Request failed (' + res.status + ')'
    if (res.status === 429) msg = 'Too many attempts. Please wait before trying again.'
    if (res.status === 401 && onAuthLost && !/\/auth\/(login|register|me)$/.test(path)) onAuthLost()
    const err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg))
    err.status = res.status
    if (res.status === 429) err.retryAfter = parseInt(res.headers.get('Retry-After'), 10) || 30
    throw err
  }
  return data && data.data !== undefined ? data.data : data
}

export const api = {
  get: (p) => call('GET', p),
  post: (p, b) => call('POST', p, b === undefined ? {} : b),
  put: (p, b) => call('PUT', p, b),
  del: (p) => call('DELETE', p),
  upload: (p, file) => {
    const f = new FormData()
    f.append('file', file)
    return call('POST', p, undefined, f)
  }
}