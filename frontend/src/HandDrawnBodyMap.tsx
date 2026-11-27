import type { OrganFollowUpStatus, Report } from './types'

type OrganKey = 'all' | 'thyroid' | 'lung' | 'breast' | 'liver'

const ORGAN_META: Record<
  Exclude<OrganKey, 'all'>,
  {
    label: string
    sub: string
    fill: string
    activeFill: string
    stroke: string
    tagX: number
    tagY: number
    anchorX: number
    anchorY: number
    side: 'left' | 'right'
  }
> = {
  thyroid: {
    label: '甲状腺',
    sub: '颈部超声',
    fill: '#f7d8cc',
    activeFill: '#f1b39b',
    stroke: '#b5674c',
    tagX: 28,
    tagY: 96,
    anchorX: 170,
    anchorY: 112,
    side: 'left',
  },
  lung: {
    label: '肺部',
    sub: '胸部 CT',
    fill: '#cdeae3',
    activeFill: '#8fd2c4',
    stroke: '#167c74',
    tagX: 256,
    tagY: 162,
    anchorX: 196,
    anchorY: 178,
    side: 'right',
  },
  breast: {
    label: '乳腺',
    sub: '超声 / 钼靶',
    fill: '#f3d9e6',
    activeFill: '#e4aec9',
    stroke: '#a6557c',
    tagX: 22,
    tagY: 214,
    anchorX: 146,
    anchorY: 204,
    side: 'left',
  },
  liver: {
    label: '肝脏',
    sub: '上腹超声 / CT',
    fill: '#f5e1be',
    activeFill: '#eac17d',
    stroke: '#a87228',
    tagX: 256,
    tagY: 256,
    anchorX: 158,
    anchorY: 258,
    side: 'right',
  },
}

