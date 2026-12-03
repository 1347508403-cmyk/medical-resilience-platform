/* Case-bound task conversation. Numerical results and report files come from the local service. */
(() => {
  'use strict';
  const API = '/api/medical/agent';
  const SESSION_KEY = 'medical-agent-session-v1:';
  const TERMINAL = new Set(['completed', 'failed', 'needs_input', 'interrupted']);
  const REPORT_COMMAND = '按当前规则生成评价学术报告';
  const STATUS = {queued:'任务已排队', running:'任务执行中', completed:'任务已完成', failed:'任务失败', needs_input:'需要补充信息', interrupted:'任务已中断'};
  const STEP_LABELS = {planner:'理解指令与核对配置', run:'计算医疗系统恢复过程', assess:'计算韧性指标与等级', report:'生成学术报告'};
  const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const states = new Map();
  let activeCase = null, capabilities = null, capabilityPromise = null, capabilityError = '';
  const element = selector => document.querySelector(selector);
  const context = () => window.getMedicalAgentContext?.();
  const isBusy = state => state.submitting || Boolean(state.task && !TERMINAL.has(state.task.status));
  const currentState = () => states.get(activeCase);
  const ordered = value => Array.isArray(value) ? value.map(ordered) : value && typeof value === 'object' ? Object.fromEntries(Object.keys(value).sort().map(key => [key,ordered(value[key])])) : value;
  const contextKey = value => JSON.stringify(ordered({case_id:value?.case_id,dataset_id:value?.dataset_id,run_id:value?.run_id,config:value?.config,criteria:value?.criteria}));

  function stateFor(id) {
    if (!states.has(id)) {
      let sessionId = null;
      try {sessionId = localStorage.getItem(SESSION_KEY + id);} catch (_) {}
      states.set(id, {caseId:id, sessionId, messages:[], task:null, draft:'', error:'', notice:'', historyOpen:false, submitting:false, initialized:false, loading:null, timer:null, pending:null, pendingContext:null, sessionConflict:false, followTask:null, resultTarget:null});
    }
    return states.get(id);
  }
  async function api(path, body) {
    const response = await fetch(API + path, {cache:'no-store', ...(body === undefined ? {} : {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
    }), signal:AbortSignal.timeout(body === undefined ? 20000 : 60000)});
    let data;
    try {data = await response.json();} catch (_) {throw new Error('助手接口未接入。请重启本机平台服务后重试；原有计算功能可继续使用。');}
    if (!response.ok) {
      const error = new Error(response.status === 404 && path === '/capabilities'
        ? '当前服务尚未加载医疗任务助手。请重启本机平台服务后重试；原有计算功能可继续使用。'
        : data.error || data.message || `助手请求失败（HTTP ${response.status}）`);
      error.status = response.status;
      throw error;
    }
    return data;
  }
  async function loadCapabilities(force = false) {
    if (force) {capabilities = null; capabilityPromise = null; capabilityError = '';}
    if (capabilities) return capabilities;
    if (!capabilityPromise) capabilityPromise = api('/capabilities').then(value => {
      capabilities = value;
      capabilityError = value.enabled ? '' : '医疗任务助手尚未启用。原有计算和评价功能可继续使用。';
      return value;
    }).catch(error => {
      capabilityError = error.status ? error.message : `未连接医疗任务助手：${error.message || '网络异常'} 请检查或重启本机服务；原有计算功能可继续使用。`;
      return null;
    }).finally(() => {capabilityPromise = null; paint(currentState());});
    return capabilityPromise;
  }
  function saveSession(state, id) {
    state.sessionId = id;
    try {if(id)localStorage.setItem(SESSION_KEY + state.caseId, id);else localStorage.removeItem(SESSION_KEY + state.caseId);} catch (_) {}
  }
  function adoptSession(state, session) {
    if (session.case_id !== state.caseId) throw new Error('会话与当前案例不一致，请重新连接助手。');
    saveSession(state, session.id);
    state.messages = Array.isArray(session.messages) ? session.messages.filter(message => ['user','assistant'].includes(message.role)) : [];
    return session.active_task_id || [...state.messages].reverse().find(message => message.task_id)?.task_id || null;
  }
  async function initialize(state) {
    if (state.initialized) return;
    if (state.loading) return state.loading;
    state.loading = (async () => {
      const available = await loadCapabilities();
      if (!available?.enabled) return;
      if (state.sessionId) {
        try {
          const session = await api('/sessions/' + encodeURIComponent(state.sessionId));
          const taskId = adoptSession(state, session);
          if (session.active_task_id && !state.followTask) state.followTask = {id:session.active_task_id,contextKey:null};
          if (taskId) await poll(state, taskId);
        } catch (error) {
          if (error.status === 404) saveSession(state, null);
          else throw error;
        }
      }
      state.initialized = true;
    })().catch(error => {state.error = error.message;}).finally(() => {state.loading = null; paint(state);});
    return state.loading;
  }
  function schedule(state, taskId) {
    clearTimeout(state.timer);
    state.timer = setTimeout(() => poll(state, taskId), 1800);
  }
  async function poll(state, taskId) {
    clearTimeout(state.timer);state.timer = null;
    try {
      const task = await api('/tasks/' + encodeURIComponent(taskId));
      state.task = task;
      state.error = '';
      if (state.followTask?.id === taskId && state.followTask.contextKey === null && task.expected_context) state.followTask.contextKey = contextKey(task.expected_context);
      if (!TERMINAL.has(task.status)) schedule(state, taskId);
      else if (state.sessionId) {
        try {adoptSession(state, await api('/sessions/' + encodeURIComponent(state.sessionId)));} catch (_) {}
      }
      if (TERMINAL.has(task.status) && state.followTask?.id === taskId) {
        const submitted = state.followTask;
        state.followTask = null;
        const runId = task.status === 'completed' && task.run_ids?.at(-1);
        const latest = context();
        if (runId && /^[a-zA-Z0-9_-]+$/.test(runId) && activeCase === state.caseId && latest?.case_id === state.caseId) {
          if (contextKey(latest) === submitted.contextKey) {
            state.resultTarget = {runId,contextKey:submitted.contextKey};
            if (latest.run_id !== runId) {
              state.notice = '计算已完成，正在打开最新运行的评价；本案例对话将保留。';
              paint(state);
              await window.CaseManager.navigate(state.caseId,runId,'assessment');
            }
          } else state.notice = '任务已完成；当前输入或参数已改变。请通过结果卡片选择对应运行，或按当前参数重新计算。';
        }
      }
    } catch (error) {
      state.error = `任务状态暂时无法读取：${error.message} 已提交的任务不会重复发送。`;
      schedule(state, taskId);
    }
    paint(state);
  }
  function modeLabel(state) {
    if (!capabilities?.enabled) return '等待连接本机服务';
    if (!capabilities.model_configured || (state?.task?.mode || capabilities.mode) === 'local_limited') return '有限本地模式 · 未使用对话模型';
    return `对话模型已配置${capabilities.model ? ' · ' + capabilities.model : ''}`;
  }
  function safeReportLink(value, reportId) {
    if (typeof value !== 'string' || !/^[a-f0-9]{32}$/.test(reportId || '')) return null;
    try {
      const url = new URL(value, location.href);
      const prefix = '/api/medical/reports/' + reportId + '/download/';
      if (url.origin !== new URL(location.href).origin || url.search || url.hash || !url.pathname.startsWith(prefix)) return null;
      if (!['academic-report.html','academic-report.docx','academic-report.pdf','facts.json'].includes(url.pathname.slice(prefix.length))) return null;
      return url.pathname;
    } catch (_) {return null;}
  }
  function taskMarkup(task) {
    if (!task) return '';
    const steps = (Array.isArray(task.steps) ? task.steps : []).slice(-8).map(step => {
      const text = typeof step === 'string' ? step : step.title || step.label || step.message || STEP_LABELS[step.tool] || step.tool || '';
      const status = typeof step === 'object' ? STATUS[step.status] || '' : '';
      return text ? `<li>${escape(text)}${status ? `<small>${escape(status)}</small>` : ''}</li>` : '';
    }).join('');
    const summary = typeof task.summary === 'string' ? task.summary : task.summary?.message || task.summary?.text || '';
    const report = task.report;
    const labels = {'academic-report.html':'查看 HTML','academic-report.docx':'下载 Word','academic-report.pdf':'下载 PDF','facts.json':'下载事实包 JSON',html:'查看 HTML',docx:'下载 Word',pdf:'下载 PDF',facts:'下载事实包 JSON'};
    const links = Object.entries(report?.links || {}).map(([key, value]) => {
      const url = safeReportLink(value, report.id);
      return url && labels[key] ? `<a href="${escape(url)}" target="_blank" rel="noopener">${labels[key]}</a>` : '';
    }).join('');
    const runs = (Array.isArray(task.run_ids) ? task.run_ids : []).filter(id => typeof id === 'string' && /^[a-zA-Z0-9_-]+$/.test(id)).map((id,index) => `<button type="button" data-agent-run="${escape(id)}">查看运行 ${index + 1} 的评价</button>`).join('');
    return `<section class="medical-agent-result" aria-label="任务结果"><strong>${escape(STATUS[task.status] || '任务状态待确认')}</strong>${task.message ? `<p>${escape(task.message)}</p>` : ''}${steps ? `<details${TERMINAL.has(task.status) ? '' : ' open'}><summary>执行步骤</summary><ol>${steps}</ol></details>` : ''}${summary && summary !== task.message ? `<p>${escape(summary)}</p>` : ''}${task.question ? `<p class="medical-agent-question">${escape(task.question)}</p>` : ''}${links || runs ? `<div class="medical-agent-links">${links}${runs}</div>` : ''}</section>`;
  }
  function paint(state) {
    if (!state || state.caseId !== activeCase) return;
    const log = element('#medical-agent-messages'), task = element('#medical-agent-task');
    if (!log || !task) return;
    const scroll = element('#medical-agent-log');
    const follow = !scroll || scroll.scrollHeight - scroll.scrollTop - (scroll.clientHeight || 0) < 80;
    log.innerHTML = state.messages.map(message => `<article class="medical-agent-message ${message.role === 'user' ? 'is-user' : 'is-assistant'}"><b>${message.role === 'user' ? '你' : '任务助手'}</b><p>${escape(message.content)}</p></article>`).join('');
    task.innerHTML = taskMarkup(state.task);
    task.querySelectorAll('[data-agent-run]').forEach(button => {
      button.onclick = () => window.CaseManager?.navigate(state.caseId, button.dataset.agentRun, 'assessment');
    });
    const current = context();
    const readOnly = current?.case_id === state.caseId && current.read_only;
    element('#medical-agent-mode').textContent = modeLabel(state);
    element('#medical-agent-status').textContent = state.error || capabilityError || state.notice || (readOnly ? '当前案例或历史运行只读，不能提交新任务。' : state.submitting ? '正在保存当前参数并提交任务…' : state.task ? STATUS[state.task.status] || '正在读取任务状态…' : capabilities?.enabled ? '描述任务，完成当前案例的计算、评价与报告。' : '正在连接任务服务…');
    const history = element('#medical-agent-history');
    history.hidden = !state.messages.length && !state.task;
    history.open = !history.hidden && state.historyOpen;
    const sendButton = element('#medical-agent-send');
    sendButton.disabled = !capabilities?.enabled || isBusy(state) || Boolean(readOnly) || Boolean(state.loading) || state.sessionConflict;
    sendButton.textContent = state.submitting ? '提交中' : isBusy(state) ? '执行中' : state.pending ? '重试提交' : '发送';
    element('#medical-agent-reconnect').hidden = !state.error && !capabilityError;
    element('#medical-agent-new-session').disabled = !capabilities?.enabled || isBusy(state) || Boolean(readOnly) || Boolean(state.loading);
    if (scroll && follow) scroll.scrollTop = scroll.scrollHeight;
  }
  async function send(message) {
    const state = currentState();
    if (!state || isBusy(state) || state.sessionConflict) return;
    const text = String(message ?? state.draft).trim();
    if (!text) {state.error = '请在输入框中描述任务。';paint(state);return;}
    state.submitting = true;state.error = '';state.notice = '';state.draft = text;paint(state);
    try {
      await initialize(state);
      if (!capabilities?.enabled) return;
      if (!state.initialized) throw new Error(state.error || '会话尚未恢复，请先重新连接助手。');
      await window.CaseManager.flushDraft();
      const latest = context();
      if (activeCase !== state.caseId || window.CaseManager.current?.id !== state.caseId || latest?.case_id !== state.caseId) throw new Error('当前案例已经切换，请在新案例中重新提交。');
      if (latest.read_only) throw new Error('当前案例或历史运行只读，不能提交新任务。');
      if (state.task && !TERMINAL.has(state.task.status)) return;
      if (state.resultTarget && state.resultTarget.runId !== latest.run_id && contextKey(latest) === state.resultTarget.contextKey) {
        state.notice = '请先打开刚完成的运行，再继续评价或生成报告。';
        await window.CaseManager.navigate(state.caseId,state.resultTarget.runId,'assessment');
        return;
      }
      state.resultTarget = null;
      if (!state.sessionId) adoptSession(state, await api('/sessions', {case_id:state.caseId}));
      const payload = state.pending?.message === text ? state.pending : {
        message:text, request_id:crypto.randomUUID(), context:{run_id:latest.run_id || null, criteria:latest.criteria, config:latest.config}
      };
      if (payload !== state.pending) state.pendingContext = contextKey(latest);
      state.pending = payload;
      const response = await api('/sessions/' + encodeURIComponent(state.sessionId) + '/messages', payload);
      state.pending = null;state.draft = '';state.historyOpen = true;
      state.followTask = {id:response.task_id,contextKey:state.pendingContext};
      state.messages.push({role:'user',content:text,task_id:response.task_id});
      state.task = {id:response.task_id,status:response.status || 'queued',steps:[]};
      if (activeCase === state.caseId) element('#medical-agent-prompt').value = '';
      await poll(state, response.task_id);
    } catch (error) {
      state.error = error.message || '提交失败，请检查本机服务。';
      if ([400,403,404,422].includes(error.status)) state.pending = null;
      if (error.status === 409 && /新.*会话|版本|(?:输入|上下文|配置|草稿).*(?:变化|改变|更改|变更|失效)/.test(error.message)) {
        state.pending = null;state.sessionConflict = true;
        state.error += ' 请点击“新建会话”后重新发送，原会话和报告仍保留。';
      }
      if (state.pending && state.sessionId) {
        try {
          const session = await api('/sessions/' + encodeURIComponent(state.sessionId));
          adoptSession(state, session);
          const accepted = state.messages.find(item => item.request_id === state.pending.request_id) || state.messages.find(item => item.role === 'user' && item.content === text && item.task_id === session.active_task_id);
          if (accepted?.task_id) {
            state.followTask = {id:accepted.task_id,contextKey:state.pendingContext};
            state.pending = null;state.draft = '';
            await poll(state, accepted.task_id);
          } else state.error += ' 可点击“重试提交”；将复用同一请求编号。';
        } catch (_) {state.error += ' 请先重新连接以确认任务状态，避免重复提交。';}
      }
    } finally {state.submitting = false;paint(state);}
  }
  async function newSession() {
    const state = currentState();
    if (!state || isBusy(state) || context()?.read_only) return;
    state.submitting = true;state.error = '';state.notice = '';paint(state);
    try {
      await loadCapabilities();
      if (!capabilities?.enabled) return;
      await window.CaseManager.flushDraft();
      if (activeCase !== state.caseId || context()?.case_id !== state.caseId) throw new Error('当前案例已经切换，请在新案例中建立会话。');
      clearTimeout(state.timer);state.timer = null;
      saveSession(state,null);
      Object.assign(state,{pending:null,pendingContext:null,sessionConflict:false,task:null,messages:[],followTask:null,resultTarget:null,historyOpen:false,initialized:false});
      adoptSession(state,await api('/sessions',{case_id:state.caseId}));
      state.initialized = true;
      state.notice = '已新建会话，原会话和报告仍保留。请重新发送任务。';
    } catch (error) {state.error = error.message;}
    finally {state.submitting = false;paint(state);}
  }
  function deactivate() {
    activeCase = null;
    document.getElementById('app')?.classList.remove('medical-agent-active');
    document.getElementById('aiDock')?.classList.remove('medical-agent-dock');
  }
  function mount(view) {
    const medical = window.CaseManager?.current;
    if (!medical || medical.system !== 'medical') {deactivate();return false;}
    activeCase = medical.id;
    const state = stateFor(activeCase), dock = document.getElementById('aiDock');
    document.getElementById('app')?.classList.toggle('medical-agent-active', true);
    dock.classList.toggle('medical-agent-dock', true);
    dock.innerHTML = `<div class="medical-agent-header"><div class="medical-agent-heading"><strong>任务助手</strong><span id="medical-agent-mode"></span></div><div class="medical-agent-session-actions"><button id="medical-agent-reconnect" type="button" hidden>重新连接</button><button id="medical-agent-new-session" type="button" title="新建当前案例的会话，原会话和报告仍保留">新建会话</button></div></div><p id="medical-agent-status" role="status"></p><details id="medical-agent-history" class="medical-agent-history" hidden><summary>对话记录与执行结果</summary><div id="medical-agent-log" class="medical-agent-log" role="log" aria-label="当前案例任务对话" aria-live="polite"><div id="medical-agent-messages"></div><div id="medical-agent-task"></div></div></details><div class="prompt-box"><textarea id="medical-agent-prompt" rows="2" maxlength="4000" aria-label="任务指令" placeholder="描述任务，例如：比较3、5、8支队伍并生成学术报告">${escape(state.draft)}</textarea><div class="medical-agent-send-area"><span>Enter 发送 · Shift+Enter 换行</span><button id="medical-agent-send" type="button">发送</button></div></div>`;
    const prompt = element('#medical-agent-prompt');
    prompt.value = state.draft;
    prompt.oninput = () => {state.draft = prompt.value;};
    prompt.onkeydown = event => {if(event.key === 'Enter' && !event.shiftKey && !event.isComposing){event.preventDefault();send(prompt.value);}};
    element('#medical-agent-send').onclick = () => send(prompt.value);
    element('#medical-agent-new-session').onclick = newSession;
    element('#medical-agent-history').ontoggle = event => {state.historyOpen = event.currentTarget.open;};
    element('#medical-agent-reconnect').onclick = async () => {
      state.error = '';state.initialized = false;
      await loadCapabilities(true);await initialize(state);paint(state);
    };
    paint(state);initialize(state);
    return true;
  }
  window.MedicalAgent = {mount, deactivate, send, generateReport:() => send(REPORT_COMMAND)};
})();
