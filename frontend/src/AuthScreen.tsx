import { useState } from 'react'
import type { FormEvent } from 'react'
import { Heart, LoaderCircle, LogIn, ShieldCheck, Stethoscope, UserPlus, Users } from 'lucide-react'
import { api, setToken } from './api'
import type { AuthUser, Role } from './types'

const portalMeta: Record<Role, { label: string; title: string; subtitle: string; demoUser: string; demoLabel: string }> = {
  patient: {
    label: '患者端',
    title: '上传历年报告，留住每一次变化',
    subtitle: '支持拍照或上传 PDF 报告，自动识别并提交给护士核对。',
    demoUser: 'wangxm',
    demoLabel: '王小明',
  },
  family: {
    label: '子女端',
    title: '关联家人档案，随时关注变化',
    subtitle: '输入家人的患者档案编号即可绑定，只读查看报告与时间轴。',
    demoUser: 'family_lin',
    demoLabel: '林小禾（已绑定林安宁）',
  },
  nurse: {
    label: '护士端',
    title: '逐项核对原文，守护跨年记录准确',
    subtitle: '核对患者上传的 OCR 识别结果、修正偏差并维护观察轨迹。',
    demoUser: 'nurse_demo',
    demoLabel: '演示护士（全院审核队列）',
  },
}

