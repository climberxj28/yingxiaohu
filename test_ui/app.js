/* ==========================================================================
   影小护 · 轻手绘低饱和水彩风交互脚本
   ========================================================================== */

const ORGANS = [
  { key: 'thyroid',         label: '甲状腺', img: './organs/trachea.png',         zIndex: 8, color: '#8ea9ba', bg: '#edf3f7', center: [44, 33], hitbox: { left: '38%', top: '27%', width: '13%', height: '12%' } },
  { key: 'lung',            label: '肺部',   img: './organs/lung.png',            zIndex: 4, color: '#e88e7e', bg: '#fdeee9', center: [49, 49], hitbox: { left: '30%', top: '39%', width: '38%', height: '20%' } },
  { key: 'heart',           label: '心脏',   img: './organs/heart.png',           zIndex: 7, color: '#df7869', bg: '#fce9e5', center: [47, 46], hitbox: { left: '39%', top: '38%', width: '16%', height: '16%' } },
  { key: 'breast',          label: '乳腺',   img: null,                           zIndex: 6, color: '#e5a49b', bg: '#fdf0ee', center: [62, 50], hitbox: { left: '55%', top: '45%', width: '15%', height: '9%'  } },
  { key: 'liver',           label: '肝脏',   img: './organs/liver.png',           zIndex: 6, color: '#dc996d', bg: '#f9efe7', center: [43, 62], hitbox: { left: '31%', top: '56%', width: '25%', height: '12%' } },
  { key: 'stomach',         label: '胃部',   img: './organs/stomach.png',         zIndex: 5, color: '#e7c67e', bg: '#fbf4e2', center: [53, 62], hitbox: { left: '44%', top: '54%', width: '19%', height: '15%' } },
  { key: 'kidney',          label: '肾脏',   img: './organs/kidney.png',          zIndex: 2, color: '#c48d85', bg: '#f7ecea', center: [48, 65], hitbox: { left: '33%', top: '60%', width: '31%', height: '10%' } },
  { key: 'large_intestine', label: '大肠',   img: './organs/large_intestine.png', zIndex: 3, color: '#cf9b89', bg: '#f8efe9', center: [48, 78], hitbox: { left: '31%', top: '66%', width: '34%', height: '24%' } },
  { key: 'small_intestine', label: '小肠',   img: './organs/small_intestine.png', zIndex: 4, color: '#dfb49a', bg: '#faf2ec', center: [48, 78], hitbox: { left: '36%', top: '71%', width: '23%', height: '15%' } },
  { key: 'bladder',         label: '膀胱',   img: './organs/bladder.png',         zIndex: 5, color: '#d7b084', bg: '#f9f2e8', center: [48, 90], hitbox: { left: '42%', top: '86%', width: '11%', height: '8%'  } },
];

// 手绘风格极简小图标（每个器官类别一枚柔和线条 SVG）
function getOrganDoodleSvg(key, strokeColor) {
  switch (key) {
    case 'lung':
      return `<svg viewBox="0 0 24 24" fill="none" stroke="${strokeColor}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 4v7M12 8c-3 0-6 2.5-6.5 7.5C5.2 18.5 7 19.5 9 19c1.2-.3 2-1.5 2-3V10"/>
        <path d="M12 8c3 0 6 2.5 6.5 7.5.3 3-1.5 4-3.5 3.5-1.2-.3-2-1.5-2-3V10"/>
      </svg>`;
    case 'heart':
      return `<svg viewBox="0 0 24 24" fill="none" stroke="${strokeColor}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 20C7 16.2 4.5 13 5.5 9.5 6.3 6.8 9.2 6.5 12 9.2c2.8-2.7 5.7-2.4 6.5.3 1 3.5-1.5 6.7-6.5 10.5Z"/>
      </svg>`;
    case 'liver':
      return `<svg viewBox="0 0 24 24" fill="none" stroke="${strokeColor}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
        <path d="M4.5 15.5C4.5 10.5 9 7.5 16 8c2.2.2 3.5 1.5 3 3.5-.8 3-4.5 4.2-8.5 4.8-2.5.4-6 1.5-6-.8Z"/>
      </svg>`;
    case 'stomach':
      return `<svg viewBox="0 0 24 24" fill="none" stroke="${strokeColor}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
        <path d="M10 5c0 3 4 3 6 5.5 2 2.5 1 7-2.5 8-3 .8-5.5-.5-6.5 1.5"/>
      </svg>`;
    default:
      return `<svg viewBox="0 0 24 24" fill="none" stroke="${strokeColor}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 19c4.5-2.5 6.5-6.5 5.5-11.5-4.5 1-8.5 3.5-9.5 8 1.5 2 2.8 2.8 4 3.5Z"/>
        <path d="M12 19c.2-3 1.5-5.5 4-8"/>
      </svg>`;
  }
}

