export function detailResponseIsCurrent(request: number, latestRequest: number, targetId: string, selectedId: string | null) {
  return request === latestRequest && targetId === selectedId
}

export function withoutPassword<T extends { password: string }>(value: T): T {
  return { ...value, password: '' }
}
