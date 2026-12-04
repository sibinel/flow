/**
 * A sessão do QR vale com `me` e `account`, mesmo com `registered` em falso.
 * O código de pareamento é que marca `registered`.
 */
import { existsSync, readFileSync } from 'node:fs'
import path from 'node:path'

export function paired(data) {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return false
  if (data.registered === true) return true
  const me = data.me
  const account = data.account
  const meId = me && typeof me === 'object' && !Array.isArray(me) ? me.id : ''
  const accountReady = Boolean(
    account && typeof account === 'object' && !Array.isArray(account) && Object.keys(account).length > 0,
  )
  return accountReady && typeof meId === 'string' && meId.trim().length > 0
}

export function sessionPaired(folder) {
  const file = path.join(folder, 'creds.json')
  if (!existsSync(file)) return false
  try {
    const text = readFileSync(file, 'utf8')
    if (!text.trim()) return false
    return paired(JSON.parse(text))
  } catch {
    return false
  }
}
