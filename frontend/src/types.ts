export type JsonObject = Record<string, unknown>

export interface Account {
  id: string
  username: string
  admin: boolean
  disabled: boolean
  created_at: string
}

export interface Me extends Account {
  csrf: string
  instance_url: string
}

export interface Instance {
  id: string
  status: string
  cpu?: number
  memory_mb?: number
  disk_gb?: number
  applied_release?: string | null
  image?: string
}

export interface Stats {
  status: string
  cpu_percent: number | null
  memory_bytes: number | null
  memory_limit_bytes: number | null
  disk_used_bytes: number | null
  disk_limit_bytes: number | null
  disk_enforced: boolean | null
}

export type SkillFile = string | { base64: string; mode: 420 | 493 }
export interface Release {
  id: string
  config: JsonObject
  rules: Record<string, string>
  skills: Record<string, Record<string, SkillFile>>
}
export interface DraftEnvelope { revision: number; release: Release }

export interface Provider {
  name?: string
  npm?: string
  options?: JsonObject
  models?: Record<string, JsonObject>
  [key: string]: unknown
}
