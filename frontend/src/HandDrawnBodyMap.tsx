import type { ColorLevel, OrganFollowUpStatus, Report } from './types'

export type BodyOrganKey =
  | 'all'
  | 'thyroid'
  | 'lung'
  | 'heart'
  | 'breast'
  | 'liver'
  | 'stomach'
  | 'kidney'
  | 'small_intestine'
  | 'large_intestine'
  | 'bladder'

const COLOR_RANK: Record<string, number> = {
  red: 5,
  yellow: 4,
  unclassified: 3,
  blue: 2,
  green: 1,
}

const TIER_TO_COLOR: Record<string, ColorLevel> = {
  high: 'red',
  moderate: 'yellow',
  low: 'blue',
  uncertain: 'unclassified',
}

export const ORGAN_COLOR_META: Record<
  ColorLevel | 'none',
  { label: string; short: string; color: string; cls: string }
> = {
  red: { label: '红色 · 建议尽快线下评估', short: '红色高危', color: '#c94a4a', cls: 'level-red' },
  yellow: { label: '黄色 · 建议缩短间隔复查', short: '黄色关注', color: '#c78d12', cls: 'level-yellow' },
  blue: { label: '蓝色 · 常规年度随访', short: '蓝色低危', color: '#3b78b5', cls: 'level-blue' },
  green: { label: '绿色 · 阴性/明确良性', short: '绿色正常', color: '#3d8b57', cls: 'level-green' },
  unclassified: { label: '待人工核实', short: '待核实', color: '#688296', cls: 'level-unclassified' },
  none: { label: '暂无评估记录', short: '暂无记录', color: '#9aa8a4', cls: 'level-none' },
}

export function resolveOrganColor(status?: OrganFollowUpStatus | null): ColorLevel | 'none' {
  if (!status) return 'none'
  if (status.color_level && status.color_level in ORGAN_COLOR_META) return status.color_level
  return TIER_TO_COLOR[status.risk_tier] || 'unclassified'
}

export const ORGAN_TEXT_KEYWORDS: Record<Exclude<BodyOrganKey, 'all'>, string[]> = {
  thyroid: ['甲状腺', '气管', 'ti-rads', 'tirads'],
  lung: ['肺', '胸', '磨玻璃', '实性结节'],
  heart: ['心脏', '心影', '冠状动脉', '心包', '主动脉'],
  breast: ['乳腺', '乳房', 'bi-rads', 'birads', '钼靶'],
  liver: ['肝', '肝囊肿', '脂肪肝'],
  stomach: ['胃', '胃壁', '胃窦', '幽门'],
  kidney: ['肾', '肾囊肿', '肾结石'],
  small_intestine: ['小肠', '十二指肠', '空肠', '回肠'],
  large_intestine: ['大肠', '结肠', '直肠', '盲肠'],
  bladder: ['膀胱', '尿路'],
}

export function reportMatchesOrgan(report: Report, organKey: string): boolean {
  if (organKey === 'all') return true
  if (report.findings.some(f => f.organ === organKey)) return true
  const keywords = ORGAN_TEXT_KEYWORDS[organKey as Exclude<BodyOrganKey, 'all'>]
  if (!keywords) return false
  const haystack = `${report.title} ${report.source_text}`.toLowerCase()
  return keywords.some(kw => haystack.includes(kw))
}

