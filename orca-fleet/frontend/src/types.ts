export interface Account {
  id: string
  username: string
  admin: boolean
  disabled: boolean
  created_at: string
  instance_url: string
  server_address: string
  pair_url: string
}

export interface Me extends Account {
  csrf: string
}

export interface Instance {
  id: string
  status: string
  cpu?: number
  memory_mb?: number
  disk_gb?: number
  image?: string
  error?: string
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

export interface PairInfo {
  pairingUrl: string
  webClientUrl: string
  endpoint: string | null
  deviceId: string | null
  serverAddress: string
}

export interface MobilePairInfo {
  pairingUrl: string
  endpoint: string
  deviceId: string | null
  connectionMode: string | null
  qrDataUrl: string
  serverAddress: string
}
