from html import escape

from starlette.responses import HTMLResponse


def page(login=False, csrf="", user=None, admin=False, instance_url="", setup=""):
    if login:
        body = """<h1>登录开发平台</h1><p>登录后将在当前地址打开你的专属开发环境。</p>
        <form id="login"><label>账号<input name="username" autocomplete="username" required maxlength="64"></label>
        <label>密码<input name="password" type="password" autocomplete="current-password" required maxlength="256"></label>
        <button>登录</button></form>"""
    else:
        prompt = "<p><strong>你的实例尚未配置，请联系管理员完成配额配置。</strong></p>" if setup == "missing" else (
            "<p><strong>你的实例当前已停止，可在下方启动后打开。</strong></p>" if setup == "stopped" else "")
        body = f"""<header><h1>开发平台</h1><span>{escape(user['username'])}</span>
        <button id="logout">退出登录</button></header>
        <section><h2>我的开发实例</h2>{prompt}<p id="quota-mode">正在获取配额状态…</p>
        <p id="own-status">正在获取实例状态…</p>
        <p id="own-stats">正在获取资源使用情况…</p>
        <a href="{escape(instance_url)}">打开开发实例</a>
        <p>首次使用请由管理员配置实例。平台始终在当前地址按登录账号连接对应开发环境。</p>
        <div id="own-actions"><button data-action="start">启动</button><button data-action="stop">停止</button>
        <button data-action="restart">重启</button></div></section>"""
        if admin:
            body += """<section><h2>账号管理</h2><form id="create-user">
            <label>新账号<input name="username" required pattern="[a-zA-Z0-9][a-zA-Z0-9_.-]{2,63}" autocomplete="off"></label>
            <label>初始密码<input name="password" type="password" required minlength="12" maxlength="256" autocomplete="new-password"></label>
            <label><input name="admin" type="checkbox">授予管理员权限</label><button>创建账号</button></form>
            <label>管理账号<select id="selected-user"></select></label><p id="selected-status"></p><p id="selected-stats"></p>
            <button id="disable">禁用账号并停止实例</button>
            <form id="reset-password"><label>新密码<input name="password" type="password" minlength="12" maxlength="256" autocomplete="new-password" required></label>
            <button>重置密码并撤销全部登录</button></form></section>
            <section><h2>实例配额与环境变量</h2><form id="configure">
            <label>CPU 核数<input name="cpu" type="number" min="0.1" max="128" step="0.1" value="2" required></label>
            <label>内存（MiB）<input name="memory_mb" type="number" min="128" value="2048" required></label>
            <label>持久磁盘（GiB）<input name="disk_gb" type="number" min="1" value="20" required></label>
            <fieldset><legend>管理员环境变量</legend>
            <label><input id="replace-env" name="replace_env" type="checkbox">替换环境变量</label>
            <label>环境变量完整 JSON<textarea name="env" rows="6" spellcheck="false" disabled>{}</textarea></label>
            <p>默认保留已有环境变量。勾选后按所填 JSON 完整替换，填写 {} 将清空。已有秘密值不会回显；修改环境变量后请重建实例，用户目录保留。</p></fieldset>
            <button>保存配置／创建实例</button></form><div id="admin-actions">
            <button data-action="start">启动</button><button data-action="stop">停止</button>
            <button data-action="restart">重启</button><button data-action="rebuild">重建（保留用户目录）</button></div></section>
            <section><h2>公共版本</h2><p>发布不可变版本；激活后在各实例下一次容器启动时采用。</p>
            <form id="publish"><label>公共配置 JSON<textarea name="release" rows="13" spellcheck="false">{
  "id": "v1",
  "config": {},
  "rules": {},
  "skills": {}
}</textarea></label><button>发布版本</button></form><p id="current-release"></p>
            <form id="activate"><label>已发布版本<select id="release-id"></select></label><button>激活所选版本</button></form></section>"""
    content = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="csrf-token" content="{escape(csrf)}"><title>开发平台</title>
    <link rel="stylesheet" href="/_platform/assets/ui.css"><script src="/_platform/assets/auth-transition.js" defer></script>
    <script src="/_platform/assets/ui.js" defer></script></head>
    <body data-user-id="{escape(user['id'] if user else '')}" data-admin="{'true' if admin else 'false'}">
    <main><p id="message" role="status" aria-live="polite"></p>{body}</main></body></html>"""
    return HTMLResponse(content, headers={"Content-Security-Policy":
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"})