const MEMBERS = [
  {
    id: 'mom',
    theme: 'patient',
    roleTag: '患者',
    roleBg: '#e9f3ec',
    roleColor: '#547e65',
    navLabel: '妈妈 · 林女士',
    eyebrow: 'Patient View · 柔绿主色（黄/粉点缀）',
    ribbonLabel: '患者安心提醒',
    underlineColor: '#6f9c82',
    shortDate: '12.18',
    nextVisit: '2026.12.18',
    noteHtml:
      '右上肺 <span class="pastel-mark">6mm 磨玻璃结节</span> 安排在 12 月中旬薄层 CT 复查，同院对照 4 月旧片更安心；甲状腺结节较去年平稳，继续半年随访。',
    checklist: [
      { id: 'c1', text: '带好 4 月胸部 CT 电子胶片', done: true },
      { id: 'c2', text: '提前预约呼吸科复诊号', done: false },
    ],
    reports: [
      {
        id: 'r1',
        organ: 'lung',
        date: '2026.10.14 · 中山附一',
        title: '胸部低剂量螺旋 CT 平扫',
        risk: 'high',
        riskLabel: '建议复查',
        summary: '右肺上叶见约 6.0mm 纯磨玻璃影（pGGN），边界尚清，建议 2-3 个月后同院薄层靶扫描对照。',
        doctorNote: '6mm 左右的纯磨玻璃影多数变化很慢，不必过度焦虑；核心是「同一家医院、同样薄层 CT」对比大小与密度。',
        done: false,
      },
      {
        id: 'r2',
        organ: 'thyroid',
        date: '2026.08.22 · 省中医院',
        title: '甲状腺及颈部淋巴结彩超',
        risk: 'moderate',
        riskLabel: '定期随访',
        summary: '右侧叶低回声结节（TI-RADS 3 类，4.2×3.1mm），形态规则，未见明显异常血流。',
        doctorNote: 'TI-RADS 3 类良性概率超过 95%，规律作息、放松心情，每 6-12 个月复查彩超即可。',
        done: true,
      },
      {
        id: 'r3',
        organ: 'liver',
        date: '2026.06.05 · 体检中心',
        title: '上腹部超声（肝胆胰脾）',
        risk: 'low',
        riskLabel: '安心平稳',
        summary: '肝右叶 7mm 单纯小囊肿，轻度脂肪肝倾向，胆囊及脾脏未见明显异常。',
        doctorNote: '小肝囊肿不需要吃药，晚餐清淡些、饭后散步 20 分钟对轻度脂肪肝非常友好。',
        done: true,
      },
    ],
  },
  {
    id: 'dad',
    theme: 'family',
    roleTag: '子女',
    roleBg: '#fbf3df',
    roleColor: '#a67b2e',
    navLabel: '爸爸 · 陈先生',
    eyebrow: 'Family Care View · 柔黄主色（绿/粉点缀）',
    ribbonLabel: '子女陪诊清单',
    underlineColor: '#deb55c',
    shortDate: '01.10',
    nextVisit: '2027.01.10',
    noteHtml:
      '年度体检提示 <span class="pastel-mark">中度脂肪肝伴转氨酶轻度偏高</span>，元旦后空腹复查一次肝功，这段时间少饮酒、每周三次快走。',
    checklist: [
      { id: 'd1', text: '复查前三天清淡饮食不饮酒', done: false },
      { id: 'd2', text: '空腹 8 小时抽血查肝功', done: false },
    ],
    reports: [
      {
        id: 'r4',
        organ: 'liver',
        date: '2026.10.03 · 市一医院',
        title: '腹部彩超 + 肝功能生化',
        risk: 'moderate',
        riskLabel: '定期随访',
        summary: '中度脂肪肝表现，谷丙转氨酶 ALT 54 U/L（轻度升高），建议控糖减重 3 个月后复查。',
        doctorNote: '属于完全可逆的轻度超标，把夜宵和甜饮停掉，配合快走，3 个月通常能明显回落。',
        done: false,
      },
      {
        id: 'r5',
        organ: 'kidney',
        date: '2026.10.03 · 市一医院',
        title: '泌尿系超声检查',
        risk: 'low',
        riskLabel: '安心平稳',
        summary: '左肾下盏 3mm 小结石可能，双肾无积水，膀胱充盈良好。',
        doctorNote: '3mm 很小，每天多喝温水到 2000ml，适当活动很有机会自然排出。',
        done: true,
      },
      {
        id: 'r6',
        organ: 'stomach',
        date: '2026.04.11 · 中山附一',
        title: '无痛胃镜检查报告',
        risk: 'low',
        riskLabel: '安心平稳',
        summary: '慢性浅表性胃炎（胃窦部轻度充血），幽门螺杆菌阴性。',
        doctorNote: '没有幽门螺杆菌感染，三餐规律、少吃过烫食物就能养得很好。',
        done: true,
      },
    ],
  },
  {
    id: 'self',
    theme: 'nurse',
    roleTag: '护士',
    roleBg: '#fdeeea',
    roleColor: '#be675e',
    navLabel: '自己 · 小陈',
    eyebrow: 'Nurse View · 柔粉主色（黄/绿点缀）',
    ribbonLabel: '护士随访核对',
    underlineColor: '#e49084',
    shortDate: '09.01',
    nextVisit: '2027.09.01',
    noteHtml:
      '今年各项核心体检均在 <span class="pastel-mark">安心平稳区间</span>，保持每年一次常规体检与充足睡眠就很好。',
    checklist: [
      { id: 's1', text: '2026 年度体检报告已核对归档', done: true },
    ],
    reports: [
      {
        id: 'r7',
        organ: 'lung',
        date: '2026.09.12 · 体检中心',
        title: '常规胸部正位片',
        risk: 'low',
        riskLabel: '安心平稳',
        summary: '双肺纹理清晰，肺野未见明显实质性病变，心影大小形态正常。',
        doctorNote: '一切正常，继续保持每周运动习惯。',
        done: true,
      },
      {
        id: 'r8',
        organ: 'stomach',
        date: '2026.09.12 · 体检中心',
        title: '碳-13 呼气试验',
        risk: 'low',
        riskLabel: '安心平稳',
        summary: 'DOB 值 1.2（正常参考 < 4.0），幽门螺杆菌阴性。',
        doctorNote: '胃部环境健康，外食继续保持使用公筷的好习惯。',
        done: false,
      },
    ],
  },
];

