import {awaitCompute, request} from '../api.js';
import {el, display} from '../dom.js';
import {status, titleBlock} from '../widgets.js';

export const key = 'meter_calibration';
export const title = '色差仪换算校准与试色验收';

const batchColumns = [
  ['code', '批次号'], ['seq', '提交序号'], ['state', '状态'],
  ['chip_count', '色片数'], ['max_fold_error', '留出最大 ΔE76'],
  ['activated_at', '启用时间'], ['submitted_by', '提交人'],
];
const trialColumns = [
  ['code', '回执'], ['instrument', '仪器'], ['batch', '换算版本'],
  ['stage', '阶段'], ['delta_e', 'ΔE76'], ['verdict', '结论'],
];

function table(rows, columns) {
  if (!rows.length) return status('暂无记录。');
  return el('div', {class: 'scroll'}, el('table', {},
    el('thead', {}, el('tr', {}, columns.map(([, label]) => el('th', {scope: 'col'}, label)))),
    el('tbody', {}, rows.map(row => el('tr', {},
      columns.map(([name]) => el('td', {}, display(row[name]))))))));
}

function form(titleText, helpText, fields, onSubmit, roles, role) {
  if (!roles.includes(role)) return null;
  const notice = status('');
  const button = el('button', {type: 'submit'}, titleText);
  const formEl = el('form', {class: 'action'},
    el('h3', {}, titleText), el('p', {}, helpText),
    el('div', {class: 'fields'}, fields.map(field => el('label', {},
      el('span', {}, field.label), field.kind === 'textarea'
        ? el('textarea', {name: field.name}, field.initial ?? '')
        : el('input', {name: field.name, type: field.kind === 'float' ? 'number' : 'text',
          step: 'any', value: field.initial ?? ''})))),
    button, notice);
  formEl.addEventListener('submit', async event => {
    event.preventDefault();
    button.disabled = true;
    notice.className = 'status';
    try {
      await onSubmit(new FormData(formEl), notice);
    } catch (error) {
      notice.textContent = error.message;
      notice.classList.add('error');
    } finally {
      button.disabled = false;
    }
  });
  return formEl;
}

const sampleChips = JSON.stringify([
  {chip: 'C1', old_l: 53.0, old_a: -10.8, old_b: 5.45, new_l: 50, new_a: -10, new_b: 5},
  {chip: 'C2', old_l: 57.1, old_a: -12.9, old_b: 6.5, new_l: 54, new_a: -12, new_b: 6},
], null, 2);

