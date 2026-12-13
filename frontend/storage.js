import { get as read, set as write } from 'idb-keyval'

// Keep the chat and its LangGraph checkpoints in the same session if
// IndexedDB is unavailable. Never clear an existing user's saved history.
const cache = new Map()
let temporary = false
export function inMemory() {
  return temporary
}
async function persist(operation) {
  let timer
  try {
    return await Promise.race([
      operation(),
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('Storage timeout')), 1800)
      }),
    ])
  } catch {
    temporary = true
    window.dispatchEvent(new Event('resolve:temporary'))
  } finally {
    clearTimeout(timer)
  }
}
export async function get(key) {
  if (!temporary) {
    const value = await persist(() => read(key))
    if (!temporary) return value
  }
  return cache.get(key)
}
export async function set(key, value) {
  if (!temporary) await persist(() => write(key, value))
  if (temporary) cache.set(key, structuredClone(value))
}
