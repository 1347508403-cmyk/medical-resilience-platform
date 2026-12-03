/* The saved HTML is a doorway; platform data is served by the local service. */
(() => {
  'use strict';
  if (location.protocol !== 'file:') {
    const target=new URL(location.href);
    if(target.searchParams.has('system')&&target.searchParams.get('system')!=='medical'){target.searchParams.set('system','medical');target.searchParams.set('view','cases');target.searchParams.delete('case_id');target.searchParams.delete('run_id');location.replace(target.href);return;}
    const script = document.createElement('script');
    script.src = 'app.js?v=20261124-buildings';
    document.body.appendChild(script);
    return;
  }

  // Keep the requested case and view, without accepting a different destination.
  const destination = new URL('http://127.0.0.1:4190/index.html');
  destination.search = location.search;
  destination.hash = location.hash;
  document.documentElement.classList.add('platform-entry-page');
  document.body.classList.add('platform-entry-page');
  const app = document.getElementById('app');
  app.dataset.ready = 'true';
  app.innerHTML = `
    <main class="platform-entry" aria-labelledby="platform-entry-title">
      <div class="platform-entry-brand"><span aria-hidden="true">▦</span>医疗系统韧性评估平台</div>
      <section class="platform-entry-card">
        <p class="platform-entry-eyebrow">平台启动入口</p>
        <h1 id="platform-entry-title">请从本机服务进入平台</h1>
        <p class="platform-entry-intro">您打开的是平台页面文件。案例、计算和地图需要通过本机服务使用。</p>
        <ol class="platform-entry-steps">
          <li><strong>启动平台</strong><span>在项目根目录双击“启动医疗平台.cmd”，等待提示“平台已就绪”或“READY”。</span></li>
          <li><strong>进入工作台</strong><span>服务启动后，点击下方“进入平台”。已有案例和计算结果会继续保留。</span></li>
        </ol>
        <p id="platform-entry-status" class="platform-entry-status" role="status" aria-live="polite">正在检查本机服务…</p>
        <div class="platform-entry-actions">
          <a id="platform-entry-open" class="platform-entry-primary">进入平台</a>
          <button id="platform-entry-retry" type="button">重新检查</button>
        </div>
        <p class="platform-entry-tip">以后直接使用“启动医疗平台.cmd”打开平台即可。</p>
      </section>
    </main>`;
  const link = document.getElementById('platform-entry-open');
  const retry = document.getElementById('platform-entry-retry');
  const status = document.getElementById('platform-entry-status');
  link.href = destination.href;

  async function checkService() {
    if (retry.disabled) return;
    retry.disabled = true;
    status.textContent = '正在检查本机服务…';
    status.dataset.state = 'checking';
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    let timer;
    try {
      // Only test reachability here. No case data or writes are requested from file:.
      const timeout = new Promise((_, reject) => {
        timer = setTimeout(() => {
          controller?.abort();
          reject(new Error('timeout'));
        }, 3000);
      });
      const response = await Promise.race([
        fetch('http://127.0.0.1:4190/api/health', {
          mode: 'no-cors', cache: 'no-store', credentials: 'omit',
          referrerPolicy: 'no-referrer', ...(controller ? {signal: controller.signal} : {})
        }),
        timeout
      ]);
      if (!response || (response.type !== 'opaque' && !response.ok)) throw new Error('unavailable');
      status.textContent = '本机服务已连接，正在进入平台…';
      status.dataset.state = 'ready';
      location.replace(destination.href);
    } catch (_) {
      status.textContent = '尚未连接到本机服务。请先启动平台；如果浏览器阻止了检查，也可以直接点击“进入平台”。';
      status.dataset.state = 'unavailable';
    } finally {
      clearTimeout(timer);
      retry.disabled = false;
    }
  }
  retry.addEventListener('click', checkService);
  checkService();
})();
