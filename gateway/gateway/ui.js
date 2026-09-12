"use strict";
const $ = selector => document.querySelector(selector);
const csrf = $('meta[name="csrf-token"]').content;
const own = document.body.dataset.userId;
const isAdmin = document.body.dataset.admin === 'true';
const statusNames = {running:'运行中',stopped:'已停止',missing:'未配置',error:'异常',starting:'启动中',created:'已创建'};
function message(text) { $('#message').textContent = text; }
async function api(path, method='GET', body) {
  const response = await fetch(path, {method, credentials:'same-origin', headers:{'Content-Type':'application/json','X-CSRF-Token':csrf}, body:body === undefined ? undefined : JSON.stringify(body)});
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && own) location.assign('/_platform/login');
    throw new Error(result.detail || '请求失败，请稍后重试');
  }
  return result;
}
function bind(selector, event, action) {
  const node = $(selector);
  if (!node) return;
  node.addEventListener(event, async e => {
    e.preventDefault();
    const buttons = node.matches('button') ? [node] : [...node.querySelectorAll('button')];
    buttons.forEach(b => b.disabled = true);
    try { await action(e); } catch (error) { message(error instanceof SyntaxError ? 'JSON 格式无效，请检查后重试' : error.message); }
    finally { buttons.forEach(b => b.disabled = false); }
  });
}
bind('#login','submit',async e => {
  const data = new FormData(e.target);
  try {
    const result = await api('/_platform/login','POST',{username:data.get('username'),password:data.get('password'),csrf});
    await window.codingFleetAuthTransition(result.account_id);
    location.assign(result.redirect);
  } catch (error) {
    message(error.message + '；请刷新页面后重试。');
    e.target.elements.password.value = '';
  }
});
bind('#logout','click',async () => {
  const result = await api('/_platform/logout','POST',{});
  await window.codingFleetAuthTransition(null);
  location.assign(result.redirect);
});
const selected = () => $('#selected-user').value;
function describe(record) {
  const release = record.applied_release == null ? '未知' : record.applied_release === '' ? '未采用' : record.applied_release;
  return `状态：${statusNames[record.status] || '状态未知'}；CPU：${record.cpu ?? '未配置'}；内存：${record.memory_mb ?? '未配置'} MiB；磁盘：${record.disk_gb ?? '未配置'} GiB；公共版本：${release}`;
}
function describeStats(stats) {
  const mib = value => value == null ? '未知' : `${(value / 1048576).toFixed(1)} MiB`;
  const gib = value => value == null ? '未知' : `${(value / 1073741824).toFixed(2)} GiB`;
  const enforcement = stats.disk_enforced === true ? '已强制执行' : stats.disk_enforced === false ? '未强制执行' : '未知';
  return `CPU 使用率：${stats.cpu_percent == null ? '未知' : stats.cpu_percent.toFixed(1) + '%'}；内存使用／上限：${mib(stats.memory_bytes)}／${mib(stats.memory_limit_bytes)}；磁盘使用／上限：${gib(stats.disk_used_bytes)}／${gib(stats.disk_limit_bytes)}；磁盘硬配额：${enforcement}`;
}
async function refreshOwn() {
  $('#own-status').textContent = describe(await api(`/_platform/api/instances/${own}`));
  $('#own-stats').textContent = describeStats(await api(`/_platform/api/instances/${own}/stats`));
}
async function refreshSelected(fill=false) {
  if (!selected()) return;
  const uid = selected();
  const record = await api(`/_platform/api/instances/${uid}`);
  const stats = await api(`/_platform/api/instances/${uid}/stats`);
  if (selected() !== uid) return;
  $('#selected-status').textContent = describe(record);
  $('#selected-stats').textContent = describeStats(stats);
  if (fill) {
    for (const key of ['cpu','memory_mb','disk_gb']) $('#configure').elements[key].value = record[key] ?? ({cpu:2,memory_mb:2048,disk_gb:20}[key]);
    $('#replace-env').checked = false;
    $('#configure').elements.env.value = '{}';
    $('#configure').elements.env.disabled = true;
  }
}
async function refreshUsers() {
  const users = await api('/_platform/api/users');
  const previous = selected();
  $('#selected-user').replaceChildren(...users.map(user => {
    const option = document.createElement('option'); option.value = user.id;
    option.textContent = `${user.username}${user.admin ? '（管理员）' : ''}${user.disabled ? '（已禁用）' : ''}`;
    return option;
  }));
  if (users.some(user => user.id === previous)) $('#selected-user').value = previous;
  await refreshSelected(true);
}
async function refreshReleases() {
  const result = await api('/_platform/api/releases');
  $('#current-release').textContent = `当前激活版本：${result.current || '无'}`;
  $('#release-id').replaceChildren(...result.releases.map(release => {
    const option = document.createElement('option'); option.value = release.id; option.textContent = release.id; return option;
  }));
}
bind('#create-user','submit',async e => {
  const form = e.target;
  await api('/_platform/api/users','POST',{username:form.elements.username.value,password:form.elements.password.value,admin:form.elements.admin.checked});
  form.reset(); message('账号已创建，请选择该账号并保存实例配额。'); await refreshUsers();
});
bind('#selected-user','change',() => refreshSelected(true));
bind('#replace-env','change',e => { $('#configure').elements.env.disabled = !e.target.checked; });
bind('#disable','click',async () => {
  if (!confirm('确认禁用所选账号？其所有登录会被撤销，实例将停止。')) return;
  await api(`/_platform/api/users/${selected()}/disable`,'POST',{}); message('账号已禁用，实例已停止。'); await refreshUsers();
});
bind('#reset-password','submit',async e => {
  await api(`/_platform/api/users/${selected()}/password`,'POST',{password:e.target.elements.password.value});
  e.target.reset(); message('密码已重置，全部登录已撤销。');
});
bind('#configure','submit',async e => {
  const fields = e.target.elements;
  const data = {cpu:Number(fields.cpu.value),memory_mb:Number(fields.memory_mb.value),disk_gb:Number(fields.disk_gb.value)};
  if (fields.replace_env.checked) data.env = JSON.parse(fields.env.value);
  await api(`/_platform/api/instances/${selected()}`,'PUT',data);
  fields.replace_env.checked = false;
  fields.env.value = '{}'; fields.env.disabled = true;
  message('配置已保存。环境变量修改后请重建实例。'); await refreshSelected();
});
for (const [selector,id] of [['#own-actions',() => own],['#admin-actions',selected]]) {
  bind(selector,'click',async e => {
    const action = e.target.dataset.action;
    if (!action) return;
    if (action !== 'start' && !confirm('此操作将中断实例连接，确认继续？')) return;
    await api(`/_platform/api/instances/${id()}/${action}`,'POST',{});
    message('实例操作已完成。'); await refreshOwn(); if (isAdmin) await refreshSelected();
  });
}
bind('#publish','submit',async e => {
  await api('/_platform/api/releases','POST',JSON.parse(e.target.elements.release.value));
  message('公共版本已发布，可以选择激活。'); await refreshReleases();
});
bind('#activate','submit',async () => {
  if (!$('#release-id').value) return;
  await api(`/_platform/api/releases/${encodeURIComponent($('#release-id').value)}/activate`,'POST',{});
  message('公共版本已激活，将在实例下次启动时采用。'); await refreshReleases();
});
async function poll() {
  try {
    if (!document.hidden) {
      await refreshOwn();
      if (isAdmin) await refreshSelected();
      const system = await api('/_platform/api/system');
      $('#quota-mode').textContent = system.quota_enforced ? '持久磁盘硬配额已启用。' : '持久磁盘配额未强制执行；开发模式不能提供磁盘硬限制。';
      if (!system.ready) $('#quota-mode').textContent += ' 控制服务尚未就绪，请联系管理员。';
    }
  } catch (error) { message(error.message); }
  setTimeout(poll,10000);
}
if (own) {
  if (localStorage.getItem('coding-fleet-account') !== own) window.codingFleetAuthTransition(own);
  if (isAdmin) Promise.all([refreshUsers(),refreshReleases()]).catch(error => message(error.message));
  poll();
}
