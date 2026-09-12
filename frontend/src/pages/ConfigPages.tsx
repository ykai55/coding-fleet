import { useState } from 'react'
import {
  Accordion, AccordionDetails, AccordionSummary, Alert, Box, Button, Card, CardContent,
  Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Divider,
  FormControlLabel, Grid, IconButton, MenuItem, Stack, TextField, Typography,
} from '@mui/material'
import AddRounded from '@mui/icons-material/AddRounded'
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded'
import EditRounded from '@mui/icons-material/EditRounded'
import ExpandMoreRounded from '@mui/icons-material/ExpandMoreRounded'
import { Empty, Loading, PageHeader } from '../components'
import { useDraft } from '../DraftContext'
import { putStableRecord, updateRecord } from '../draft'
import type { JsonObject, Provider } from '../types'

function parseObject(value: string, label = 'JSON') {
  const parsed: unknown = JSON.parse(value)
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error(`${label} 必须是 JSON 对象`)
  return parsed as JsonObject
}

function DraftHint() {
  return <Alert severity="info" sx={{ mb: 3 }}>修改保留在内存草稿中；完成后使用顶部“保存草稿”。保存不会发布或影响运行中的实例。</Alert>
}

interface ProviderForm {
  id: string
  name: string
  npm: string
  baseURL: string
  models: string
  defaultModel: string
  advanced: string
}

export function removeProviderFromConfig(config: JsonObject, id: string) {
  const clearedDefault = typeof config.model === 'string' && config.model.startsWith(`${id}/`)
  let next = updateRecord(config, 'provider', id, undefined)
  if (clearedDefault) { next = { ...next }; delete next.model }
  return { config: next, clearedDefault }
}

export function applyProviderDefault(config: JsonObject, providerId: string, defaultModel: string) {
  if (defaultModel) return { ...config, model: `${providerId}/${defaultModel}` }
  if (typeof config.model === 'string' && config.model.startsWith(`${providerId}/`)) {
    const next = { ...config }
    delete next.model
    return next
  }
  return config
}