// ==================== 状态 ====================
const state = {
  memberId: 'mom',
  selectedOrgan: 'all',
  hoveredOrgan: null,
  riskFilter: 'all',
  expandedIds: new Set(['r1']),
};

// ==================== DOM ====================
const elMemberNav = document.getElementById('member-nav');
const elTopVisitDate = document.getElementById('topbar-visit-date');
const elEyebrow = document.getElementById('member-eyebrow');
const elTotalCount = document.getElementById('total-count');
const elResetOrgan = document.getElementById('btn-reset-organ');
const elOrganDir = document.getElementById('organ-directory');
const elOrganLayers = document.getElementById('organ-layers');
const elOrganHotspots = document.getElementById('organ-hotspots');
const elOrganHalo = document.getElementById('organ-halo');
const elCalloutCurve = document.getElementById('callout-curve');
const elCalloutDot = document.getElementById('callout-dot');
const elStageCaption = document.getElementById('stage-caption');
const elReminderRibbonLabel = document.getElementById('reminder-ribbon-label');
const elCardNextDate = document.getElementById('card-next-date');
const elReminderText = document.getElementById('reminder-text');
const elMiniChecklist = document.getElementById('mini-checklist');
const elReportsScript = document.getElementById('reports-script');
const elReportsHeading = document.getElementById('reports-heading');
const elReportList = document.getElementById('report-list');
const elToast = document.getElementById('toast-pill');

function getMember() {
  return MEMBERS.find(m => m.id === state.memberId) || MEMBERS[0];
}

function getOrgan(key) {
  return ORGANS.find(o => o.key === key);
}