const RISK_DOT: Record<string, { color: string; title: string }> = {
  high: { color: '#d95b43', title: '建议尽快复查' },
  moderate: { color: '#d4942a', title: '建议定期复查' },
  low: { color: '#219b82', title: '常规观察' },
  uncertain: { color: '#5c84a8', title: '待护士核实' },
}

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
  const counts: Record<Exclude<OrganKey, 'all'>, number> = {
    thyroid: 0,
    lung: 0,
    breast: 0,
    liver: 0,
  }
  for (const r of reports) {
    const seen = new Set(r.findings.map(f => f.organ))
    for (const key of Object.keys(counts) as Exclude<OrganKey, 'all'>[]) {
      if (seen.has(key)) counts[key] += 1
    }
  }

  const toggleOrgan = (organ: Exclude<OrganKey, 'all'>) => {
    onSelectOrgan(selectedOrgan === organ ? 'all' : organ)
  }

  return (
    <div className="bodymap-card">
      <div className="bodymap-header">
        <div>
          <span className="bodymap-kicker">手绘器官导览</span>
          <h3>点击人体器官，查看对应报告</h3>
        </div>
        <button
          type="button"
          className={`bodymap-reset ${selectedOrgan === 'all' ? 'active' : ''}`}
          onClick={() => onSelectOrgan('all')}
        >
          全部部位 ({reports.length})
        </button>
      </div>

      <div className="bodymap-canvas">
        <svg
          viewBox="0 0 360 390"
          role="img"
          aria-label="手绘风格人体器官结构图，点击甲状腺、肺部、乳腺或肝脏可筛选关联检查报告"
          className="bodymap-svg"
        >
          <defs>
            {/* 轻量手绘铅笔/水彩边缘扰动滤镜 */}
            <filter id="sketch-line" x="-6%" y="-6%" width="112%" height="112%">
              <feTurbulence type="fractalNoise" baseFrequency="0.035" numOctaves="2" seed="7" result="noise" />
              <feDisplacementMap in="SourceGraphic" in2="noise" scale="1.45" xChannelSelector="R" yChannelSelector="G" />
            </filter>
            <pattern id="notebook-grid" width="18" height="18" patternUnits="userSpaceOnUse">
              <path d="M 18 0 L 0 0 0 18" fill="none" stroke="#e4ece8" strokeWidth="0.65" />
            </pattern>
          </defs>

          {/* 淡米色手绘素描纸底纹 */}
          <rect x="4" y="4" width="352" height="382" rx="16" fill="#fbfcf9" stroke="#e1ebe6" strokeWidth="1.2" />
          <rect x="4" y="4" width="352" height="382" rx="16" fill="url(#notebook-grid)" opacity="0.55" />

          {/* 手绘人体上半身轮廓 */}
          <g filter="url(#sketch-line)" stroke="#4c6b66" fill="none" strokeLinecap="round" strokeLinejoin="round">
            {/* 头部 */}
            <path
              d="M 170 22 C 190 22, 200 38, 198 58 C 196 75, 185 88, 170 88 C 155 88, 144 75, 142 58 C 140 38, 150 22, 170 22 Z"
              fill="#f3f7f4"
              strokeWidth="2.1"
            />
            {/* 颈部与肩部、胸腹外轮廓 */}
            <path
              d="M 157 86 C 156 98, 155 106, 145 113 C 122 122, 102 132, 95 156 C 88 184, 86 225, 89 266 L 106 266 C 107 232, 109 200, 114 176 L 116 336 C 116 352, 128 364, 170 364 C 212 364, 224 352, 224 336 L 226 176 C 231 200, 233 232, 234 266 L 251 266 C 254 225, 252 184, 245 156 C 238 132, 218 122, 195 113 C 185 106, 184 98, 183 86"
              fill="#f6faf7"
              strokeWidth="2.1"
            />
            {/* 手绘锁骨与肋弓素描辅线 */}
            <path d="M 134 127 Q 154 133 166 128 M 206 127 Q 186 133 174 128" stroke="#9ab4ae" strokeWidth="1.2" />
            <path d="M 129 235 Q 170 218 211 235" stroke="#c3d4cf" strokeWidth="1.1" strokeDasharray="3 3" />
          </g>

          {/* 1. 甲状腺（蝴蝶形，颈部正中） */}
          <g
            role="button"
            tabIndex={0}
            aria-label={`甲状腺，${counts.thyroid} 份报告`}
            className={`organ-node ${selectedOrgan === 'thyroid' ? 'is-selected' : ''} ${counts.thyroid > 0 ? 'has-reports' : ''}`}
            onClick={() => toggleOrgan('thyroid')}
            onKeyDown={e => (e.key === 'Enter' || e.key === ' ') && toggleOrgan('thyroid')}
            filter="url(#sketch-line)"
          >
            <path
              d="M 164 103 C 157 98, 152 108, 156 116 C 159 121, 165 119, 170 116 C 175 119, 181 121, 184 116 C 188 108, 183 98, 176 103 C 173 106, 172 109, 170 109 C 168 109, 167 106, 164 103 Z"
              fill={selectedOrgan === 'thyroid' ? ORGAN_META.thyroid.activeFill : ORGAN_META.thyroid.fill}
              stroke={ORGAN_META.thyroid.stroke}
              strokeWidth={selectedOrgan === 'thyroid' ? 2.4 : 1.7}
            />
          </g>

          {/* 2. 肺部（左右双肺 + 气管支气管手绘线条） */}
          <g
            role="button"
            tabIndex={0}
            aria-label={`肺部，${counts.lung} 份报告`}
            className={`organ-node ${selectedOrgan === 'lung' ? 'is-selected' : ''} ${counts.lung > 0 ? 'has-reports' : ''}`}
            onClick={() => toggleOrgan('lung')}
            onKeyDown={e => (e.key === 'Enter' || e.key === ' ') && toggleOrgan('lung')}
            filter="url(#sketch-line)"
          >
            {/* 气管 */}
            <path d="M 170 118 L 170 156 M 170 152 L 154 166 M 170 152 L 186 166" stroke="#2c847d" strokeWidth="2.1" fill="none" />
            {/* 右肺（画面左侧） */}
            <path
              d="M 162 142 C 145 142, 130 158, 128 184 C 126 205, 132 221, 146 221 C 156 221, 162 212, 164 196 L 164 152 Z"
              fill={selectedOrgan === 'lung' ? ORGAN_META.lung.activeFill : ORGAN_META.lung.fill}
              stroke={ORGAN_META.lung.stroke}
              strokeWidth={selectedOrgan === 'lung' ? 2.4 : 1.7}
            />
            {/* 左肺（画面右侧） */}
            <path
              d="M 178 142 C 195 142, 210 158, 212 184 C 214 205, 208 221, 194 221 C 184 221, 178 212, 176 196 L 176 152 Z"
              fill={selectedOrgan === 'lung' ? ORGAN_META.lung.activeFill : ORGAN_META.lung.fill}
              stroke={ORGAN_META.lung.stroke}
              strokeWidth={selectedOrgan === 'lung' ? 2.4 : 1.7}
            />
            {/* 手绘肺纹理轻笔触 */}
            <path d="M 150 170 L 140 182 M 151 182 L 142 198 M 190 170 L 200 182 M 189 182 L 198 198" stroke="#2c847d" strokeWidth="1.1" opacity="0.6" />
          </g>

          {/* 3. 乳腺（胸壁浅层水彩标识区，偏左胸直观点击） */}
          <g
            role="button"
            tabIndex={0}
            aria-label={`乳腺，${counts.breast} 份报告`}
            className={`organ-node ${selectedOrgan === 'breast' ? 'is-selected' : ''} ${counts.breast > 0 ? 'has-reports' : ''}`}
            onClick={() => toggleOrgan('breast')}
            onKeyDown={e => (e.key === 'Enter' || e.key === ' ') && toggleOrgan('breast')}
            filter="url(#sketch-line)"
          >
            <ellipse
              cx="143"
              cy="204"
              rx="18"
              ry="14"
              fill={selectedOrgan === 'breast' ? ORGAN_META.breast.activeFill : ORGAN_META.breast.fill}
              fillOpacity="0.72"
              stroke={ORGAN_META.breast.stroke}
              strokeWidth={selectedOrgan === 'breast' ? 2.3 : 1.5}
              strokeDasharray="4 2"
            />
            <circle cx="143" cy="204" r="3.2" fill={ORGAN_META.breast.stroke} opacity="0.7" />
          </g>

          {/* 4. 肝脏（右上腹，画面左侧偏中） */}
          <g
            role="button"
            tabIndex={0}
            aria-label={`肝脏，${counts.liver} 份报告`}
            className={`organ-node ${selectedOrgan === 'liver' ? 'is-selected' : ''} ${counts.liver > 0 ? 'has-reports' : ''}`}
            onClick={() => toggleOrgan('liver')}
            onKeyDown={e => (e.key === 'Enter' || e.key === ' ') && toggleOrgan('liver')}
            filter="url(#sketch-line)"
          >
            <path
              d="M 131 242 C 146 234, 174 236, 193 245 C 199 248, 195 258, 182 262 C 166 266, 152 276, 138 278 C 127 279, 124 256, 131 242 Z"
              fill={selectedOrgan === 'liver' ? ORGAN_META.liver.activeFill : ORGAN_META.liver.fill}
              stroke={ORGAN_META.liver.stroke}
              strokeWidth={selectedOrgan === 'liver' ? 2.4 : 1.7}
            />
            <path d="M 164 240 Q 160 256 154 268" stroke={ORGAN_META.liver.stroke} strokeWidth="1.1" opacity="0.55" fill="none" />
          </g>

          {/* 手绘引线与可点击器官标签 */}
          {(Object.keys(ORGAN_META) as Exclude<OrganKey, 'all'>[]).map(key => {
            const meta = ORGAN_META[key]
            const active = selectedOrgan === key
            const count = counts[key]
            const status = organStatuses?.[key]
            const dot = status ? RISK_DOT[status.risk_tier] : null
            const lineStartX = meta.side === 'left' ? meta.tagX + 82 : meta.tagX
            const lineStartY = meta.tagY + 18

            return (
              <g
                key={key}
                role="button"
                tabIndex={0}
                className={`organ-tag-group ${active ? 'is-selected' : ''}`}
                onClick={() => toggleOrgan(key)}
                onKeyDown={e => (e.key === 'Enter' || e.key === ' ') && toggleOrgan(key)}
              >
                <line
                  x1={lineStartX}
                  y1={lineStartY}
                  x2={meta.anchorX}
                  y2={meta.anchorY}
                  stroke={active ? meta.stroke : '#9ab4ae'}
                  strokeWidth={active ? 1.7 : 1.1}
                  strokeDasharray="3 3"
                />
                <circle cx={meta.anchorX} cy={meta.anchorY} r={active ? 4 : 3} fill={active ? meta.stroke : '#7ca9a0'} />
                <rect
                  x={meta.tagX}
                  y={meta.tagY}
                  width="86"
                  height="38"
                  rx="9"
                  fill={active ? '#e9f6f3' : '#ffffff'}
                  stroke={active ? meta.stroke : '#d6e3df'}
                  strokeWidth={active ? 1.8 : 1.1}
                />
                <text x={meta.tagX + 10} y={meta.tagY + 16} fontSize="12" fontWeight="650" fill="#234247">
                  {meta.label}
                </text>
                <text x={meta.tagX + 10} y={meta.tagY + 30} fontSize="9.5" fill="#708985">
                  {count > 0 ? `${count} 份报告` : '暂无记录'}
                </text>
                {dot && (
                  <circle cx={meta.tagX + 75} cy={meta.tagY + 11} r="4.2" fill={dot.color}>
                    <title>{dot.title}</title>
                  </circle>
                )}
              </g>
            )
          })}
        </svg>
      </div>

      <div className="bodymap-legend">
        <span>
          <i style={{ background: '#d95b43' }} /> 需尽快复查
        </span>
        <span>
          <i style={{ background: '#d4942a' }} /> 建议定期复查
        </span>
        <span>
          <i style={{ background: '#219b82' }} /> 常规观察
        </span>
        <span>
          <i style={{ background: '#5c84a8' }} /> 待护士核实
        </span>
      </div>
    </div>
  )
}