export function ProvidersPage() {
  const draft = useDraft()
  const [editing, setEditing] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const providers = (draft.envelope?.release.config.provider ?? {}) as Record<string, Provider>

  if (!draft.envelope) return <Loading label="正在加载公共草稿…" />

  function closeEditor() { setEditing(null); setError('') }
  function save(value: ProviderForm) {
    setError('')
    try {
      if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(value.id)) throw new Error('Provider ID 只能包含字母、数字、横线和下划线')
      const original = editing && editing !== '__new__' ? editing : null
      if (!original && Object.hasOwn(providers, value.id)) throw new Error('Provider ID 已存在')
      if (original && original !== value.id) throw new Error('已有 Provider 的稳定 ID 不能修改')

      const modelIds = value.models.split('\n').map((item) => item.trim()).filter(Boolean)
      if (!modelIds.length) throw new Error('请至少配置一个模型 ID')
      if (new Set(modelIds).size !== modelIds.length) throw new Error('模型 ID 不能重复')
      if (value.defaultModel && !modelIds.includes(value.defaultModel)) throw new Error('默认模型必须属于上方模型列表')
      if (!value.npm.trim()) throw new Error('请选择或填写 NPM 适配器')

      const advanced = parseObject(value.advanced, '高级配置') as Provider
      const existingModels = advanced.models && typeof advanced.models === 'object' ? advanced.models : {}
      const models = Object.fromEntries(modelIds.map((id) => [id, existingModels[id] ?? { name: id }]))
      const options = { ...(advanced.options && typeof advanced.options === 'object' ? advanced.options : {}) }
      if (value.baseURL) options.baseURL = value.baseURL
      else delete options.baseURL
      const provider: Provider = { ...advanced, name: value.name || undefined, npm: value.npm, options, models }
      delete provider.id

      draft.updateConfig((config) => {
        const next: JsonObject = { ...config, provider: putStableRecord((config.provider ?? {}) as Record<string, Provider>, original, value.id, provider) }
        return applyProviderDefault(next, value.id, value.defaultModel)
      })
      setNotice(`Provider ${value.id} 已更新到草稿。`)
      closeEditor()
    } catch (reason) { setError(reason instanceof Error ? reason.message : '配置无效') }
  }

  function remove(id: string) {
    const referenced = typeof draft.envelope!.release.config.model === 'string' && draft.envelope!.release.config.model.startsWith(`${id}/`)
    const detail = referenced ? `Provider ${id} 正被公共默认模型引用。删除会同时清除 config.model，确认继续？` : `确认从草稿删除 Provider ${id}？`
    if (!window.confirm(detail)) return
    draft.updateConfig((config) => removeProviderFromConfig(config, id).config)
    setNotice(referenced ? `Provider ${id} 已删除，同时清除了公共默认模型引用。` : `Provider ${id} 已删除。`)
    closeEditor()
  }

  return <>
    <PageHeader title="模型配置" description="维护公共 Provider 与模型目录，认证密钥在独立页面管理。" action={<Button startIcon={<AddRounded />} variant="contained" onClick={() => { setError(''); setEditing('__new__') }}>添加 Provider</Button>} />
    <DraftHint />
    {notice && <Alert severity="success" onClose={() => setNotice('')} sx={{ mb: 2 }}>{notice}</Alert>}
    <Grid container spacing={2}>
      {Object.entries(providers).map(([id, provider]) => <Grid key={id} size={{ xs: 12, md: 6, xl: 4 }}><Card><CardContent>
        <Stack direction="row" alignItems="flex-start"><Box flex={1}><Typography variant="h3">{provider.name || id}</Typography><Typography variant="body2" color="text.secondary" mt={0.5}>{id}</Typography></Box><IconButton aria-label={`编辑 ${id}`} onClick={() => { setError(''); setEditing(id) }}><EditRounded /></IconButton></Stack>
        <Divider sx={{ my: 2 }} /><Typography variant="body2">适配器：{provider.npm || '未指定'}</Typography><Typography variant="body2" color="text.secondary" mt={1}>模型 {Object.keys(provider.models ?? {}).length} 个 · {String((provider.options as JsonObject | undefined)?.baseURL ?? '默认端点')}</Typography>
        <Stack direction="row" gap={1} mt={2} flexWrap="wrap">{Object.keys(provider.models ?? {}).slice(0, 5).map((model) => <Chip key={model} size="small" label={model} />)}</Stack>
      </CardContent></Card></Grid>)}
    </Grid>
    {!Object.keys(providers).length && <Empty title="尚未配置公共模型" detail="添加 Provider 后定义团队可用模型；密钥不会进入草稿。" />}
    {editing && <ProviderDialog
      key={editing}
      open
      id={editing === '__new__' ? '' : editing}
      provider={editing === '__new__' ? undefined : providers[editing]}
      defaultModel={String(draft.envelope.release.config.model ?? '')}
      error={error}
      onClose={closeEditor}
      onSave={save}
      onDelete={editing === '__new__' ? undefined : () => remove(editing)}
    />}
  </>
}

