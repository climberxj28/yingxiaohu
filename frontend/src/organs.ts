import { TARGET_ORGANS } from './followupScope'
export const ORGAN_LABELS: Record<string, string> = {
  all: '全部部位',
  lung: '肺部',
  liver: '肝脏',
  breast: '乳腺',
  thyroid: '甲状腺',
  kidney: '肾脏',
  heart: '心脏',
  stomach: '胃',
  gallbladder: '胆囊',
  spleen: '脾脏',
  pancreas: '胰腺',
  small_intestine: '小肠',
  large_intestine: '大肠',
  bladder: '膀胱',
  uterus: '子宫',
  ovary: '卵巢',
  prostate: '前列腺',
  spine: '脊柱/骨骼',
  other: '其他部位',
  general: '综合/跨部位',
}

const ALL_ORGAN_OPTIONS: { value: string; label: string }[] = [
  { value: 'lung', label: '肺部' },
  { value: 'liver', label: '肝脏' },
  { value: 'breast', label: '乳腺' },
  { value: 'thyroid', label: '甲状腺' },
  { value: 'kidney', label: '肾脏' },
  { value: 'heart', label: '心脏' },
  { value: 'stomach', label: '胃' },
  { value: 'gallbladder', label: '胆囊' },
  { value: 'spleen', label: '脾脏' },
  { value: 'pancreas', label: '胰腺' },
  { value: 'small_intestine', label: '小肠' },
  { value: 'large_intestine', label: '大肠' },
  { value: 'bladder', label: '膀胱' },
  { value: 'uterus', label: '子宫' },
  { value: 'ovary', label: '卵巢' },
  { value: 'prostate', label: '前列腺' },
  { value: 'spine', label: '脊柱/骨骼' },
  { value: 'other', label: '其他部位' },
]

export const FINDING_ORGAN_OPTIONS = ALL_ORGAN_OPTIONS.filter(item => TARGET_ORGANS.has(item.value))

export const KNOWLEDGE_ORGAN_OPTIONS: { value: string; label: string }[] = [
  { value: 'general', label: '综合/跨部位' },
  ...ALL_ORGAN_OPTIONS,
]
