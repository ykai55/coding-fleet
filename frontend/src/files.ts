import type { Release, SkillFile } from './types'

export const MAX_ZIP = 16 * 1024 * 1024
export const MAX_FILE = 4 * 1024 * 1024
export const MAX_SKILL = 16 * 1024 * 1024
export const MAX_FILES = 512

export function bytesToBase64(bytes: Uint8Array) {
  let output = ''
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    output += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
  }
  return btoa(output)
}

export function base64ToBytes(value: string) {
  const raw = atob(value)
  return Uint8Array.from(raw, (character) => character.charCodeAt(0))
}

export function decodeSkillFile(file: SkillFile): { bytes: Uint8Array; mode: 420 | 493; text: string | null } {
  const bytes = typeof file === 'string' ? new TextEncoder().encode(file) : base64ToBytes(file.base64)
  let text: string | null = null
  try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes) } catch { /* binary */ }
  return { bytes, mode: typeof file === 'string' ? 420 : file.mode, text }
}

export function encodeSkillFile(bytes: Uint8Array, mode: 420 | 493, preferLegacy = false): SkillFile {
  if (preferLegacy && mode === 420) {
    try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes) } catch { /* preserve binary */ }
  }
  return { base64: bytesToBase64(bytes), mode }
}

export function validSkillPath(path: string) {
  return path.length > 0 && !path.startsWith('/') && !path.includes('\\') && !path.split('/').some((part) => !part || part === '.' || part === '..')
}

export function validateFiles(files: Record<string, SkillFile>) {
  const names = Object.keys(files)
  if (names.length > MAX_FILES) throw new Error(`单个技能最多包含 ${MAX_FILES} 个文件`)
  let total = 0
  for (const [path, file] of Object.entries(files)) {
    if (!validSkillPath(path)) throw new Error(`文件路径无效：${path}`)
    const size = decodeSkillFile(file).bytes.length
    if (size > MAX_FILE) throw new Error(`文件超过 4 MiB：${path}`)
    total += size
  }
  if (total > MAX_SKILL) throw new Error('单个技能解码后不能超过 16 MiB')
  if (!names.includes('SKILL.md')) throw new Error('技能根目录必须包含 SKILL.md')
}

export function validateReleaseLimits(release: Release) {
  if (Object.keys(release.rules).length > 256) throw new Error('公共指令最多 256 项')
  if (Object.keys(release.skills).length > 128) throw new Error('公共技能最多 128 项')
  let total = 0
  for (const files of Object.values(release.skills)) {
    validateFiles(files)
    total += Object.values(files).reduce((size, file) => size + decodeSkillFile(file).bytes.length, 0)
  }
  if (total > 24 * 1024 * 1024) throw new Error('全部技能解码后不能超过 24 MiB')
  if (new TextEncoder().encode(JSON.stringify(release)).length > 32 * 1024 * 1024) throw new Error('完整公共版本不能超过 32 MiB')
}

export function renameSkillFile(files: Record<string, SkillFile>, originalPath: string, targetPath: string, value: SkillFile) {
  if (originalPath === 'SKILL.md' && targetPath !== originalPath) throw new Error('SKILL.md 是必需入口，不能重命名')
  if (!validSkillPath(targetPath)) throw new Error('请输入安全的相对路径，不能含空段、反斜线或 ..')
  if (targetPath !== originalPath && Object.hasOwn(files, targetPath)) throw new Error('目标路径已存在')
  const next = { ...files }
  if (targetPath !== originalPath) delete next[originalPath]
  next[targetPath] = value
  validateFiles(next)
  return next
}

export async function directoryPayload(fileList: FileList) {
  if (fileList.length > MAX_FILES) throw new Error(`单个技能最多包含 ${MAX_FILES} 个文件`)
  const files: Record<string, { base64: string; mode: 420 }> = {}
  let total = 0
  for (const file of Array.from(fileList)) {
    if (file.size > MAX_FILE) throw new Error(`文件超过 4 MiB：${file.name}`)
    total += file.size
    if (total > MAX_SKILL) throw new Error('单个技能解码后不能超过 16 MiB')
    const path = file.webkitRelativePath || file.name
    if (!validSkillPath(path)) throw new Error(`文件路径无效：${path}`)
    files[path] = { base64: bytesToBase64(new Uint8Array(await file.arrayBuffer())), mode: 420 }
  }
  return { format: 'directory', files }
}