export async function render(root, role) {
  const ledger = el('section', {class: 'ledger', 'aria-label': '校准批次与试色回执'});
  const refresh = async () => {
    const [batches, trials] = await Promise.all([
      request('/meter_calibration/batches'),
      request('/meter_calibration/trials'),
    ]);
    ledger.replaceChildren(
      el('h2', {}, '校准批次'), table(batches, batchColumns),
      el('h2', {style: 'margin-top:1.2rem'}, '试色回执验收'), table(trials, trialColumns));
  };

  const submitForm = form('提交校准批次（排队拟合）',
    '两台仪器同批对照色片配对读数；轮流留出整块检验，任一色片 ΔE76 超 0.5 则裁决淘汰。',
    [{name: 'code', label: '批次号', kind: 'text', initial: 'CAL-QA'},
     {name: 'chips', label: '色片读数 JSON（含 chip 与 old/new 的 L,a,b）',
      kind: 'textarea', initial: sampleChips}],
    async (data, notice) => {
      const payload = {
        code: data.get('code'),
        chips: JSON.parse(data.get('chips')),
      };
      const queued = await request('/meter_calibration/submit', payload);
      const result = await awaitCompute(queued.token, current => {
        notice.textContent = '任务 ' + queued.token + ' · ' + current.status;
      });
      if (result.status === 'rejected') throw new Error(result.detail);
      const r = result.result;
      notice.textContent = `留出检验最大 ΔE76=${r.max_fold_error}，阈值 0.5：` +
        (r.passed ? '通过，可送启用' : '超差，启用将淘汰');
      notice.classList.add('ok');
      latestToken.value = queued.token;
      await refresh();
    }, ['operator', 'reviewer'], role);

  const latestToken = el('input', {name: 'token', type: 'text'});
  const activateForm = form('启用校准批次',
    '先送审晚算完的批次不能顶掉已启用的新批；超差批次直接淘汰。',
    [{name: 'code', label: '批次号', kind: 'text', initial: 'CAL-QA'},
     {name: 'token', label: '拟合凭证', kind: 'text'}],
    async (data, notice) => {
      const out = await request('/meter_calibration/activate',
        Object.fromEntries(data.entries()));
      notice.textContent = '批次 ' + out.code + ' 裁决：' + out.state;
      notice.classList.add('ok');
      await refresh();
    }, ['reviewer'], role);
  if (activateForm) activateForm.querySelector('[name=token]').replaceWith(latestToken);

  const trialForm = form('试色首测验收',
    '旧仪按自身读数对目标验收；新仪按当时启用版本换算，无启用版本即拒收。',
    [{name: 'receipt', label: '回执编号', kind: 'text', initial: 'RCP-QA1'},
     {name: 'instrument', label: '仪器（旧仪/新仪）', kind: 'text', initial: '新仪'},
     {name: 'read_l', label: '实测 L*', kind: 'float', initial: 55},
     {name: 'read_a', label: '实测 a*', kind: 'float', initial: -7},
     {name: 'read_b', label: '实测 b*', kind: 'float', initial: 7},
     {name: 'target_l', label: '目标 L*', kind: 'float', initial: 58.15},
     {name: 'target_a', label: '目标 a*', kind: 'float', initial: -7.65},
     {name: 'target_b', label: '目标 b*', kind: 'float', initial: 7.55}],
    async (data, notice) => {
      const payload = Object.fromEntries(data.entries());
      for (const keyName of ['read_l', 'read_a', 'read_b', 'target_l', 'target_a', 'target_b']) {
        payload[keyName] = Number(payload[keyName]);
      }
      const out = await request('/meter_calibration/first-trial', payload);
      notice.textContent = `回执 ${out.code} · ${out.verdict} · ΔE76=${out.delta_e}` +
        (out.batch ? ` · 版本 ${out.batch}` : ' · 无换算版本');
      notice.classList.add(out.verdict === '不合格' || out.verdict === '拒收' ? 'error' : 'ok');
      await refresh();
    }, ['operator', 'reviewer'], role);

  const resampleForm = form('复样（沿用首测版本）',
    '复样固化首测时的校准版本，不随当前启用版切换；同一回执仅可复样一次。',
    [{name: 'receipt', label: '回执编号', kind: 'text', initial: 'RCP-QA1'},
     {name: 'read_l', label: '复测 L*', kind: 'float', initial: 55.57},
     {name: 'read_a', label: '复测 a*', kind: 'float', initial: -7},
     {name: 'read_b', label: '复测 b*', kind: 'float', initial: 7}],
    async (data, notice) => {
      const payload = Object.fromEntries(data.entries());
      for (const keyName of ['read_l', 'read_a', 'read_b']) payload[keyName] = Number(payload[keyName]);
      const out = await request('/meter_calibration/resample', payload);
      notice.textContent = `回执 ${out.code} · ${out.stage} · ${out.verdict} · ΔE76=${out.delta_e}`;
      notice.classList.add('ok');
      await refresh();
    }, ['reviewer'], role);

  const benchNotice = status('');
  const benchForm = form('工作台凭回执查询',
    '查原读数、换算值与验收结论，以及所依据的校准版本。',
    [{name: 'receipt', label: '回执编号', kind: 'text', initial: 'RCP-QA1'}],
    async (data, notice) => {
      const out = await request('/meter_calibration/workbench/' + encodeURIComponent(data.get('receipt')));
      const t = out.trial;
      notice.innerHTML = '';
      notice.append(
        el('div', {}, `原读数 Lab：(${t.raw_l}, ${t.raw_a}, ${t.raw_b})`),
        el('div', {}, t.converted_l === null ? '换算值：无（拒收）'
          : `换算 Lab：(${t.converted_l}, ${t.converted_a}, ${t.converted_b})`),
        el('div', {}, `验收结论：${t.verdict} · ΔE76=${t.delta_e} · 版本：${t.batch ?? '无'}`),
        el('div', {}, out.batch ? `批次状态：${out.batch.state} · 留出最大 ΔE76=${out.batch.max_fold_error}` : ''));
      notice.classList.add('ok');
    }, ['operator', 'reviewer', 'viewer'], role);

  const actions = el('section', {class: 'actions'},
    [submitForm, activateForm, trialForm, resampleForm, benchForm].filter(Boolean));
  root.replaceChildren(titleBlock('色差仪换算校准', title,
      '拟合新仪到旧仪的 Lab 仿射换算，轮流留出整块检验；按启用版本换算验收试色回执，复样沿用首测版本。'),
    el('div', {class: 'work flip'}, ledger, actions));
  await refresh().catch(error => ledger.replaceChildren(status(error.message, 'error')));
}
