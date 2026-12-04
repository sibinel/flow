import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import test from 'node:test'

import { sessionPaired } from './session.mjs'

function writeCreds(data) {
  const folder = mkdtempSync(path.join(tmpdir(), 'flow-session-'))
  writeFileSync(path.join(folder, 'creds.json'), JSON.stringify(data), 'utf8')
  return folder
}

test('o arquivo do QR com me e account está pareado', () => {
  const folder = writeCreds({
    registered: false,
    me: { id: '5511900000000:2@s.whatsapp.net' },
    account: { details: 'pareado' },
  })
  assert.equal(sessionPaired(folder), true)
})

test('registered falso sem me e account continua parado', () => {
  const folder = writeCreds({ registered: false })
  assert.equal(sessionPaired(folder), false)
})

test('registered verdadeiro está pareado', () => {
  const folder = writeCreds({ registered: true })
  assert.equal(sessionPaired(folder), true)
})

test('me sem account continua parado', () => {
  const folder = writeCreds({
    registered: false,
    me: { id: '5511900000000:2@s.whatsapp.net' },
  })
  assert.equal(sessionPaired(folder), false)
})

test('account vazio continua parado', () => {
  const folder = writeCreds({
    registered: false,
    me: { id: '5511900000000:2@s.whatsapp.net' },
    account: {},
  })
  assert.equal(sessionPaired(folder), false)
})

test('pasta sem arquivo continua parada', () => {
  const folder = mkdtempSync(path.join(tmpdir(), 'flow-session-'))
  assert.equal(sessionPaired(folder), false)
})