export function ProviderDialog({ open, id, provider, defaultModel, error, onClose, onSave, onDelete }: {
  open: boolean
  id: string
  provider?: Provider
  defaultModel: string
  error: string
  onClose: () => void
  onSave: (value: ProviderForm) => void
  onDelete?: () => void
}) {
  const [value, setValue] = useState<ProviderForm>({
    id,
    name: provider?.name ?? '',
    npm: provider?.npm ?? '',
    baseURL: String((provider?.options as JsonObject | undefined)?.baseURL ?? ''),
    models: Object.keys(provider?.models ?? {}).join('\n'),
    defaultModel: defaultModel.startsWith(`${id}/`) ? defaultModel.slice(id.length + 1) : '',
    advanced: JSON.stringify(provider ?? {}, null, 2),
  })
  const engines = ['@ai-sdk/openai-compatible', '@ai-sdk/openai', '@ai-sdk/anthropic']
  const engine = engines.includes(value.npm) ? value.npm : 'custom'

  return <Dialog open={open} onClose={onClose} maxWidth="md"><DialogTitle>{provider ? `编辑 ${id}` : '添加 Provider'}</DialogTitle><DialogContent><Stack gap={2} pt={1}>
    {error && <Alert severity="error">{error}</Alert>}
    <Stack direction={{ xs: 'column', sm: 'row' }} gap={2}><TextField fullWidth required label="Provider ID" disabled={Boolean(provider)} value={value.id} onChange={(event) => setValue({ ...value, id: event.target.value })} helperText={provider ? '稳定 ID 不可修改；如需迁移请新建 Provider' : undefined} /><TextField fullWidth label="显示名称" value={value.name} onChange={(event) => setValue({ ...value, name: event.target.value })} /></Stack>
    <TextField select label="Provider 引擎" value={engine} onChange={(event) => setValue({ ...value, npm: event.target.value === 'custom' ? '' : event.target.value })}><MenuItem value="@ai-sdk/openai-compatible">OpenAI Compatible</MenuItem><MenuItem value="@ai-sdk/openai">OpenAI</MenuItem><MenuItem value="@ai-sdk/anthropic">Anthropic</MenuItem><MenuItem value="custom">自定义 NPM 适配器</MenuItem></TextField>
    {engine === 'custom' && <TextField label="自定义 NPM 适配器" required placeholder="@scope/provider-package" value={value.npm} onChange={(event) => setValue({ ...value, npm: event.target.value })} />}
    <TextField label="Base URL" placeholder="https://api.example.com/v1" value={value.baseURL} onChange={(event) => setValue({ ...value, baseURL: event.target.value })} />
    <TextField label="模型 ID（每行一个）" multiline minRows={4} value={value.models} onChange={(event) => setValue({ ...value, models: event.target.value })} />
    <TextField label="默认模型 ID（可选）" helperText="必须属于上方模型列表" value={value.defaultModel} onChange={(event) => setValue({ ...value, defaultModel: event.target.value })} />
    <Accordion disableGutters><AccordionSummary expandIcon={<ExpandMoreRounded />}><Typography fontWeight={650}>高级 Provider JSON</Typography></AccordionSummary><AccordionDetails><Alert severity="info" sx={{ mb: 2 }}>用于复杂模型选项和未知字段。结构化字段会覆盖对应键；请勿放入 API Key。</Alert><TextField fullWidth multiline minRows={9} value={value.advanced} onChange={(event) => setValue({ ...value, advanced: event.target.value })} inputProps={{ spellCheck: false, 'aria-label': '高级 Provider JSON' }} /></AccordionDetails></Accordion>
  </Stack></DialogContent><DialogActions>{onDelete && <Button color="error" startIcon={<DeleteOutlineRounded />} onClick={onDelete}>删除</Button>}<Box flex={1} /><Button onClick={onClose}>取消</Button><Button variant="contained" onClick={() => onSave(value)}>保存到草稿</Button></DialogActions></Dialog>
}

interface McpEntry extends JsonObject {
  type?: string
  enabled?: boolean
  url?: string
  command?: string | string[]
  environment?: Record<string, string>
  headers?: Record<string, string>
  oauth?: unknown
}

export function buildMcpValue(advanced: McpEntry, fields: {
  kind: 'remote' | 'local'
  enabled: boolean
  url: string
  headers: JsonObject
  command: string[]
  environment: JsonObject
  oauthMode: 'auto' | 'disabled' | 'configured'
  oauthConfig: JsonObject
}) {
  const value: McpEntry = { ...advanced, type: fields.kind, enabled: fields.enabled }
  if (fields.kind === 'remote') {
    value.url = fields.url; value.headers = fields.headers as Record<string, string>
    delete value.command; delete value.environment
    if (fields.oauthMode === 'auto') delete value.oauth
    else if (fields.oauthMode === 'disabled') value.oauth = false
    else value.oauth = fields.oauthConfig
  } else {
    value.command = fields.command; value.environment = fields.environment as Record<string, string>
    delete value.url; delete value.headers; delete value.oauth
  }
  return value
}

