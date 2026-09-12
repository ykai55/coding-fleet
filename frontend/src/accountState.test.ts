import { describe, expect, it } from 'vitest'
import { detailResponseIsCurrent, withoutPassword } from './accountState'
import { putStableRecord } from './draft'

describe('account selection concurrency', () => {
  it('rejects delayed account A after account B becomes current', () => {
    expect(detailResponseIsCurrent(1, 2, 'account-a', 'account-b')).toBe(false)
    expect(detailResponseIsCurrent(2, 2, 'account-b', 'account-b')).toBe(true)
  })

  it('clears password while retaining unrelated dialog fields', () => {
    expect(withoutPassword({ password: 'secret-password', username: 'alice', admin: true })).toEqual({ password: '', username: 'alice', admin: true })
  })
})

describe('stable ID updates', () => {
  it('rejects new ID collisions and existing ID renames', () => {
    const records = { existing: { prompt: 'keep' } }
    expect(() => putStableRecord(records, null, 'existing', { prompt: 'replace' })).toThrow('已存在')
    expect(() => putStableRecord(records, 'existing', 'other', { prompt: 'move' })).toThrow('不能修改')
    expect(putStableRecord(records, 'existing', 'existing', { prompt: 'updated' })).toEqual({ existing: { prompt: 'updated' } })
  })
})
