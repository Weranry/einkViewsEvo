/* ================= 邮件 ================= */
var _mailDraft = null;
/* 当前子视图：settings = 配置，outbox = 发送记录（入口在侧栏二级菜单） */
var _mailView = 'settings';

/* 动态状态/类型必须有完整的键表：渲染层只把 T('键') 里出现的字面量注入 I18N，
   拼接出来的键不会出现在页面的语言包里，英文界面会掉回中文兜底。 */
var MAIL_STATUS_LABELS = {
  pending: T('mail.outbox_status_pending', '待发送'),
  sending: T('mail.outbox_status_sending', '发送中'),
  sent: T('mail.outbox_status_sent', '已发送'),
  failed: T('mail.outbox_status_failed', '失败')
};
var MAIL_KIND_LABELS = {
  reset_code: T('mail.kind_reset_code', '找回密码验证码'),
  account_list: T('mail.kind_account_list', '账号列表'),
  register_pending: T('mail.kind_register_pending', '注册待审核'),
  register_approved: T('mail.kind_register_approved', '注册审核通过'),
  quota_alert: T('mail.kind_quota_alert', '额度告警'),
  expiry_warning: T('mail.kind_expiry_warning', '到期提醒'),
  expiry_done: T('mail.kind_expiry_done', '权限到期'),
  test: T('mail.kind_test', '测试邮件')
};

function mailSw(key, on, label) {
  return '<span class="sw' + (on ? ' on' : '') + '" data-act="mail-toggle" data-key="' + key + '">' +
    '<span class="sw-track"></span><span class="sw-label">' + esc(label) + '</span></span>';
}

function mailField(label, key, value, type, hint, placeholder) {
  return '<div style="display:grid;gap:6px">' +
    '<label>' + esc(label) + '</label>' +
    '<input class="input" data-mkey="' + key + '" type="' + (type || 'text') + '"' +
    ' value="' + esc(value == null ? '' : value) + '"' +
    ' placeholder="' + esc(placeholder || '') + '"' + '>' +
    (hint ? '<span class="dim small">' + esc(hint) + '</span>' : '') + '</div>';
}

function renderMailSettings(s) {
  _mailDraft = s || {};
  var el = document.getElementById('mail-settings');
  if (!el) return;
  var sec = s.MAIL_SMTP_SECURITY || 'starttls';
  var opts = [['starttls', T('mail.security_starttls', 'STARTTLS')],
              ['ssl', T('mail.security_ssl', 'SSL')],
              ['none', T('mail.security_none', '不加密')]].map(function (p) {
    return '<option value="' + p[0] + '"' + (sec === p[0] ? ' selected' : '') + '>' + esc(p[1]) + '</option>';
  }).join('');
  var pwHint = s.MAIL_SMTP_PASSWORD_ENV
    ? T('mail.password_env', '已使用环境变量中的密码；留空表示继续使用')
    : (s.MAIL_SMTP_PASSWORD_SET ? T('mail.password_keep', '已设置，留空表示不修改') : '');
  var h = '<div class="form-stack">';
  h += '<div>' + mailSw('MAIL_ENABLE', s.MAIL_ENABLE, T('mail.enable', '启用邮件服务')) +
    '<p class="dim small" style="margin:6px 0 0">' + T('mail.enable_desc',
      '关闭后不发送任何邮件；各功能开关仍然保留。') + '</p></div>';
  h += '<div class="field-row">' +
    '<label>' + T('mail.host', 'SMTP 主机') + '</label>' +
    '<label>' + T('mail.port', '端口') + '</label>' +
    '<label>' + T('mail.security', '加密方式') + '</label></div>';
  h += '<div class="field-row">' +
    '<input class="input" data-mkey="MAIL_SMTP_HOST" value="' + esc(s.MAIL_SMTP_HOST || '') + '" placeholder="smtp.example.com">' +
    '<input class="input" data-mkey="MAIL_SMTP_PORT" type="number" value="' + esc(s.MAIL_SMTP_PORT || 587) + '">' +
    '<select class="input" data-mkey="MAIL_SMTP_SECURITY">' + opts + '</select></div>';
  h += '<div class="field-row">' +
    '<label>' + T('mail.username', 'SMTP 用户名') + '</label>' +
    '<label>' + T('mail.password', 'SMTP 密码') + '</label></div>';
  h += '<div class="field-row">' +
    '<input class="input" data-mkey="MAIL_SMTP_USERNAME" value="' + esc(s.MAIL_SMTP_USERNAME || '') + '" autocomplete="off">' +
    '<input class="input" id="mail-password" type="password" placeholder="' + esc(pwHint) + '" autocomplete="new-password"></div>';
  h += mailField(T('mail.from_address', '发件邮箱'), 'MAIL_FROM_ADDRESS',
                 s.MAIL_FROM_ADDRESS, 'email', '', 'noreply@example.com');
  h += mailField(T('mail.from_name', '发件人名称'), 'MAIL_FROM_NAME', s.MAIL_FROM_NAME, 'text');
  h += mailField(T('mail.site_url', '站点地址'), 'MAIL_SITE_URL', s.MAIL_SITE_URL, 'url',
                 T('mail.site_url_desc', '用于邮件里的登录链接；留空则邮件不含链接'), 'https://example.com');
  h += '<div class="field-row">' +
    '<label>' + T('mail.quota_thresholds', '额度告警阈值（%）') + '</label>' +
    '<label>' + T('mail.expiry_lead_days', '到期提醒提前天数') + '</label>' +
    '<label>' + T('mail.account_list_max', '账号列表最多条数') + '</label></div>';
  h += '<div class="field-row">' +
    '<input class="input" data-mkey="MAIL_QUOTA_THRESHOLDS" value="' + esc(s.MAIL_QUOTA_THRESHOLDS || '80,100') + '">' +
    '<input class="input" data-mkey="MAIL_EXPIRY_LEAD_DAYS" value="' + esc(s.MAIL_EXPIRY_LEAD_DAYS || '7,3,1') + '">' +
    '<input class="input" data-mkey="MAIL_ACCOUNT_LIST_MAX" type="number" min="1" max="200" value="' + esc(s.MAIL_ACCOUNT_LIST_MAX || 50) + '"></div>';
  h += '<p class="dim small" style="margin:0">' + T('mail.params_desc',
    '阈值与提前天数用逗号分隔，例如 80,100 与 7,3,1。') + '</p>';
  h += '<div class="test-form"><input class="input" id="mail-test-to" type="email" placeholder="' +
    esc(T('mail.test_to', '测试收件地址')) + '">' +
    '<button class="btn" data-act="mail-test">' + T('mail.test', '发送测试邮件') + '</button></div>';
  h += '</div>';
  el.innerHTML = h;
}