export function parseMcpForm(fields: {
  advanced: string
  kind: 'remote' | 'local'
  enabled: boolean
  url: string
  headers: string
  command: string
  environment: string
  oauthMode: 'auto' | 'disabled' | 'configured'
  oauthConfig: string
}) {
  const advanced = parseObject(fields.advanced) as McpEntry
  if (fields.kind === 'local') {
    return buildMcpValue(advanced, {
      kind: 'local', enabled: fields.enabled, url: '', headers: {},
      command: fields.command.split('\n').map((item) => item.trim()).filter(Boolean),
      environment: parseObject(fields.environment, '环境变量'),
      oauthMode: 'auto', oauthConfig: {},
    })
  }
  return buildMcpValue(advanced, {
    kind: 'remote', enabled: fields.enabled, url: fields.url,
    headers: parseObject(fields.headers, '请求头'), command: [], environment: {},
    oauthMode: fields.oauthMode,
    oauthConfig: fields.oauthMode === 'configured' ? parseObject(fields.oauthConfig, 'OAuth 配置') : {},
  })
}

export function McpPage() {
  const draft = useDraft()
  const [editing, setEditing] = useState<string | null>(null)
  const [error, setError] = useState('')
  if (!draft.envelope) return <Loading />
  const entries = (draft.envelope.release.config.mcp ?? {}) as Record<string, McpEntry>

  function save(id: string, value: McpEntry) {
    try {
      const original = editing && editing !== '__new__' ? editing : null
      draft.updateConfig((config) => ({ ...config, mcp: putStableRecord((config.mcp ?? {}) as Record<string, McpEntry>, original, id, value) }))
      setEditing(null); setError('')
    } catch (reason) { setError(reason instanceof Error ? reason.message : '配置无效') }
  }

  return <>
    <PageHeader title="MCP" description="配置团队共享的远程或本地 MCP 服务。" action={<Button variant="contained" startIcon={<AddRounded />} onClick={() => { setError(''); setEditing('__new__') }}>添加 MCP</Button>} />
    <DraftHint />
    <Grid container spacing={2}>{Object.entries(entries).map(([id, entry]) => <Grid key={id} size={{ xs: 12, md: 6 }}><Card><CardContent><Stack direction="row"><Box flex={1}><Typography variant="h3">{id}</Typography><Stack direction="row" gap={1} mt={1}><Chip size="small" label={entry.type === 'local' || entry.command ? '本地' : '远程'} /><Chip size="small" color={entry.enabled === false ? 'default' : 'success'} label={entry.enabled === false ? '已停用' : '已启用'} />{typeof entry.oauth === 'object' && entry.oauth !== null && <Chip size="small" label="OAuth 已配置" />}{entry.oauth === false && <Chip size="small" label="OAuth 已禁用" />}</Stack></Box><IconButton aria-label={`编辑 ${id}`} onClick={() => { setError(''); setEditing(id) }}><EditRounded /></IconButton></Stack><Typography variant="body2" color="text.secondary" mt={2} noWrap>{entry.url ? String(entry.url) : Array.isArray(entry.command) ? entry.command.join(' ') : String(entry.command ?? '未设置命令')}</Typography></CardContent></Card></Grid>)}</Grid>
    {!Object.keys(entries).length && <Empty title="没有公共 MCP" detail="可添加远程 URL 或本地命令型 MCP。" />}
    {editing && <McpDialog key={editing} open id={editing === '__new__' ? '' : editing} entry={editing === '__new__' ? undefined : entries[editing]} error={error} onClose={() => { setEditing(null); setError('') }} onSave={save} onDelete={editing === '__new__' ? undefined : () => { draft.updateConfig((config) => updateRecord(config, 'mcp', editing, undefined)); setEditing(null) }} />}
  </>
}

