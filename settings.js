// new Function('window', 'pluginId', 'root', 'config', ...)로 실행됨
const usersEl = root.querySelector('[data-role="ag-users"]');
const st = root.querySelector('[data-role="ag-status"]');
const LEVEL = { 0: '전체이용가', 15: '15세', 18: '18세', 19: '성인망가', 20: '포르노' };

const call = async (actionId) => {
  const r = await fetch('/api/media/context-menu/book/plugins/action', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type: 'general', plugin_id: pluginId, action_id: actionId, context: {} }),
  });
  return r.json();
};

const ageOf = (v) => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(v || '')) return null;
  const b = new Date(v + 'T00:00:00'); const t = new Date();
  let a = t.getFullYear() - b.getFullYear();
  if (t.getMonth() < b.getMonth() || (t.getMonth() === b.getMonth() && t.getDate() < b.getDate())) a -= 1;
  return a;
};

(async () => {
  try {
    const d = await call('list_users');
    if (!d.success) { usersEl.textContent = d.error || '계정 목록을 불러오지 못했어요.'; return; }
    usersEl.textContent = '';
    d.users.forEach((u) => {
      const row = document.createElement('div');
      row.className = 'ag-user';
      const name = document.createElement('span');
      name.className = 'ag-name';
      name.textContent = u.username + (u.role === 'admin' ? ' (관리자 · 제외)' : '');
      const now = document.createElement('small');
      now.textContent = `지금: ${LEVEL[u.content_rating_max] || u.content_rating_max}${u.has_adult_access ? ' · 성인 보관함 켜짐' : ''}`;
      const input = document.createElement('input');
      input.type = 'date';
      input.name = `birth_${u.id}`;
      input.value = (config && config[`birth_${u.id}`]) || '';
      input.disabled = u.role === 'admin';
      const age = document.createElement('small');
      const upd = () => { const a = ageOf(input.value); age.textContent = a === null ? '' : `만 ${a}세`; };
      input.addEventListener('change', upd); upd();
      row.append(name, input, age, now);
      usersEl.appendChild(row);
    });
  } catch (e) {
    usersEl.textContent = '계정 목록을 불러오지 못했어요.';
  }
})();

root.querySelector('[data-role="ag-apply"]').addEventListener('click', async (ev) => {
  ev.target.disabled = true; st.textContent = '적용 중...';
  try { const d = await call('apply_now'); st.textContent = d.success ? d.message : (d.error || '실패'); }
  catch (e) { st.textContent = '서버 요청 중 오류가 났어요.'; }
  finally { ev.target.disabled = false; }
});
root.querySelector('[data-role="ag-undo"]').addEventListener('click', async (ev) => {
  if (!confirm('이 플러그인이 18세로 표시한 책들을 원래 등급으로 되돌릴까요?')) return;
  ev.target.disabled = true;
  try { const d = await call('undo_tags'); st.textContent = d.success ? d.message : (d.error || '실패'); }
  catch (e) { st.textContent = '서버 요청 중 오류가 났어요.'; }
  finally { ev.target.disabled = false; }
});