function renderMailFeatures(s) {
  var el = document.getElementById('mail-features');
  if (!el) return;
  var items = [
    ['MAIL_FEATURE_RESET_CODE', T('mail.feature_reset_code', '找回密码验证码')],
    ['MAIL_FEATURE_ACCOUNT_LIST', T('mail.feature_account_list', '忘记账号（发送账号列表）')],
    ['MAIL_FEATURE_REGISTER_REVIEW', T('mail.feature_register_review', '注册审核结果通知')],
    ['MAIL_FEATURE_QUOTA_ALERT', T('mail.feature_quota_alert', '额度告警')],
    ['MAIL_FEATURE_EXPIRY_ALERT', T('mail.feature_expiry_alert', '权限到期提醒')]
  ];
  var h = '<div class="form-stack">';
  items.forEach(function (it) {
    h += '<div>' + mailSw(it[0], s[it[0]], it[1]) + '</div>';
  });
  h += '</div>';
  el.innerHTML = h;
}

function renderMailOutbox(d) {
  var el = document.getElementById('mail-outbox');
  var q = document.getElementById('mail-queue');
  var counts = (d && d.counts) || {};
  if (q) q.textContent = T('mail.queue', '待发 {pending} / 失败 {failed}', {
    pending: counts.pending || 0, failed: counts.failed || 0
  });
  if (!el) return;
  var items = (d && d.items) || [];
  if (!items.length) {
    el.innerHTML = '<div class="empty">' + T('mail.outbox_empty', '暂无发送记录') + '</div>';
    return;
  }
  var h = '<table><thead><tr>' +
    '<th>' + T('mail.col_time', '时间') + '</th>' +
    '<th>' + T('mail.col_to', '收件人') + '</th>' +
    '<th>' + T('mail.col_subject', '主题') + '</th>' +
    '<th>' + T('mail.col_kind', '类型') + '</th>' +
    '<th>' + T('mail.col_status', '状态') + '</th>' +
    '<th class="num">' + T('mail.col_attempts', '尝试') + '</th>' +
    '<th>' + T('mail.col_error', '错误') + '</th>' +
    '<th class="col-act">' + T('core.col_action', '操作') + '</th>' +
    '</tr></thead><tbody>';
  items.forEach(function (m) {
    var status = MAIL_STATUS_LABELS[m.status] || m.status;
    var kind = MAIL_KIND_LABELS[m.kind] || m.kind || '-';
    h += '<tr>' +
      '<td class="mono">' + fmtDT(m.created_at) + '</td>' +
      '<td class="mono ellip" title="' + esc(m.to_email) + '">' + esc(m.to_email) + '</td>' +
      '<td class="ellip" title="' + esc(m.subject) + '">' + esc(m.subject) + '</td>' +
      '<td>' + esc(kind) + '</td>' +
      '<td>' + esc(status) + '</td>' +
      '<td class="mono num">' + (m.attempts || 0) + '</td>' +
      '<td class="ellip small dim" title="' + esc(m.last_error || '') + '">' + esc(m.last_error || '') + '</td>' +
      '<td class="col-act">' +
        (m.status === 'failed' && !m.sensitive
          ? '<button class="btn btn-sm" data-act="mail-retry" data-id="' + m.id + '">' + T('mail.retry', '重试') + '</button>'
          : '') +
      '</td></tr>';
  });
  el.innerHTML = h + '</tbody></table>';
}