function McpDialog({ open, id: initialId, entry, error, onClose, onSave, onDelete }: { open: boolean; id: string; entry?: McpEntry; error: string; onClose: () => void; onSave: (id: string, value: McpEntry) => void; onDelete?: () => void }) {
  const inferred = entry?.type === 'local' || entry?.command ? 'local' : 'remote'
  const initialOauth = entry?.oauth === false ? 'disabled' : typeof entry?.oauth === 'object' && entry.oauth !== null ? 'configured' : 'auto'
  const [id, setId] = useState(initialId)
  const [kind, setKind] = useState(inferred)
  const [enabled, setEnabled] = useState(entry?.enabled !== false)
  const [url, setUrl] = useState(String(entry?.url ?? ''))
  const [command, setCommand] = useState(Array.isArray(entry?.command) ? entry.command.join('\n') : String(entry?.command ?? ''))
  const [env, setEnv] = useState(JSON.stringify(entry?.environment ?? {}, null, 2))
  const [headers, setHeaders] = useState(JSON.stringify(entry?.headers ?? {}, null, 2))
  const [oauthMode, setOauthMode] = useState(initialOauth)
  const [oauthConfig, setOauthConfig] = useState(JSON.stringify(typeof entry?.oauth === 'object' && entry.oauth !== null ? entry.oauth : {}, null, 2))
  const [advanced, setAdvanced] = useState(JSON.stringify(entry ?? {}, null, 2))
  const [localError, setLocalError] = useState('')

  function submit() {
    try {
      const value = parseMcpForm({
        advanced, kind: kind as 'remote' | 'local', enabled, url, headers, command,
        environment: env, oauthMode: oauthMode as 'auto' | 'disabled' | 'configured', oauthConfig,
      })
      onSave(id, value); setLocalError('')
    } catch (reason) { setLocalError(reason instanceof Error ? reason.message : '配置无效') }
  }

  return <Dialog open={open} onClose={onClose} maxWidth="md"><DialogTitle>{entry ? `编辑 ${initialId}` : '添加 MCP'}</DialogTitle><DialogContent><Stack gap={2} pt={1}>
    {(error || localError) && <Alert severity="error">{error || localError}</Alert>}
    <TextField required label="稳定 ID" disabled={Boolean(entry)} value={id} onChange={(event) => setId(event.target.value)} helperText={entry ? '稳定 ID 不可修改' : '创建后不可改名，避免覆盖其他 MCP'} />
    <TextField select label="连接类型" value={kind} onChange={(event) => setKind(event.target.value)}><MenuItem value="remote">远程 URL</MenuItem><MenuItem value="local">本地命令</MenuItem></TextField>
    <FormControlLabel control={<Checkbox checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />} label="启用" />
    {kind === 'remote' ? <>
      <TextField required label="服务 URL" value={url} onChange={(event) => setUrl(event.target.value)} />
      <TextField label="请求头 JSON" multiline minRows={3} value={headers} onChange={(event) => setHeaders(event.target.value)} />
      <TextField select label="OAuth 行为" value={oauthMode} onChange={(event) => setOauthMode(event.target.value)}><MenuItem value="auto">自动 / 使用默认行为</MenuItem><MenuItem value="disabled">明确禁用 OAuth</MenuItem><MenuItem value="configured">使用以下 OAuth 配置</MenuItem></TextField>
      {oauthMode === 'configured' && <TextField label="OAuth 配置 JSON" multiline minRows={4} value={oauthConfig} onChange={(event) => setOauthConfig(event.target.value)} />}
    </> : <>
      <TextField required label="命令与参数（每行一项）" multiline minRows={3} value={command} onChange={(event) => setCommand(event.target.value)} />
      <TextField label="环境变量 JSON" multiline minRows={3} value={env} onChange={(event) => setEnv(event.target.value)} />
    </>}
    <Accordion><AccordionSummary expandIcon={<ExpandMoreRounded />}>高级单项 JSON</AccordionSummary><AccordionDetails><Alert severity="info" sx={{ mb: 2 }}>用于超时等复杂选项；结构化字段会覆盖对应键。</Alert><TextField fullWidth multiline minRows={8} value={advanced} onChange={(event) => setAdvanced(event.target.value)} inputProps={{ spellCheck: false }} /></AccordionDetails></Accordion>
  </Stack></DialogContent><DialogActions>{onDelete && <Button color="error" onClick={onDelete}>删除</Button>}<Box flex={1} /><Button onClick={onClose}>取消</Button><Button variant="contained" disabled={!id || (kind === 'remote' ? !url : !command)} onClick={submit}>保存到草稿</Button></DialogActions></Dialog>
}