const INTERACTIVE_ORGANS: {
  key: Exclude<BodyOrganKey, 'all'>
  label: string
  img?: string
  hitbox: { left: string; top: string; width: string; height: string }
  zIndex: number
}[] = [
  {
    key: 'kidney',
    label: '肾脏',
    img: '/organs/kidney.png',
    hitbox: { left: '33%', top: '60%', width: '31%', height: '10%' },
    zIndex: 2,
  },
  {
    key: 'large_intestine',
    label: '大肠',
    img: '/organs/large_intestine.png',
    hitbox: { left: '31%', top: '66%', width: '34%', height: '24%' },
    zIndex: 3,
  },
  {
    key: 'small_intestine',
    label: '小肠',
    img: '/organs/small_intestine.png',
    hitbox: { left: '36%', top: '71%', width: '23%', height: '15%' },
    zIndex: 4,
  },
  {
    key: 'bladder',
    label: '膀胱',
    img: '/organs/bladder.png',
    hitbox: { left: '42%', top: '86%', width: '11%', height: '8%' },
    zIndex: 5,
  },
  {
    key: 'lung',
    label: '肺部',
    img: '/organs/lung.png',
    hitbox: { left: '30%', top: '39%', width: '38%', height: '20%' },
    zIndex: 4,
  },
  {
    key: 'stomach',
    label: '胃',
    img: '/organs/stomach.png',
    hitbox: { left: '44%', top: '54%', width: '19%', height: '15%' },
    zIndex: 5,
  },
  {
    key: 'liver',
    label: '肝脏',
    img: '/organs/liver.png',
    hitbox: { left: '31%', top: '56%', width: '25%', height: '12%' },
    zIndex: 6,
  },
  {
    key: 'heart',
    label: '心脏',
    img: '/organs/heart.png',
    hitbox: { left: '39%', top: '38%', width: '16%', height: '16%' },
    zIndex: 7,
  },
  {
    key: 'thyroid',
    label: '甲状腺',
    img: '/organs/trachea.png',
    hitbox: { left: '38%', top: '27%', width: '13%', height: '12%' },
    zIndex: 8,
  },
  {
    key: 'breast',
    label: '乳腺',
    hitbox: { left: '55%', top: '45%', width: '15%', height: '9%' },
    zIndex: 6,
  },
]

export function getDefaultHighlightOrgan(
  reports: Report[],
  organStatuses?: Record<string, OrganFollowUpStatus>
): string {
  const statusCandidates = INTERACTIVE_ORGANS.map(item => ({
    key: item.key,
    status: organStatuses?.[item.key],
  })).filter((c): c is { key: Exclude<BodyOrganKey, 'all'>; status: OrganFollowUpStatus } => Boolean(c.status))

  if (statusCandidates.length > 0) {
    statusCandidates.sort((a, b) => {
      const rankDiff = (COLOR_RANK[resolveOrganColor(b.status)] || 0) - (COLOR_RANK[resolveOrganColor(a.status)] || 0)
      if (rankDiff !== 0) return rankDiff
      return (b.status.latest_exam_date || '').localeCompare(a.status.latest_exam_date || '')
    })
    return statusCandidates[0].key
  }

  const reportCandidates = INTERACTIVE_ORGANS.map(item => {
    const matched = reports.filter(r => reportMatchesOrgan(r, item.key))
    const latestDate = matched.reduce((max, r) => (r.exam_date > max ? r.exam_date : max), '')
    return { key: item.key, count: matched.length, latestDate }
  }).filter(c => c.count > 0)

  if (reportCandidates.length > 0) {
    reportCandidates.sort((a, b) => b.latestDate.localeCompare(a.latestDate) || b.count - a.count)
    return reportCandidates[0].key
  }

  return 'all'
}