let toastTimer = null;
function showToast(msg) {
  elToast.textContent = msg;
  elToast.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => elToast.classList.remove('show'), 2000);
}

// ==================== 渲染 ====================
function renderMemberNav() {
  const current = getMember();
  document.body.dataset.theme = current.theme;

  elMemberNav.innerHTML = MEMBERS.map(m => `
    <button type="button" class="member-link ${m.id === state.memberId ? 'active' : ''}" data-member="${m.id}">
      <span>${m.navLabel}</span>
      <span class="member-role-badge" style="background:${m.roleBg};color:${m.roleColor}">${m.roleTag}</span>
      <svg class="member-link-underline" viewBox="0 0 110 10" preserveAspectRatio="none" fill="none" aria-hidden="true">
        <path d="M2 7 Q 28 2, 55 6 T 108 4" stroke="${m.underlineColor}" stroke-width="2.4" stroke-linecap="round" />
      </svg>
    </button>
  `).join('');

  elMemberNav.querySelectorAll('.member-link').forEach(btn => {
    btn.addEventListener('click', () => {
      state.memberId = btn.dataset.member;
      state.selectedOrgan = 'all';
      state.riskFilter = 'all';
      updateSegButtons();
      renderAll();
    });
  });
}

function renderLeftAndCenter() {
  const member = getMember();
  elEyebrow.textContent = member.eyebrow;
  elTopVisitDate.textContent = member.shortDate;
  elTotalCount.textContent = String(member.reports.length);
  elResetOrgan.classList.toggle('active', state.selectedOrgan === 'all');

  // 左侧无框部位目录
  elOrganDir.innerHTML = ORGANS.map(organ => {
    const count = member.reports.filter(r => r.organ === organ.key).length;
    const active = state.selectedOrgan === organ.key;
    return `
      <button type="button" class="dir-item ${active ? 'active' : ''}" data-organ="${organ.key}">
        <span class="dir-item-left">
          <i class="dir-dot" style="background:${organ.color}"></i>
          <span>${organ.label}</span>
        </span>
        <span class="dir-count">${count > 0 ? count : '·'}</span>
      </button>
    `;
  }).join('');

  elOrganDir.querySelectorAll('.dir-item').forEach(btn => {
    const key = btn.dataset.organ;
    btn.addEventListener('click', () => toggleOrgan(key));
    btn.addEventListener('mouseenter', () => {
      state.hoveredOrgan = key;
      updateFocusVisuals();
    });
    btn.addEventListener('mouseleave', () => {
      state.hoveredOrgan = null;
      updateFocusVisuals();
    });
  });

  // 中央器官图层
  elOrganLayers.innerHTML = ORGANS.filter(o => o.img).map(organ => {
    const isSelected = state.selectedOrgan === organ.key;
    const isMuted = state.selectedOrgan !== 'all' && !isSelected;
    return `<img
      src="${organ.img}"
      alt=""
      aria-hidden="true"
      class="bodymap-layer bodymap-organ-img ${isSelected ? 'is-selected' : ''} ${isMuted ? 'is-muted' : ''}"
      style="z-index:${isSelected ? 14 : organ.zIndex}"
      draggable="false"
    />`;
  }).join('');

  // 中央交互热区
  elOrganHotspots.innerHTML = ORGANS.map(organ => {
    const active = state.selectedOrgan === organ.key;
    const showDot = !organ.img && (member.id === 'mom' || active);
    return `<button
      type="button"
      class="bodymap-hotspot"
      aria-label="${organ.label}"
      aria-pressed="${active}"
      data-organ="${organ.key}"
      style="left:${organ.hitbox.left};top:${organ.hitbox.top};width:${organ.hitbox.width};height:${organ.hitbox.height};z-index:${organ.zIndex + 16}"
    >${showDot ? `<span class="organ-dot-marker ${active ? 'active' : ''}"></span>` : ''}</button>`;
  }).join('');

  elOrganHotspots.querySelectorAll('.bodymap-hotspot').forEach(btn => {
    const key = btn.dataset.organ;
    btn.addEventListener('click', () => toggleOrgan(key));
    btn.addEventListener('mouseenter', () => {
      state.hoveredOrgan = key;
      updateFocusVisuals();
    });
    btn.addEventListener('mouseleave', () => {
      state.hoveredOrgan = null;
      updateFocusVisuals();
    });
  });

  updateFocusVisuals();
}

