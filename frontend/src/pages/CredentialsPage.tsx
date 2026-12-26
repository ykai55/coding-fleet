import { useEffect, useState } from 'react'
import { Alert, Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Grid, IconButton, Stack, TextField, Typography } from '@mui/material'
import AddRounded from '@mui/icons-material/AddRounded'
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded'
import KeyRounded from '@mui/icons-material/KeyRounded'
import { api, json } from '../api'
import { ConfirmDialog, Empty, ErrorAlert, Loading, PageHeader } from '../components'
import type { Me } from '../types'
import { CodexAccounts } from './CodexAccounts'

interface Credential { provider: string; configured: boolean; updated_at?: string }
interface CredentialEnvelope { revision: number; credentials: Credential[] }

export function CredentialsPage({ me }: { me: Me }) {
  return <><Box mb={3}><APIKeys me={me}/></Box><CodexAccounts admin={me.admin}/></>
}

function APIKeys({ me }: { me: Me }) {
  const [data, setData] = useState<CredentialEnvelope | null>(null); const [error, setError] = useState<unknown>(); const [editing, setEditing] = useState<string | null>(null); const [removing, setRemoving] = useState<string | null>(null); const [busy,setBusy]=useState(false)
  async function load(){if(!me.admin)return;try{setData(await api('/fleet/api/credentials'))}catch(reason){setError(reason)}}
  useEffect(()=>{void load()},[me.admin])
  if(!me.admin)return <><PageHeader title="模型认证" description="模型供应商与凭据由平台统一管理。"/><Card><CardContent sx={{p:4}}><KeyRounded color="primary" sx={{fontSize:40}}/><Typography variant="h2" mt={2}>企业模式已启用</Typography><Typography color="text.secondary" mt={1} maxWidth={700}>开发机使用管理员配置的模型供应商和 API Key。如需新增模型或更新认证，请联系平台管理员；更新后通过平台重启开发机生效。</Typography><Button href={me.instance_url} target="_blank" rel="noopener noreferrer" variant="contained" sx={{mt:3}}>打开开发机</Button></CardContent></Card></>
  if(!data)return error?<ErrorAlert error={error} retry={()=>void load()}/>:<Loading/>
  async function save(provider:string,key:string){setBusy(true);try{await api(`/fleet/api/credentials/${encodeURIComponent(provider)}`,json('PUT',{key}));setEditing(null);await load()}catch(reason){setError(reason)}finally{setBusy(false)}}
  async function remove(){if(!removing)return;setBusy(true);try{await api(`/fleet/api/credentials/${encodeURIComponent(removing)}`,{method:'DELETE'});setRemoving(null);await load()}catch(reason){setError(reason)}finally{setBusy(false)}}
  return <><PageHeader title="模型认证" description="管理平台 Provider 的共享 API Key；密钥只写入，不可读取。" action={<Button variant="contained" startIcon={<AddRounded/>} onClick={()=>setEditing('')}>添加认证</Button>}/><Alert severity="info" sx={{mb:3}}>企业模式下，模型供应商与凭据由平台统一管理。共享 API Key 不进入公共草稿，也不会回显；添加、替换或删除后，通过平台重启开发机生效。</Alert>{error&&<Box mb={2}><ErrorAlert error={error}/></Box>}<Grid container spacing={2}>{data.credentials.map((item)=><Grid key={item.provider} size={{xs:12,md:6,lg:4}}><Card><CardContent><Stack direction="row"><Box flex={1}><Typography variant="h3">{item.provider}</Typography><Typography variant="body2" color="text.secondary" mt={1}>{item.updated_at?`更新于 ${new Date(item.updated_at).toLocaleString('zh-CN')}`:'更新时间未知'}</Typography></Box><Chip color="success" size="small" label="已配置"/></Stack><Stack direction="row" gap={1} mt={3}><Button variant="outlined" onClick={()=>setEditing(item.provider)}>替换密钥</Button><IconButton color="error" aria-label={`删除 ${item.provider} 密钥`} onClick={()=>setRemoving(item.provider)}><DeleteOutlineRounded/></IconButton></Stack></CardContent></Card></Grid>)}</Grid>{!data.credentials.length&&<Empty title="尚无共享认证" detail="添加 Provider API Key，并通过平台重启开发机以采用平台认证。"/>}<CredentialDialog key={editing} open={editing!==null} initialProvider={editing??''} busy={busy} onClose={()=>setEditing(null)} onSave={save}/><ConfirmDialog open={removing!==null} title="删除共享 API Key？" detail="通过平台重启开发机后移除该平台密钥。需要停用整个供应商时，还应从公共配置中移除对应定义。" danger confirmText="删除密钥" busy={busy} onClose={()=>setRemoving(null)} onConfirm={()=>void remove()}/></>
}
function CredentialDialog({open,initialProvider,busy,onClose,onSave}:{open:boolean;initialProvider:string;busy:boolean;onClose:()=>void;onSave:(provider:string,key:string)=>Promise<void>}){const[provider,setProvider]=useState(initialProvider);const[key,setKey]=useState('');return <Dialog open={open} onClose={busy?undefined:onClose}><DialogTitle>{initialProvider?'替换共享密钥':'添加共享认证'}</DialogTitle><DialogContent><Stack gap={2} pt={1}><Alert severity="info">提交后密钥不会再次显示。请确认 Provider ID 与模型配置完全一致。</Alert><TextField label="Provider ID" required disabled={Boolean(initialProvider)} value={provider} onChange={(e)=>setProvider(e.target.value)} autoComplete="off"/><TextField label="API Key" required type="password" value={key} onChange={(e)=>setKey(e.target.value)} autoComplete="new-password"/></Stack></DialogContent><DialogActions><Button onClick={onClose} disabled={busy}>取消</Button><Button variant="contained" disabled={busy||!provider.trim()||!key.trim()} onClick={()=>void onSave(provider.trim(),key)}>确认写入</Button></DialogActions></Dialog>}
