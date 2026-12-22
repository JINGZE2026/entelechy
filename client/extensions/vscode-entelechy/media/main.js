// Entelechy 聊天面板前端脚本（Webview 内运行，W13c）。
/* global acquireVsCodeApi */
(function () {
  const vscode = acquireVsCodeApi();
  const messagesEl = document.getElementById('messages');
  const inputEl = document.getElementById('input');
  const sendBtn = document.getElementById('send');
  const abortBtn = document.getElementById('abort');
  const cancelBtn = document.getElementById('cancel');
  const connEl = document.getElementById('conn');
  const retryBtn = document.getElementById('retry');

  let running = false;
  let currentRunId = null;
  let waitingApproval = false;
  const cards = new Map();
  const pendingApprovals = new Map();

  function addMessage(kind, text) {
    const el = document.createElement('div');
    el.className = 'msg ' + kind;
    const body = document.createElement('div');
    body.className = 'body';
    body.textContent = text;
    el.appendChild(body);
    messagesEl.appendChild(el);
    messagesEl.scrollTop = messagesEl.scrollHeight;
    return el;
  }

  function updateButtons() {
    sendBtn.classList.toggle('hidden', running);
    abortBtn.classList.toggle('hidden', !running);
    const showCancel = running || waitingApproval || pendingApprovals.size > 0;
    cancelBtn.classList.toggle('hidden', !showCancel);
    inputEl.disabled = running;
  }

  function setRunning(v) {
    running = v;
    updateButtons();
  }

  function setStatus(connected, label) {
    connEl.className = 'dot ' + (connected ? 'ok' : 'bad');
    connEl.title = label || '';
  }

  function approvalKey(a) {
    return String(a.request_id || '');
  }

  function renderApproval(approval) {
    const id = approvalKey(approval);
    if (!id || cards.has(id)) {
      return;
    }
    pendingApprovals.set(id, approval);
    waitingApproval = true;
    const card = document.createElement('div');
    card.className = 'msg approval';
    card.dataset.requestId = id;
    const body = document.createElement('div');
    body.className = 'body';

    const title = document.createElement('div');
    title.className = 'approval-title';
    title.textContent = '需要授权：' + (approval.tool || '工具');
    body.appendChild(title);

    if (approval.task) {
      const task = document.createElement('div');
      task.className = 'approval-task';
      task.textContent = '任务：' + approval.task;
      body.appendChild(task);
    }

    const argsPre = document.createElement('pre');
    argsPre.className = 'approval-args';
    try {
      argsPre.textContent = JSON.stringify(approval.arguments || {}, null, 2).slice(0, 1200);
    } catch {
      argsPre.textContent = String(approval.arguments || '');
    }
    body.appendChild(argsPre);

    const actions = document.createElement('div');
    actions.className = 'approval-actions';
    const resultEl = document.createElement('span');
    resultEl.className = 'approval-result';

    function resolveButtons(label) {
      resultEl.textContent = label;
      for (const btn of actions.querySelectorAll('button')) {
        btn.disabled = true;
      }
    }

    const allowBtn = document.createElement('button');
    allowBtn.textContent = '允许一次';
    allowBtn.className = 'approve';
    allowBtn.onclick = () => {
      resolveButtons('提交中…');
      vscode.postMessage({ type: 'approvalDecision', requestId: id, decision: 'allowed_once', approval });
    };
    actions.appendChild(allowBtn);

    const denyBtn = document.createElement('button');
    denyBtn.textContent = '拒绝';
    denyBtn.className = 'deny';
    denyBtn.onclick = () => {
      resolveButtons('提交中…');
      vscode.postMessage({ type: 'approvalDecision', requestId: id, decision: 'denied', approval });
    };
    actions.appendChild(denyBtn);

    const diffBtn = document.createElement('button');
    diffBtn.textContent = '查看 Diff';
    diffBtn.className = 'diff';
    diffBtn.onclick = () => {
      vscode.postMessage({ type: 'previewDiff', approval });
    };
    actions.appendChild(diffBtn);
    actions.appendChild(resultEl);
    body.appendChild(actions);
    card.appendChild(body);
    messagesEl.appendChild(card);
    messagesEl.scrollTop = messagesEl.scrollHeight;
    cards.set(id, { card, resultEl });
    updateButtons();
  }

  function applyApprovalResult(msg) {
    const id = String(msg.requestId || '');
    const entry = cards.get(id);
    if (entry) {
      entry.resultEl.textContent = msg.label || msg.state || '已处理';
      entry.card.classList.add('resolved');
      entry.card.classList.add('result-' + (msg.state || 'needs_review'));
    } else {
      addMessage('meta', '[审批] ' + (msg.label || msg.state || '已处理'));
    }
    pendingApprovals.delete(id);
    if (pendingApprovals.size === 0) {
      waitingApproval = false;
    }
    updateButtons();
  }

  const STATUS_LABEL = {
    running: '运行中',
    waiting_approval: '等待审批',
    paused: '已暂停',
    paused_budget: '预算已暂停',
    budget_exceeded: '预算已暂停',
    cancelled: '已取消',
    succeeded: '已完成',
    failed: '失败',
    unknown: '有工具结果需核查',
    authorization: '等待授权',
  };

  window.addEventListener('message', (ev) => {
    const msg = ev.data;
    switch (msg.type) {
      case 'user':
        addMessage('user', msg.text);
        break;
      case 'assistant': {
        // 流式更新：复用最后一条 assistant 消息
        const last = messagesEl.lastElementChild;
        if (last && last.classList.contains('assistant') && running) {
          last.querySelector('.body').textContent = msg.text;
        } else {
          addMessage('assistant', msg.text);
        }
        messagesEl.scrollTop = messagesEl.scrollHeight;
        break;
      }
      case 'tool':
        addMessage('tool', '[工具调用] ' + msg.text);
        break;
      case 'meta':
        addMessage('meta', msg.text);
        break;
      case 'error':
        addMessage('error', msg.text);
        break;
      case 'status':
        setStatus(
          msg.connected,
          (msg.connected ? '在线' : '离线') + ' · ' + msg.serverUrl + (msg.version ? ' · ' + msg.version : '') + (msg.error ? ' · ' + msg.error : ''),
        );
        if (msg.needsSetup) {
          addMessage('meta', '[提示] 后端未配置 LLM Key，任务可能失败（可在桌面端设置中配置）');
        }
        break;
      case 'approval':
        renderApproval(msg.approval || {});
        break;
      case 'approvals':
        for (const item of msg.approvals || []) {
          renderApproval(item);
        }
        break;
      case 'approvalResult':
        applyApprovalResult(msg);
        break;
      case 'run':
        if (msg.runId) {
          currentRunId = msg.runId;
        }
        updateButtons();
        break;
      case 'runStatus': {
        const status = String(msg.status || '');
        const label = STATUS_LABEL[status] || status;
        addMessage('meta', '[状态] ' + label + (msg.detail ? ' · ' + msg.detail : ''));
        if (status === 'succeeded' || status === 'cancelled' || status === 'failed' || status === 'budget_exceeded') {
          waitingApproval = false;
          currentRunId = status === 'cancelled' || status === 'succeeded' || status === 'failed' ? null : currentRunId;
        }
        updateButtons();
        break;
      }
      case 'running':
        setRunning(true);
        break;
      case 'idle':
        setRunning(false);
        updateButtons();
        break;
      case 'aborted':
        if (msg.reason === 'cancelled') {
          addMessage('meta', '[已取消] 任务已取消');
        } else {
          addMessage('meta', '[已断开输出] 任务仍在后台运行；可在「取消任务」中显式取消，或稍后审批/继续');
        }
        setRunning(false);
        updateButtons();
        break;
    }
  });

  function send() {
    const text = inputEl.value.trim();
    if (!text || running) {
      return;
    }
    inputEl.value = '';
    vscode.postMessage({ type: 'send', text });
  }

  sendBtn.addEventListener('click', send);
  retryBtn.addEventListener('click', () => vscode.postMessage({ type: 'retryConnection' }));
  abortBtn.addEventListener('click', () => vscode.postMessage({ type: 'abort' }));
  cancelBtn.addEventListener('click', () => {
    vscode.postMessage({ type: 'cancel', runId: currentRunId });
  });
  inputEl.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  });

  // 打开时通知扩展刷新连接状态与待审批任务
  vscode.postMessage({ type: 'retryConnection' });
})();