function updateFocusVisuals() {
  const member = getMember();
  const focusKey = state.hoveredOrgan || (state.selectedOrgan !== 'all' ? state.selectedOrgan : null);
  const organ = focusKey ? getOrgan(focusKey) : null;

  const imgs = elOrganLayers.querySelectorAll('.bodymap-organ-img');
  const imgOrgans = ORGANS.filter(o => o.img);
  imgs.forEach((img, i) => {
    const o = imgOrgans[i];
    img.classList.toggle('is-hovered', state.hoveredOrgan === o.key && state.selectedOrgan !== o.key);
  });

  if (organ) {
    const count = member.reports.filter(r => r.organ === organ.key).length;
    const [cx, cy] = organ.center;

    elOrganHalo.style.left = `${cx}%`;
    elOrganHalo.style.top = `${cy}%`;
    elOrganHalo.style.background = `radial-gradient(circle, ${organ.color}99 0%, ${organ.color}26 55%, transparent 75%)`;
    elOrganHalo.classList.add('visible');

    const sy = (cy / 100) * 165;
    const dir = cx >= 50 ? 1 : -1;
    const ex = dir > 0 ? 94 : 6;
    const midX = cx + dir * 18;
    elCalloutCurve.setAttribute('d', `M ${cx} ${sy} Q ${midX} ${sy - 8} ${ex} ${sy - 12}`);
    elCalloutCurve.classList.add('visible');
    elCalloutDot.setAttribute('cx', String(cx));
    elCalloutDot.setAttribute('cy', String(sy));
    elCalloutDot.classList.add('visible');

    elStageCaption.innerHTML = `
      <span class="stage-caption-dot" style="background:${organ.color}"></span>
      <span><strong>${organ.label}</strong> · ${count > 0 ? `${count} 份检查记录` : '暂无异常归档'}</span>
    `;
  } else {
    elOrganHalo.classList.remove('visible');
    elCalloutCurve.classList.remove('visible');
    elCalloutDot.classList.remove('visible');
    elStageCaption.innerHTML = `
      <span class="stage-caption-dot"></span>
      <span>全身水彩图谱 · 悬停或点击任意器官</span>
    `;
  }
}

function renderRightCards() {
  const member = getMember();
  const organ = state.selectedOrgan !== 'all' ? getOrgan(state.selectedOrgan) : null;

  // 更新提醒卡与手绘圈注动画
  if (elReminderRibbonLabel) elReminderRibbonLabel.textContent = member.ribbonLabel;
  elCardNextDate.querySelector('span').textContent = member.nextVisit;
  const path = elCardNextDate.querySelector('path');
  path.style.animation = 'none';
  void path.offsetWidth;
  path.style.animation = '';

  elReminderText.innerHTML = member.noteHtml;
  elMiniChecklist.innerHTML = member.checklist.map(item => `
    <label class="check-chip">
      <input type="checkbox" data-check="${item.id}" ${item.done ? 'checked' : ''} />
      <span class="check-circle"></span>
      <span>${item.text}</span>
    </label>
  `).join('');

  elMiniChecklist.querySelectorAll('input').forEach(input => {
    input.addEventListener('change', () => {
      const target = member.checklist.find(c => c.id === input.dataset.check);
      if (target) target.done = input.checked;
    });
  });

  // 报告过滤
  elReportsScript.textContent = organ ? `${organ.label} · Focused Archive` : 'Selected Records';
  elReportsHeading.textContent = organ ? `${organ.label}相关记录` : '全部检查归档';

  let list = member.reports;
  if (state.selectedOrgan !== 'all') {
    list = list.filter(r => r.organ === state.selectedOrgan);
  }
  if (state.riskFilter === 'attention') {
    list = list.filter(r => r.risk === 'high' || r.risk === 'moderate');
  } else if (state.riskFilter === 'calm') {
    list = list.filter(r => r.risk === 'low');
  }

  if (list.length === 0) {
    elReportList.innerHTML = `<div class="empty-box">当前筛选下还没有记录，可以切换其他部位或点击右上角「+ 记一笔」。</div>`;
    return;
  }

  elReportList.innerHTML = list.map(r => {
    const o = getOrgan(r.organ) || ORGANS[1];
    const open = state.expandedIds.has(r.id);
    return `
      <article class="report-row">
        <div class="report-row-top">
          <div class="organ-sticker" style="--sticker-bg:${o.bg}">
            ${getOrganDoodleSvg(o.key, o.color)}
          </div>
          <div class="report-row-main">
            <div class="report-meta-line">
              <span class="report-date">${r.date}</span>
              <span class="status-pill ${r.risk}">${r.riskLabel}</span>
            </div>
            <h3 class="report-title">${r.title}</h3>
            <p class="report-summary">${r.summary}</p>
            ${open ? `
              <div class="ai-note-bubble">
                <strong>白话解读：</strong>${r.doctorNote}
              </div>
            ` : ''}
            <div class="report-actions">
              <button type="button" class="link-btn" data-toggle="${r.id}">
                ${open ? '收起白话解读' : '看看白话解读'}
              </button>
              <button type="button" class="stamp-btn ${r.done ? 'done' : ''}" data-done="${r.id}">
                ${r.done ? '✓ 已安心归档' : '标记已读'}
              </button>
            </div>
          </div>
        </div>
      </article>
    `;
  }).join('');

  elReportList.querySelectorAll('[data-toggle]').forEach(btn => {
    btn.addEventListener('click', () => {
      const id = btn.dataset.toggle;
      if (state.expandedIds.has(id)) state.expandedIds.delete(id);
      else state.expandedIds.add(id);
      renderRightCards();
    });
  });

  elReportList.querySelectorAll('[data-done]').forEach(btn => {
    btn.addEventListener('click', () => {
      const target = member.reports.find(r => r.id === btn.dataset.done);
      if (!target) return;
      target.done = !target.done;
      showToast(target.done ? '已轻点归档' : '已取消归档标记');
      renderRightCards();
    });
  });
}