export function RulesPage() {
  const draft = useDraft()
  const [editing, setEditing] = useState<string | null>(null)
  const [error, setError] = useState('')
  if (!draft.envelope) return <Loading />
  const rules = draft.envelope.release.rules
  const update = (next: Record<string, string>) => draft.setRelease({ ...draft.envelope!.release, rules: next })

  return <>
    <PageHeader title="公共指令" description="以稳定 ID 管理追加到用户环境的团队规则。" action={<Button variant="contained" startIcon={<AddRounded />} onClick={() => { setError(''); setEditing('__new__') }}>添加指令</Button>} />
    <DraftHint />
    <Stack gap={2}>{Object.entries(rules).map(([id, body]) => <Card key={id}><CardContent><Stack direction="row" gap={2}><Box flex={1} minWidth={0}><Typography variant="h3">{id}</Typography><Typography sx={{ whiteSpace: 'pre-wrap', mt: 1.5 }} color="text.secondary">{body}</Typography></Box><IconButton aria-label={`编辑 ${id}`} onClick={() => { setError(''); setEditing(id) }}><EditRounded /></IconButton></Stack></CardContent></Card>)}</Stack>
    {!Object.keys(rules).length && <Empty title="尚无公共指令" detail="添加清晰、可独立启停的团队工作规则。" />}
    {editing && <RuleDialog key={editing} open id={editing === '__new__' ? '' : editing} body={editing === '__new__' ? '' : rules[editing]} error={error} onClose={() => setEditing(null)} onSave={(id, body) => { try { update(putStableRecord(rules, editing === '__new__' ? null : editing, id, body)); setEditing(null) } catch (reason) { setError(reason instanceof Error ? reason.message : 'ID 已存在') } }} onDelete={editing === '__new__' ? undefined : () => { const next = { ...rules }; delete next[editing]; update(next); setEditing(null) }} />}
  </>
}

function RuleDialog({ open, id: initialId, body: initialBody, error, onClose, onSave, onDelete }: { open: boolean; id: string; body: string; error: string; onClose: () => void; onSave: (id: string, body: string) => void; onDelete?: () => void }) {
  const [id, setId] = useState(initialId); const [body, setBody] = useState(initialBody)
  return <Dialog open={open} onClose={onClose} maxWidth="md"><DialogTitle>{initialId ? '编辑公共指令' : '添加公共指令'}</DialogTitle><DialogContent><Stack gap={2} pt={1}>{error && <Alert severity="error">{error}</Alert>}<TextField label="稳定 ID" required disabled={Boolean(initialId)} value={id} onChange={(event) => setId(event.target.value)} helperText={initialId ? '稳定 ID 不可修改' : '用于用户侧保留启用/停用选择'} /><TextField label="指令正文" required multiline minRows={10} value={body} onChange={(event) => setBody(event.target.value)} /></Stack></DialogContent><DialogActions>{onDelete && <Button color="error" onClick={onDelete}>删除</Button>}<Box flex={1} /><Button onClick={onClose}>取消</Button><Button variant="contained" disabled={!id.trim() || !body.trim()} onClick={() => onSave(id.trim(), body)}>保存到草稿</Button></DialogActions></Dialog>
}

