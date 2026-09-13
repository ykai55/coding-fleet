import { useState } from 'react'
import { AppBar, Badge, Box, Button, Divider, Drawer, IconButton, List, ListItemButton, ListItemIcon, ListItemText, Stack, Toolbar, Tooltip, Typography, useMediaQuery, useTheme } from '@mui/material'
import MenuRounded from '@mui/icons-material/MenuRounded'
import DashboardRounded from '@mui/icons-material/DashboardRounded'
import PeopleRounded from '@mui/icons-material/PeopleRounded'
import HubRounded from '@mui/icons-material/HubRounded'
import KeyRounded from '@mui/icons-material/KeyRounded'
import LanRounded from '@mui/icons-material/LanRounded'
import GavelRounded from '@mui/icons-material/GavelRounded'
import SmartToyRounded from '@mui/icons-material/SmartToyRounded'
import ExtensionRounded from '@mui/icons-material/ExtensionRounded'
import NewReleasesRounded from '@mui/icons-material/NewReleasesRounded'
import OpenInNewRounded from '@mui/icons-material/OpenInNewRounded'
import LogoutRounded from '@mui/icons-material/LogoutRounded'
import SaveRounded from '@mui/icons-material/SaveRounded'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { api, json } from './api'
import { clearBrowserState } from './auth'
import { useDraft } from './DraftContext'
import type { Me } from './types'

const width = 254
const adminItems = [
  ['概览', '/', <DashboardRounded />], ['账号与实例', '/accounts', <PeopleRounded />], ['模型配置', '/providers', <HubRounded />],
  ['模型认证', '/credentials', <KeyRounded />], ['MCP', '/mcp', <LanRounded />], ['公共指令', '/rules', <GavelRounded />],
  ['Agent 提示词', '/prompts', <SmartToyRounded />], ['SKILL', '/skills', <ExtensionRounded />], ['版本发布', '/releases', <NewReleasesRounded />],
] as const

export function Shell({ me }: { me: Me }) {
  const [mobileOpen, setMobileOpen] = useState(false)
  const theme = useTheme(); const desktop = useMediaQuery(theme.breakpoints.up('md'))
  const draft = useDraft(); const location = useLocation(); const navigate = useNavigate()
  const items = me.admin ? adminItems : [adminItems[0], adminItems[3]]
  const inDraft = ['/providers', '/mcp', '/rules', '/prompts', '/skills'].includes(location.pathname)

  async function logout() {
    const result = await api<{ redirect: string }>('/fleet/logout', json('POST', {}))
    await clearBrowserState(null); window.location.assign(result.redirect)
  }
  function go(path: string) {
    if (draft.dirty && inDraft && !window.confirm('公共草稿有尚未保存的修改。离开后修改仍保留在本次页面会话，确认继续？')) return
    navigate(path); setMobileOpen(false)
  }
  const navigation = <Box height="100%" display="flex" flexDirection="column" bgcolor="#101c2c" color="white">
    <Stack px={3} py={3}><Typography fontWeight={800} fontSize={18}>CODING FLEET</Typography><Typography variant="caption" sx={{ color: '#8ea5ad', letterSpacing: '.16em' }}>CONTROL PLANE</Typography></Stack>
    <List sx={{ px: 1.5 }}>{items.map(([label, path, icon]) => <ListItemButton key={path} component={NavLink} to={path} onClick={(event) => { event.preventDefault(); go(path) }} selected={location.pathname === path} sx={{ mb: .5, borderRadius: 2, color: '#b9c8cd', '&.Mui-selected': { bgcolor: 'rgba(105,201,187,.16)', color: '#8bd7cc' }, '&.Mui-selected:hover': { bgcolor: 'rgba(105,201,187,.2)' } }}><ListItemIcon sx={{ minWidth: 38, color: 'inherit' }}>{icon}</ListItemIcon><ListItemText primary={label} /></ListItemButton>)}</List>
    <Box flex={1} /><Divider sx={{ borderColor: 'rgba(255,255,255,.1)' }} /><Box p={2.5}><Typography fontWeight={650}>{me.username}</Typography><Typography variant="caption" sx={{ color: '#8ea5ad' }}>{me.admin ? '平台管理员' : '普通用户'}</Typography></Box>
  </Box>
  return <Box display="flex" minHeight="100vh">
    <AppBar position="fixed" color="inherit" elevation={0} sx={{ width: { md: `calc(100% - ${width}px)` }, ml: { md: `${width}px` }, borderBottom: 1, borderColor: 'divider' }}><Toolbar>
      {!desktop && <IconButton aria-label="打开导航" onClick={() => setMobileOpen(true)}><MenuRounded /></IconButton>}<Box flex={1} />
      {me.admin && inDraft && <Tooltip title={draft.dirty ? '有未保存修改' : '草稿已保存'}><Badge color="warning" variant="dot" invisible={!draft.dirty}><Button startIcon={<SaveRounded />} disabled={!draft.dirty || draft.saving} onClick={() => void draft.save().catch(() => undefined)}>{draft.saving ? '保存中' : '保存草稿'}</Button></Badge></Tooltip>}
      <Button href={me.instance_url} target="_blank" rel="noopener noreferrer" startIcon={<OpenInNewRounded />}>打开开发机</Button><IconButton aria-label="退出登录" onClick={() => void logout()}><LogoutRounded /></IconButton>
    </Toolbar></AppBar>
    <Box component="nav" sx={{ width: { md: width }, flexShrink: { md: 0 } }}><Drawer variant={desktop ? 'permanent' : 'temporary'} open={desktop || mobileOpen} onClose={() => setMobileOpen(false)} ModalProps={{ keepMounted: true }} sx={{ '& .MuiDrawer-paper': { width, border: 0 } }}>{navigation}</Drawer></Box>
    <Box component="main" flex={1} minWidth={0} pt="64px"><Box sx={{ p: { xs: 2, sm: 3, lg: 4 }, maxWidth: 1500, mx: 'auto' }}><Outlet /></Box></Box>
  </Box>
}