function switchMailSubTab(v) {
  _mailView = v === 'outbox' ? 'outbox' : 'settings';
  /* 页内切换与侧栏入口共用同一份子视图状态，侧栏二级项要同步点亮 */
  _activeSub = _mailView;
  document.querySelectorAll('.snav-sub .tab').forEach(function (t) {
    if (t.dataset.page === 'mail') t.classList.toggle('on', t.dataset.sub === _mailView);
  });
  var st = document.getElementById('mail-view-settings');
  var ob = document.getElementById('mail-view-outbox');
  if (st) st.style.display = _mailView === 'settings' ? '' : 'none';
  if (ob) ob.style.display = _mailView === 'outbox' ? '' : 'none';
  paintCrumbs('mail');
  refreshMail();
}

function refreshMail() {
  if (_mailView === 'outbox') refreshMailOutbox();
  else refreshMailSettings();
}

function refreshMailSettings() {
  var status = document.getElementById('mail-status');
  if (status) status.textContent = T('msg.loading', '加载中...');
  R.get('/admin/api/mail/settings').then(function (s) {
    s = s || {};
    if (s.success === false) {
      if (status) status.textContent = s.message || T('msg.load_failed', '加载失败');
      return;
    }
    renderMailSettings(s.settings || {});
    renderMailFeatures(s.settings || {});
    if (status) status.textContent = '';
  }).catch(function () {
    if (status) status.textContent = T('msg.load_failed', '加载失败');
  });
}

function refreshMailOutbox() {
  var q = document.getElementById('mail-queue');
  if (q) q.textContent = T('msg.loading', '加载中...');
  R.get('/admin/api/mail/outbox?limit=50').then(function (o) {
    renderMailOutbox(o || {});
  }).catch(function () {
    renderMailOutbox({});
  });
}

function mailSaveSettings(silent) {
  if (!_mailDraft) return;
  var payload = {};
  Object.keys(_mailDraft).forEach(function (k) {
    if (k.indexOf('MAIL_') === 0) payload[k] = _mailDraft[k];
  });
  document.querySelectorAll('#page-mail [data-mkey]').forEach(function (el) {
    payload[el.getAttribute('data-mkey')] = el.value;
  });
  var pw = document.getElementById('mail-password');
  if (pw && pw.value.trim()) payload.MAIL_SMTP_PASSWORD = pw.value.trim();
  R.post('/admin/api/mail/settings', payload).then(function (d) {
    if (!d || d.success === false) {
      toast((d && d.message) || T('mail.save_failed', '保存失败'), 'error');
      return;
    }
    _mailDraft = d.settings || _mailDraft;
    if (pw) pw.value = '';
    if (!silent) toast(d.message || T('mail.save_ok', '邮件设置已保存'), 'success');
  }).catch(function () {
    toast(T('mail.save_failed', '保存失败'), 'error');
  });
}

function mailTest() {
  var input = document.getElementById('mail-test-to');
  R.post('/admin/api/mail/test', {to: input ? input.value.trim() : ''}).then(function (d) {
    if (!d || d.success === false) {
      toast((d && d.message) ||
        T('mail.test_failed', '测试邮件发送失败：{error}', {error: T('msg.network_error', '网络错误')}), 'error');
      return;
    }
    toast(d.message || T('mail.test_ok', '测试邮件发送成功'), 'success');
  }).catch(function () {
    toast(T('mail.test_failed', '测试邮件发送失败：{error}', {error: T('msg.network_error', '网络错误')}), 'error');
  });
}

function mailRetry(id) {
  R.post('/admin/api/mail/outbox/' + encodeURIComponent(id) + '/retry').then(function (d) {
    if (!d || d.success === false) {
      toast((d && d.message) || T('mail.retry_failed', '重试失败'), 'error');
      return;
    }
    toast(d.message || T('mail.retried', '已加入重试队列'), 'success');
    refreshMail();
  });
}

document.addEventListener('click', function (e) {
  var el = e.target.closest ? e.target.closest('[data-act]') : null;
  if (!el) return;
  var act = el.getAttribute('data-act');
  if (act === 'mail-refresh') {
    refreshMail();
  } else if (act === 'mail-save') {
    mailSaveSettings(false);
  } else if (act === 'mail-toggle') {
    var on = !el.classList.contains('on');
    el.classList.toggle('on', on);
    if (_mailDraft) _mailDraft[el.getAttribute('data-key')] = on;
    mailSaveSettings(true);
  } else if (act === 'mail-test') {
    mailTest();
  } else if (act === 'mail-retry') {
    mailRetry(el.getAttribute('data-id'));
  }
});