export function PromptsPage() {
  const draft = useDraft()
  const [tab, setTab] = useState<'agent' | 'command'>('agent')
  const [editing, setEditing] = useState<string | null>(null)
  const [error, setError] = useState('')
  if (!draft.envelope) return <Loading />
  const config = draft.envelope.release.config
  const records = (config[tab] ?? {}) as Record<string, JsonObject>
  const defaultAgent = String(config.default_agent ?? '')

  function save(id: string, value: JsonObject, setDefault: boolean) {
    try {
      const original = editing && editing !== '__new__' ? editing : null
      draft.updateConfig((old) => {
        let next = { ...old, [tab]: putStableRecord((old[tab] ?? {}) as Record<string, JsonObject>, original, id, value) }
        if (tab === 'agent') {
          if (setDefault) next = { ...next, default_agent: id }
          else if (next.default_agent === id) { next = { ...next }; delete next.default_agent }
        }
        return next
      })
      setEditing(null); setError('')
    } catch (reason) { setError(reason instanceof Error ? reason.message : '配置无效') }
  }

  return <>
    <PageHeader title="Agent 提示词" description="维护 Agent 基础提示词覆盖与可调用命令；用户自定义覆盖会保留。" action={<Button variant="contained" startIcon={<AddRounded />} onClick={() => { setError(''); setEditing('__new__') }}>添加{tab === 'agent' ? ' Agent' : '命令'}</Button>} />
    <DraftHint />
    <Stack direction="row" gap={1} mb={2}><Button variant={tab === 'agent' ? 'contained' : 'outlined'} onClick={() => { setTab('agent'); setEditing(null) }}>Agent 基础提示词</Button><Button variant={tab === 'command' ? 'contained' : 'outlined'} onClick={() => { setTab('command'); setEditing(null) }}>命令</Button></Stack>
    <Alert severity="info" sx={{ mb: 2 }}>{tab === 'agent' ? 'Agent 使用 prompt 字段覆盖基础提示词；公共指令页面用于追加团队规则。' : '命令使用 OpenCode 原生 template 字段，并可指定 description 和 agent。'}</Alert>
    <Grid container spacing={2}>{Object.entries(records).map(([id, value]) => <Grid key={id} size={{ xs: 12, md: 6 }}><Card><CardContent><Stack direction="row"><Box flex={1}><Typography variant="h3">{id}</Typography>{tab === 'agent' && defaultAgent === id && <Chip size="small" color="primary" label="默认 Agent" sx={{ mt: 1 }} />}<Typography color="text.secondary" mt={1} sx={{ whiteSpace: 'pre-wrap', display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{String(value.description ?? (tab === 'command' ? value.template : value.prompt) ?? '未填写描述')}</Typography></Box><IconButton aria-label={`编辑 ${id}`} onClick={() => { setError(''); setEditing(id) }}><EditRounded /></IconButton></Stack></CardContent></Card></Grid>)}</Grid>
    {!Object.keys(records).length && <Empty title={tab === 'agent' ? '尚无公共 Agent' : '尚无公共命令'} detail="使用名称、描述和提示词模板创建条目；复杂选项位于高级区域。" />}
    {editing && <PromptDialog key={`${tab}:${editing}`} open kind={tab} id={editing === '__new__' ? '' : editing} value={editing === '__new__' ? {} : records[editing]} isDefault={editing !== '__new__' && editing === defaultAgent} error={error} onClose={() => { setEditing(null); setError('') }} onSave={save} onDelete={editing === '__new__' ? undefined : () => { draft.updateConfig((old) => { let next = updateRecord(old, tab, editing, undefined); if (tab === 'agent' && next.default_agent === editing) { next = { ...next }; delete next.default_agent } return next }); setEditing(null) }} />}
  </>
}

export function buildPromptValue(kind: 'agent' | 'command', advanced: JsonObject, fields: { description: string; template: string; mode: string; model: string; agent: string }) {
  const next = { ...advanced }
  if (fields.description) next.description = fields.description
  else delete next.description
  if (kind === 'agent') {
    next.prompt = fields.template
    delete next.template
    if (fields.mode) next.mode = fields.mode
    else delete next.mode
    if (fields.model) next.model = fields.model
    else delete next.model
  } else {
    next.template = fields.template
    delete next.prompt
    if (fields.agent) next.agent = fields.agent
    else delete next.agent
  }
  return next
}

function PromptDialog({ open, kind, id: initialId, value, isDefault, error, onClose, onSave, onDelete }: { open: boolean; kind: 'agent' | 'command'; id: string; value: JsonObject; isDefault: boolean; error: string; onClose: () => void; onSave: (id: string, value: JsonObject, setDefault: boolean) => void; onDelete?: () => void }) {
  const [id, setId] = useState(initialId)
  const [description, setDescription] = useState(String(value.description ?? ''))
  const [template, setTemplate] = useState(String(kind === 'command' ? value.template ?? '' : value.prompt ?? ''))
  const [mode, setMode] = useState(String(value.mode ?? ''))
  const [model, setModel] = useState(String(value.model ?? ''))
  const [agent, setAgent] = useState(String(value.agent ?? ''))
  const [advanced, setAdvanced] = useState(JSON.stringify(value, null, 2))
  const [isDefaultAgent, setIsDefaultAgent] = useState(isDefault)
  const [localError, setLocalError] = useState('')

  function submit() {
    try {
      const next = buildPromptValue(kind, parseObject(advanced), { description, template, mode, model, agent })
      onSave(id, next, isDefaultAgent); setLocalError('')
    } catch (reason) { setLocalError(reason instanceof Error ? reason.message : '高级 JSON 无效') }
  }

  return <Dialog open={open} onClose={onClose} maxWidth="md"><DialogTitle>{initialId ? '编辑' : '添加'}{kind === 'agent' ? ' Agent' : '命令'}</DialogTitle><DialogContent><Stack gap={2} pt={1}>
    {(error || localError) && <Alert severity="error">{error || localError}</Alert>}
    <TextField label="稳定名称" required disabled={Boolean(initialId)} value={id} onChange={(event) => setId(event.target.value)} helperText={initialId ? '稳定名称不可修改' : '创建后不可改名，避免覆盖其他条目'} />
    <TextField label="描述" value={description} onChange={(event) => setDescription(event.target.value)} />
    <TextField label={kind === 'agent' ? '基础提示词（prompt）' : '命令模板（template）'} required multiline minRows={8} value={template} onChange={(event) => setTemplate(event.target.value)} />
    {kind === 'agent' ? <><Stack direction={{ xs: 'column', sm: 'row' }} gap={2}><TextField fullWidth select label="模式（可选）" value={mode} onChange={(event) => setMode(event.target.value)}><MenuItem value="">未指定</MenuItem><MenuItem value="primary">primary</MenuItem><MenuItem value="subagent">subagent</MenuItem><MenuItem value="all">all</MenuItem></TextField><TextField fullWidth label="模型（可选）" placeholder="provider/model" value={model} onChange={(event) => setModel(event.target.value)} /></Stack><FormControlLabel control={<Checkbox checked={isDefaultAgent} onChange={(event) => setIsDefaultAgent(event.target.checked)} />} label="设为 default_agent" /></> : <TextField label="执行 Agent（可选）" value={agent} onChange={(event) => setAgent(event.target.value)} />}
    <Accordion><AccordionSummary expandIcon={<ExpandMoreRounded />}>高级 JSON</AccordionSummary><AccordionDetails><Alert severity="info" sx={{ mb: 2 }}>用于 temperature、tools、permission 等复杂字段；上方字段保存时覆盖对应键。</Alert><TextField fullWidth multiline minRows={8} value={advanced} onChange={(event) => setAdvanced(event.target.value)} inputProps={{ spellCheck: false }} /></AccordionDetails></Accordion>
  </Stack></DialogContent><DialogActions>{onDelete && <Button color="error" onClick={onDelete}>删除</Button>}<Box flex={1} /><Button onClick={onClose}>取消</Button><Button variant="contained" disabled={!id || !template.trim()} onClick={submit}>保存到草稿</Button></DialogActions></Dialog>
}
