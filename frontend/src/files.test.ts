import { describe, expect, it } from 'vitest'
import { base64ToBytes, bytesToBase64, decodeSkillFile, encodeSkillFile, renameSkillFile, validSkillPath, validateFiles, validateReleaseLimits } from './files'

describe('skill file logic', () => {
  it('round trips arbitrary binary bytes without UTF-8 corruption', () => {
    const original = Uint8Array.from([0, 255, 128, 10, 42])
    const encoded = bytesToBase64(original)
    expect(base64ToBytes(encoded)).toEqual(original)
    const file = encodeSkillFile(original, 493)
    expect(decodeSkillFile(file).bytes).toEqual(original)
    expect(decodeSkillFile(file).mode).toBe(493)
    expect(decodeSkillFile(file).text).toBeNull()
  })

  it('preserves legacy strings for ordinary text edits', () => {
    const file = encodeSkillFile(new TextEncoder().encode('你好\n'), 420, true)
    expect(file).toBe('你好\n')
  })

  it.each(['/absolute', '../escape', 'a/../b', 'a\\b', 'a//b', './a', ''])('rejects unsafe path %s', (path) => {
    expect(validSkillPath(path)).toBe(false)
  })

  it('accepts safe Unicode paths and spaces', () => {
    expect(validSkillPath('资料/示例 文件.txt')).toBe(true)
  })

  it('requires a root SKILL.md', () => {
    expect(() => validateFiles({ 'nested/SKILL.md': 'x' })).toThrow('根目录必须包含 SKILL.md')
  })

  it('rejects release collections above backend limits', () => {
    const rules = Object.fromEntries(Array.from({ length: 257 }, (_, index) => [`rule-${index}`, 'body']))
    expect(() => validateReleaseLimits({ id: 'draft', config: {}, rules, skills: {} })).toThrow('最多 256 项')
  })

  it('renames from the original path without clobbering another file', () => {
    const files = { 'SKILL.md': 'definition', 'old.bin': { base64: '/4A=', mode: 493 as const }, 'taken.txt': 'keep' }
    expect(() => renameSkillFile(files, 'old.bin', 'taken.txt', files['old.bin'])).toThrow('目标路径已存在')
    const renamed = renameSkillFile(files, 'old.bin', 'new.bin', files['old.bin'])
    expect(renamed['old.bin']).toBeUndefined()
    expect(renamed['new.bin']).toEqual(files['old.bin'])
    expect(decodeSkillFile(renamed['new.bin']).bytes).toEqual(Uint8Array.from([255, 128]))
  })

  it('never permits renaming the required SKILL.md', () => {
    expect(() => renameSkillFile({ 'SKILL.md': 'x' }, 'SKILL.md', 'README.md', 'x')).toThrow('不能重命名')
  })
})