export function AuthScreen({ onSuccess }: { onSuccess: (user: AuthUser) => void }) {
  const [role, setRole] = useState<Role>('patient')
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [sex, setSex] = useState<'男' | '女' | '其他'>('女')
  const [birthYear, setBirthYear] = useState('1975')
  const [patientCode, setPatientCode] = useState('')
  const [relation, setRelation] = useState('子女')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const switchRole = (next: Role) => {
    setRole(next)
    setError('')
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const res =
        mode === 'login'
          ? await api.login(username.trim(), password, role)
          : await api.register({
              role,
              username: username.trim(),
              password,
              display_name: displayName.trim(),
              ...(role === 'patient' ? { sex, birth_year: Number(birthYear) } : {}),
              ...(role === 'family' ? { patient_code: patientCode.trim(), relation: relation.trim() || '子女' } : {}),
            })
      setToken(res.access_token)
      onSuccess(res.user)
    } catch (err) {
      setError(err instanceof Error ? err.message : '操作失败，请检查网络或账号信息')
    } finally {
      setLoading(false)
    }
  }

  const quickDemoLogin = async (targetRole: Role) => {
    setRole(targetRole)
    setMode('login')
    setError('')
    setLoading(true)
    try {
      const res = await api.login(portalMeta[targetRole].demoUser, '123456', targetRole)
      setToken(res.access_token)
      onSuccess(res.user)
    } catch (err) {
      if (targetRole === 'patient' && portalMeta.patient.demoUser === 'wangxm') {
        try {
          const reg = await api.register({
            role: 'patient',
            username: 'wangxm',
            password: '123456',
            display_name: '王小明',
            sex: '男',
            birth_year: 1985,
          })
          setToken(reg.access_token)
          onSuccess(reg.user)
          return
        } catch (regErr) {
          setError(regErr instanceof Error ? regErr.message : '王小明快捷账号初始化失败')
          return
        }
      }
      setError(err instanceof Error ? err.message : '演示账号登录失败，请确认后端已启动')
    } finally {
      setLoading(false)
    }
  }

  const current = portalMeta[role]

  return (
    <div className={`auth-shell role-${role}`}>
      <div className="auth-card">
        <div className="auth-brand">
          <span className="brand-symbol">
            <ShieldCheck size={28} />
          </span>
          <div>
            <h1>
              影小护<span className="brand-dot">.</span>
            </h1>
            <p>影像随访管理</p>
          </div>
        </div>

        <div className="auth-portal-tabs" role="tablist" aria-label="选择入口">
          {(['patient', 'family', 'nurse'] as Role[]).map(item => (
            <button
              key={item}
              type="button"
              role="tab"
              aria-selected={role === item}
              className={role === item ? 'active' : ''}
              onClick={() => switchRole(item)}
            >
              {item === 'patient' ? <Heart size={16} /> : item === 'family' ? <Users size={16} /> : <Stethoscope size={16} />}
              <span>{portalMeta[item].label}</span>
            </button>
          ))}
        </div>

        <div className="auth-portal-banner">
          <h2>{current.title}</h2>
          <p>{current.subtitle}</p>
        </div>

        <div className="auth-mode-switch">
          <button type="button" className={mode === 'login' ? 'active' : ''} onClick={() => { setMode('login'); setError('') }}>
            <LogIn size={15} /> 账号登录
          </button>
          <button type="button" className={mode === 'register' ? 'active' : ''} onClick={() => { setMode('register'); setError('') }}>
            <UserPlus size={15} /> 注册新账号
          </button>
        </div>

        <form className="auth-form" onSubmit={e => void submit(e)}>
          {mode === 'register' && (
            <label>
              姓名
              <input
                required
                maxLength={80}
                value={displayName}
                onChange={e => setDisplayName(e.target.value)}
                placeholder={role === 'nurse' ? '例如 王护士' : '请输入真实或演示姓名'}
              />
            </label>
          )}

          {mode === 'register' && role === 'patient' && (
            <div className="auth-row-2">
              <label>
                性别
                <select value={sex} onChange={e => setSex(e.target.value as '男' | '女' | '其他')}>
                  <option value="女">女</option>
                  <option value="男">男</option>
                  <option value="其他">其他</option>
                </select>
              </label>
              <label>
                出生年份
                <input
                  type="number"
                  required
                  min={1900}
                  max={2026}
                  value={birthYear}
                  onChange={e => setBirthYear(e.target.value)}
                />
              </label>
            </div>
          )}

          {mode === 'register' && role === 'family' && (
            <div className="auth-row-2">
              <label>
                绑定的患者档案编号
                <input
                  required
                  maxLength={40}
                  value={patientCode}
                  onChange={e => setPatientCode(e.target.value)}
                  placeholder="请输入患者档案编号（如 PT-XXXXXX）"
                />
              </label>
              <label>
                与患者关系
                <input
                  required
                  maxLength={40}
                  value={relation}
                  onChange={e => setRelation(e.target.value)}
                  placeholder="如 子女 / 配偶"
                />
              </label>
            </div>
          )}

          <label>
            登录账号
            <input
              required
              minLength={3}
              maxLength={60}
              value={username}
              onChange={e => setUsername(e.target.value)}
              placeholder="字母、数字或下划线（如 zhangsan）"
              autoComplete="username"
            />
          </label>

          <label>
            密码
            <input
              type="password"
              required
              minLength={4}
              maxLength={100}
              value={password}
              onChange={e => setPassword(e.target.value)}
              placeholder="至少 4 位密码"
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            />
          </label>

          {error && (
            <p className="form-error" role="alert">
              {error}
            </p>
          )}

          <button className="button primary auth-submit" type="submit" disabled={loading}>
            {loading ? <LoaderCircle size={17} className="spin" /> : mode === 'login' ? <LogIn size={17} /> : <UserPlus size={17} />}
            {loading ? '处理中…' : mode === 'login' ? `登录${current.label}` : `注册并进入${current.label}`}
          </button>
        </form>

        <div className="auth-demo-box">
          <span>快捷登录入口（默认密码 123456；也可直接注册/登录其他账号）</span>
          <div className="auth-demo-actions">
            <button
              type="button"
              className="button secondary"
              disabled={loading}
              onClick={() => void quickDemoLogin('patient')}
            >
              患者端快捷登录 · 王小明 (wangxm)
            </button>
            <button
              type="button"
              className="button secondary"
              disabled={loading}
              onClick={() => void quickDemoLogin('nurse')}
            >
              护士端快捷登录 · nurse_demo
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
