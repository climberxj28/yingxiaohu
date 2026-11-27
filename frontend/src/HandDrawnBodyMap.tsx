import type { OrganFollowUpStatus, Report } from './types'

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

const RISK_DOT: Record<string, { color: string; title: string }> = {
  high: { color: '#b8565a', title: '建议尽快复查' },
  moderate: { color: '#9b7a12', title: '建议定期复查' },
  low: { color: '#467e4f', title: '常规观察' },
  uncertain: { color: '#5c84a8', title: '待护士核实' },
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

export function HandDrawnBodyMap({
  reports,
  selectedOrgan,
  onSelectOrgan,
  organStatuses,
}: {
  reports: Report[]
  selectedOrgan: string
  onSelectOrgan: (organ: string) => void
  organStatuses?: Record<string, OrganFollowUpStatus>
}) {
  const counts: Record<string, number> = {}
  for (const item of INTERACTIVE_ORGANS) {
    counts[item.key] = reports.filter(r => reportMatchesOrgan(r, item.key)).length
  }

  const toggleOrgan = (organ: Exclude<BodyOrganKey, 'all'>) => {
    onSelectOrgan(selectedOrgan === organ ? 'all' : organ)
  }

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

      {/* 底部全部器官快捷胶囊 */}
      <div className="bodymap-organ-pills">
        {INTERACTIVE_ORGANS.map(item => {
          const active = selectedOrgan === item.key
          const status = organStatuses?.[item.key]
          const dot = status ? RISK_DOT[status.risk_tier] : null
          return (
            <button
              key={item.key}
              type="button"
              className={`bodymap-pill ${active ? 'active' : ''}`}
              onClick={() => toggleOrgan(item.key)}
            >
              {dot && <i style={{ background: dot.color }} title={dot.title} />}
              <strong>{item.label}</strong>
              <span>{counts[item.key]}</span>
            </button>
          )
        })}
      </div>
    </div>
  )
}