function toggleOrgan(key) {
  state.selectedOrgan = state.selectedOrgan === key ? 'all' : key;
  renderLeftAndCenter();
  renderRightCards();
}

function updateSegButtons() {
  document.querySelectorAll('.seg-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.risk === state.riskFilter);
  });
}

function renderAll() {
  renderMemberNav();
  renderLeftAndCenter();
  renderRightCards();
}

// ==================== 全局交互 ====================
elResetOrgan.addEventListener('click', () => {
  state.selectedOrgan = 'all';
  renderLeftAndCenter();
  renderRightCards();
});

document.querySelectorAll('.seg-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    state.riskFilter = btn.dataset.risk;
    updateSegButtons();
    renderRightCards();
  });
});

// 记一笔弹窗
const elModal = document.getElementById('note-modal');
const elNoteOrgan = document.getElementById('note-organ');
const elNoteForm = document.getElementById('note-form');

elNoteOrgan.innerHTML = ORGANS.map(o => `<option value="${o.key}">${o.label}</option>`).join('');

function openModal() {
  if (state.selectedOrgan !== 'all') elNoteOrgan.value = state.selectedOrgan;
  elModal.hidden = false;
  document.getElementById('note-title').focus();
}

function closeModal() {
  elModal.hidden = true;
  elNoteForm.reset();
}

document.getElementById('btn-open-modal').addEventListener('click', openModal);
document.getElementById('btn-close-modal').addEventListener('click', closeModal);
document.getElementById('btn-cancel-modal').addEventListener('click', closeModal);
elModal.addEventListener('click', e => { if (e.target === elModal) closeModal(); });

elNoteForm.addEventListener('submit', e => {
  e.preventDefault();
  const organ = elNoteOrgan.value;
  const title = document.getElementById('note-title').value.trim();
  const summary = document.getElementById('note-summary').value.trim() || '家人随手记录的检查备忘。';
  if (!title) return;

  const member = getMember();
  const id = `r-${Date.now()}`;
  member.reports.unshift({
    id,
    organ,
    date: '2026.11.27 · 家庭自记',
    title,
    risk: 'moderate',
    riskLabel: '待随访',
    summary,
    doctorNote: '已放进家人的轻手绘健康画册，下次复诊可以随时翻看对照。',
    done: false,
  });

  state.selectedOrgan = organ;
  state.expandedIds.add(id);
  closeModal();
  renderAll();
  showToast('已轻轻放进画册');
});

renderAll();