export function HandDrawnBodyMap({
  reports,
  selectedOrgan,
  onSelectOrgan,
  organStatuses,
  showInlineCard = false,
  overallColorLevel,
}: {
  reports: Report[]
  selectedOrgan: string
  onSelectOrgan: (organ: string) => void
  organStatuses?: Record<string, OrganFollowUpStatus>
  showInlineCard?: boolean
  overallColorLevel?: ColorLevel | null
}) {
  const counts: Record<string, number> = {}
  for (const item of INTERACTIVE_ORGANS) {
    counts[item.key] = reports.filter(r => reportMatchesOrgan(r, item.key)).length
  }

  const toggleOrgan = (organ: Exclude<BodyOrganKey, 'all'>) => {
    onSelectOrgan(selectedOrgan === organ ? 'all' : organ)
  }

  const activeOrganMeta = INTERACTIVE_ORGANS.find(item => item.key === selectedOrgan)
  const activeStatus = selectedOrgan !== 'all' ? organStatuses?.[selectedOrgan] : undefined
  const activeColorKey: ColorLevel | 'none' =
    selectedOrgan === 'all'
      ? overallColorLevel && overallColorLevel in ORGAN_COLOR_META
        ? overallColorLevel
        : reports.length > 0
        ? 'unclassified'
        : 'none'
      : activeStatus
      ? resolveOrganColor(activeStatus)
      : counts[selectedOrgan] > 0
      ? 'unclassified'
      : 'none'
  const activeColorMeta = ORGAN_COLOR_META[activeColorKey]

  return (
    <div className="bodymap-card">
      <div className="bodymap-header">
        <div>
          <h3>点击器官查看对应报告</h3>
        </div>
        <button
          type="button"
          className={`bodymap-reset ${selectedOrgan === 'all' ? 'active' : ''}`}
          onClick={() => onSelectOrgan('all')}
        >
          全部 ({reports.length})
        </button>
      </div>

      <div className="bodymap-canvas">
        <div
          className="bodymap-stage"
          role="img"
          aria-label="手绘水彩人体器官结构图，点击任意器官可筛选关联检查报告"
        >
          {/* 1. 手绘人体底层轮廓 */}
          <img src="/organs/body.png" alt="人体结构轮廓" className="bodymap-layer bodymap-body" draggable={false} />

          {/* 2. 全部可点击手绘器官图层（像素级对齐） */}
          {INTERACTIVE_ORGANS.map(item =>
            item.img ? (
              <img
                key={item.key}
                src={item.img}
                alt=""
                aria-hidden="true"
                className={`bodymap-layer bodymap-organ-img ${
                  selectedOrgan === item.key
                    ? 'is-selected'
                    : selectedOrgan !== 'all'
                    ? 'is-muted'
                    : counts[item.key] > 0
                    ? 'has-reports'
                    : ''
                }`}
                style={{ zIndex: selectedOrgan === item.key ? 12 : item.zIndex }}
                draggable={false}
              />
            ) : null
          )}

          {/* 3. 无边框透明器官热区（无独立图层的部位如乳腺，以柔和圆点优雅标记） */}
          {INTERACTIVE_ORGANS.map(item => {
            const active = selectedOrgan === item.key
            const isDotOnly = !item.img
            return (
              <button
                key={item.key}
                type="button"
                aria-label={`${item.label}，${counts[item.key]} 份报告`}
                aria-pressed={active}
                className={`bodymap-hotspot ${active ? 'active' : ''} ${isDotOnly ? 'is-dot-only' : ''}`}
                style={{
                  left: item.hitbox.left,
                  top: item.hitbox.top,
                  width: item.hitbox.width,
                  height: item.hitbox.height,
                  zIndex: item.zIndex + 15,
                }}
                onClick={() => toggleOrgan(item.key)}
              >
                {isDotOnly && <span className={`organ-dot-marker ${active ? 'active' : ''}`} />}
              </button>
            )
          })}
        </div>
      </div>

      {/* 图下就地展开的当前选中器官颜色等级概览区 */}
      {showInlineCard && (
        <div
          key={selectedOrgan}
          className={`bodymap-inline-card ${activeColorMeta.cls}`}
          role="region"
          aria-live="polite"
          aria-label="当前选中器官颜色等级"
        >
          <div className="bodymap-inline-head">
            <span className="bodymap-inline-eyebrow">
              {selectedOrgan === 'all' ? '全部器官总览' : '当前选中器官'}
            </span>
            <strong className="bodymap-inline-title">
              {activeOrganMeta ? activeOrganMeta.label : '全部部位'}
            </strong>
          </div>
          <div className={`bodymap-inline-level ${activeColorMeta.cls}`}>
            <i style={{ background: activeColorMeta.color }} aria-hidden="true" />
            <span>{activeColorMeta.label}</span>
          </div>
        </div>
      )}

      {/* 底部全部器官快捷胶囊 */}
      <div className="bodymap-organ-pills">
        {INTERACTIVE_ORGANS.map(item => {
          const active = selectedOrgan === item.key
          const status = organStatuses?.[item.key]
          const colorKey = resolveOrganColor(status)
          const dot = colorKey !== 'none' ? ORGAN_COLOR_META[colorKey] : null
          return (
            <button
              key={item.key}
              type="button"
              className={`bodymap-pill ${active ? 'active' : ''}`}
              onClick={() => toggleOrgan(item.key)}
            >
              {dot && <i style={{ background: dot.color }} title={dot.label} />}
              <strong>{item.label}</strong>
              <span>{counts[item.key]}</span>
            </button>
          )
        })}
      </div>
    </div>
  )
}
