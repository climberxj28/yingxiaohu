import type { Examination } from './examinationApi'
import { ORGAN_LABELS } from './organs'
import { PRIORITY_LABELS } from './ExaminationCards'
const axes=['lung','thyroid','breast','liver','kidney']
const ranks:Record<string,number>={green:1,blue:2,yellow:3,red:4}
const colors:Record<string,string>={green:'#51815a',blue:'#457ca8',yellow:'#a77f14',red:'#b84f58'}
const coord=(i:number,value:number)=>{const angle=-Math.PI/2+i*Math.PI*2/5;return [140+Math.cos(angle)*value*80/4,130+Math.sin(angle)*value*80/4]}
export function ExaminationRadar({exam}:{exam:Examination}){
 const values=axes.filter(a=>ranks[exam.radar[a]])
 return <figure className="examination-radar"><svg viewBox="0 0 280 260" role="img" aria-label={`${exam.exam_date}随访关注程度，${values.length}个部位有已确认等级`}>
 {[1,2,3,4].map(n=><polygon key={n} points={axes.map((_,i)=>coord(i,n).join(',')).join(' ')} fill="none" stroke="#e0e8e3"/>)}
 {axes.map((a,i)=>{const end=coord(i,4),label=coord(i,5.1);return <g key={a}><line x1={140} y1={130} x2={end[0]} y2={end[1]} stroke="#e0e8e3"/><text x={label[0]} y={label[1]} textAnchor="middle" dominantBaseline="central" fill="#7e9188" fontSize="12">{ORGAN_LABELS[a]}</text></g>})}
 {values.length===5&&<polygon points={axes.map((a,i)=>coord(i,ranks[exam.radar[a]]).join(',')).join(' ')} fill="#4e836b15" stroke="#618d78"/>}
 {axes.map((a,i)=>{const value=ranks[exam.radar[a]];if(!value)return null;const p=coord(i,value);return <g key={a} data-radar-organ={a}><line x1={140} y1={130} x2={p[0]} y2={p[1]} stroke={colors[exam.radar[a]]} strokeWidth="3" opacity=".45"/><circle cx={p[0]} cy={p[1]} r="5" fill={colors[exam.radar[a]]}><title>{ORGAN_LABELS[a]}：{PRIORITY_LABELS[exam.radar[a]]}</title></circle></g>})}
 </svg><figcaption><strong>随访关注程度</strong><span>{values.length?'仅显示已确认的部位':'暂无可展示的已确认等级'}</span></figcaption><p>由内到外：常规管理 → 常规随访 → 重点复查 → 优先评估。固定五轴；不补缺失值，不表示健康分数或患病概率。</p></figure>
}
