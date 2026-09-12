import { api, json } from './api'

export interface DraftPublishRequest { revision: number; id: string; activate: boolean }

export function publishDraftRevision(request: DraftPublishRequest, requestApi: typeof api = api) {
  return requestApi<{ id: string; current?: string }>('/fleet/api/draft/publish', json('POST', request))
}
