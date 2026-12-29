import { api } from './api'

const SAMPLE = true
const wait = (ms) => new Promise((r) => setTimeout(r, ms))
const ago = (s) => new Date(Date.now() - s * 1000).toISOString()
const pic = (t, c) => 'data:image/svg+xml;utf8,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240"><rect width="320" height="240" fill="#14163a"/><rect x="3" y="3" width="314" height="234" fill="none" stroke="' + c + '" stroke-width="3"/><text x="16" y="42" fill="#fff" font-size="18" font-family="sans-serif">' + t + '</text></svg>')

let sample = [
  { attempt_id: 1, student_name: 'Ayesha Khan', exam_title: 'Computer Networks Midterm', status: 'IN_PROGRESS', strikes: 0, max_strikes: 3, camera: 'connected', last_frame_at: ago(2), pending_reviews: 0, events: [], actions: [] },
  { attempt_id: 2, student_name: 'Bilal Ahmed', exam_title: 'Computer Networks Midterm', status: 'NEEDS_REVIEW', strikes: 2, max_strikes: 3, camera: 'connected', last_frame_at: ago(1), pending_reviews: 1,
    events: [
      { id: 1, reason: 'Phone detected', confidence: 0.82, duration_s: 4, at: ago(240), evidence_url: pic('Phone detected', '#ff4f7b'), clip_url: null },
      { id: 2, reason: 'Looking away', confidence: 0.64, duration_s: 3, at: ago(150), evidence_url: pic('Looking away', '#ffc15c'), clip_url: null }
    ], actions: [] },
  { attempt_id: 3, student_name: 'Sara Malik', exam_title: 'Computer Networks Midterm', status: 'LOCKED_IP_MISMATCH', strikes: 1, max_strikes: 3, camera: 'lost', last_frame_at: ago(300), pending_reviews: 0,
    events: [{ id: 3, reason: 'IP address changed', confidence: 1, duration_s: 0, at: ago(310), evidence_url: null, clip_url: null }], actions: [] },
  { attempt_id: 4, student_name: 'Usman Tariq', exam_title: 'Subnetting Quiz', status: 'PAUSED_BY_ADMIN', strikes: 0, max_strikes: 3, camera: 'connected', last_frame_at: ago(40), pending_reviews: 0, events: [],
    actions: [{ by: 'Examiner', action: 'pause', at: ago(60), note: '' }] }
]

const logs = [
  { at: ago(5), level: 'info', type: 'HEARTBEAT', message: 'attempt 1 ok 24 ms' },
  { at: ago(60), level: 'warn', type: 'PROCTOR_WARNING', message: 'attempt 2 phone detected 82%' },
  { at: ago(150), level: 'warn', type: 'PROCTOR_WARNING', message: 'attempt 2 looking away 64%' },
  { at: ago(310), level: 'alert', type: 'IP_MISMATCH', message: 'attempt 3 bound 192.168.19.1 observed 10.0.0.7' }
]

export async function getReport() {
  if (SAMPLE) {
    await wait(200)
    return JSON.parse(JSON.stringify(sample))
  }
  return api.get('/api/v1/admin/proctor-report')
}

export async function getSocketLogs() {
  if (SAMPLE) {
    await wait(150)
    return logs.slice()
  }
  return api.get('/api/v1/admin/socket-logs')
}

export async function getBlobUrl(url) {
  const res = await fetch(url, { credentials: 'include' })
  if (!res.ok) throw new Error('Could not load this item.')
  return URL.createObjectURL(await res.blob())
}

export async function peek(attemptId) {
  if (SAMPLE) return getBlobUrl(pic('Live ' + new Date().toLocaleTimeString(), '#45e3ff'))
  return getBlobUrl('/api/v1/admin/proctor/' + attemptId + '/peek')
}

export async function act(attemptId, action, message) {
  if (!SAMPLE) return api.post('/api/v1/admin/proctor/' + attemptId + '/' + action, message ? { message: message } : {})
  await wait(250)
  const r = sample.find((x) => x.attempt_id === attemptId)
  if (action === 'dismiss') {
    r.strikes = Math.max(0, r.strikes - 1)
    r.pending_reviews = Math.max(0, r.pending_reviews - 1)
    if (r.pending_reviews === 0 && r.status === 'NEEDS_REVIEW') r.status = 'IN_PROGRESS'
  }
  if (action === 'pause') r.status = 'PAUSED_BY_ADMIN'
  if (action === 'resume' || action === 'unlock') r.status = 'IN_PROGRESS'
  if (action === 'confirm-cheating') r.status = 'LOCKED_CHEATING'
  r.actions.push({ by: 'You', action: action, at: new Date().toISOString(), note: message || '' })
  return { ok: true }
}