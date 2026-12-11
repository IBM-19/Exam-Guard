import { reactive } from 'vue'

export const fx = reactive({ shape: 'sphere', calm: false, frac: 1, text: '', nodes: [], bump: 0, dock: false, boost: false })

const calmPaths = ['/lobby', '/profile']

export function setDefaults(path) {
  fx.calm = calmPaths.includes(path)
  fx.dock = path === '/admin'
  fx.boost = path === '/login'
  fx.frac = 1
  if (path === '/admin') fx.shape = 'net'
  else if (path.startsWith('/exam/')) fx.shape = 'ring'
  else fx.shape = 'sphere'
}
