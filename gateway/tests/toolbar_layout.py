# Run with the project's coding-fleet-e2e:playwright-1.55.0 image.
from pathlib import Path
from playwright.sync_api import sync_playwright

source = Path(__file__).resolve().parents[1] / 'gateway'

with sync_playwright() as p:
    for name in ('chromium', 'webkit'):
        browser = getattr(p, name).launch()
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        page.route('http://fleet.test/**', lambda route: route.fulfill(content_type='text/html', body='''
            <html><head><meta name="viewport" content="width=device-width, initial-scale=1"></head>
            <body><button id="application-button">App</button></body></html>
        '''))
        page.goto('http://fleet.test/')
        page.evaluate('''() => {
            localStorage.setItem('coding-fleet-account', 'test');
            window.fetch = async () => ({ok: true, status: 200, json: async () => ({id: 'test'})});
        }''')
        # OpenChamber 1.23.0 adds mobile-pointer during app initialization.
        # Its global touch-target rule must not resize Fleet's narrow handle.
        page.add_style_tag(content='''
            :root.mobile-pointer:not(.desktop-runtime) button:not([role=radio]):not([role=checkbox]):not([role=switch]),
            :root.mobile-pointer:not(.desktop-runtime) .btn,
            :root.mobile-pointer:not(.desktop-runtime) [role=button],
            :root.mobile-pointer:not(.desktop-runtime) .oc-static-tool-row { min-width:36px; min-height:36px }
        ''')
        page.add_style_tag(content=(source / 'bridge.css').read_text())
        page.add_script_tag(content=(source / 'bridge.js').read_text())
        page.wait_for_timeout(300)

        for phase in ('initial', 'mobile-ready', 'expanded', 'collapsed'):
            if phase == 'mobile-ready':
                page.evaluate("document.documentElement.classList.add('mobile-pointer')")
            elif phase in ('expanded', 'collapsed'):
                page.locator('#coding-fleet-handle').tap()
            page.wait_for_timeout(300)
            geometry = page.evaluate('''() => {
                const handle = document.getElementById('coding-fleet-handle');
                const bounds = handle.getBoundingClientRect();
                const grip = getComputedStyle(handle, '::before');
                const transform = new DOMMatrix(grip.transform);
                return {
                    x: bounds.x, width: bounds.width,
                    gripX: bounds.x + parseFloat(grip.left) + transform.m41 + parseFloat(grip.width) / 2,
                    gripY: bounds.y + parseFloat(grip.top) + transform.m42 + parseFloat(grip.height) / 2,
                    centerY: bounds.y + bounds.height / 2,
                    appMinWidth: getComputedStyle(document.getElementById('application-button')).minWidth
                };
            }''')
            print(name, phase, geometry, flush=True)
            assert geometry['width'] == 18, f'{phase}: application styles resized the handle'
            assert abs(geometry['gripX'] - geometry['x'] - 9) < 1, f'{phase}: grip shifted horizontally'
            assert abs(geometry['gripY'] - geometry['centerY']) < 1, f'{phase}: grip shifted vertically'
            if phase != 'expanded':
                assert abs(geometry['x']) < 1, f'{phase}: handle clipped at the screen edge'
            if phase != 'initial':
                assert geometry['appMinWidth'] == '36px', 'application touch targets must retain their size'
        browser.close()
