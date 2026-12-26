import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowRight, LogOut, LoaderCircle } from 'lucide-react'
import { api, ApiError, post, useLoad } from './api'
import { ErrorLine, Notice, Notify, Pending, useAction } from './Shared'
import { roles, type Course, type User } from './types'
import { Student } from './Student'
import { Admin } from './Admin'
import './style.css'

function Brand() {
  return (
    <div className="row brand">
      <span>学</span>学习空间<span className="sep"></span>AI 实战训练营
    </div>
  )
}

function Login({ done }: { done: (u: User) => void }) {
  const [activate, setActivate] = useState(false)
  const { run, busy, error, setError } = useAction()
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const fd = new FormData(e.currentTarget)
    const body = { login: String(fd.get('login')).trim(), password: String(fd.get('password')) }
    if (activate && body.password !== fd.get('confirm')) return setError('两次密码不一致')
    run(async () =>
      done(
        activate
          ? await post<User>('/activate', { ...body, code: String(fd.get('code')).trim() })
          : await post<User>('/login', body),
      ),
    )
  }
  return (
    <div className="auth">
      <section className="auth-card stack">
        <Brand />
        <div className="mt-4">
          <h1>{activate ? '激活培训账号' : '登录培训平台'}</h1>
          <p className="muted mt-1">
            {activate ? '使用内部发放的一次性激活码设置密码。' : '首次使用请先激活账号。'}
          </p>
        </div>
        <form key={String(activate)} className="stack" onSubmit={submit}>
          <label>
            账号
            <input name="login" required autoComplete="username" placeholder="工号或培训账号" />
          </label>
          {activate && (
            <label>
              一次性激活码
              <input name="code" required autoComplete="one-time-code" />
            </label>
          )}
          <label>
            {activate ? '设置密码' : '密码'}
            <input
              name="password"
              type="password"
              required
              minLength={activate ? 10 : undefined}
              placeholder={activate ? '至少 10 个字符' : '请输入密码'}
              autoComplete={activate ? 'new-password' : 'current-password'}
            />
          </label>
          {activate && (
            <label>
              确认密码
              <input name="confirm" type="password" required minLength={10} autoComplete="new-password" />
            </label>
          )}
          <ErrorLine text={error} />
          <button className="primary large" disabled={busy}>
            {busy ? <LoaderCircle className="spin" size={17} /> : activate ? '激活并登录' : '登录'}
            <ArrowRight size={17} />
          </button>
        </form>
        <button
          className="text"
          disabled={busy}
          onClick={() => {
            setError('')
            setActivate(!activate)
          }}
        >
          {activate ? '返回登录' : '首次使用，激活账号'}
        </button>
        <small className="text-center">忘记密码或未收到激活码，请联系培训管理员。</small>
      </section>
      <small>本机联测环境 · 仅使用虚构数据</small>
    </div>
  )
}

function Workspace({ user, signout }: { user: User; signout: () => void }) {
  const [mode, setMode] = useState(user.roles.includes('student') ? 'student' : 'admin')
  const courses = useLoad<Course[]>('/courses')
  const { run, busy, error } = useAction()
  const both = user.roles.includes('student') && user.roles.length > 1
  const [message, notify] = useState('')
  const close = useCallback(() => notify(''), [])
  return (
    <Notify.Provider value={notify}>
      <header>
        <div className="shell between">
          <Brand />
          <div className="row">
            <span className="tag warn">本机联测</span>
            {both && (
              <button
                className="text"
                onClick={() => {
                  if (confirm('确认切换工作区？未保存内容将丢失。')) {
                    setMode(mode === 'admin' ? 'student' : 'admin')
                    courses.reload()
                  }
                }}
              >
                {mode === 'admin' ? '学员中心' : '管理后台'}
              </button>
            )}
            <span>
              {user.name} <small>{user.roles.map((r) => roles[r]).join(' / ')}</small>
            </span>
            <button
              className="icon"
              title="退出登录"
              aria-label="退出登录"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  if (!confirm('确认退出登录？请确保已保存草稿。')) return
                  await post('/logout', {})
                  signout()
                })
              }
            >
              <LogOut size={17} />
            </button>
          </div>
        </div>
      </header>
      <ErrorLine text={error} />
      <main className="shell">
        {!courses.data ? (
          <Pending {...courses} />
        ) : mode === 'student' ? (
          <Student courses={courses.data} user={user} refresh={courses.reload} />
        ) : (
          <Admin courses={courses.data} user={user} refresh={courses.reload} />
        )}
      </main>
      <footer className="shell">仅限本机虚构数据联测　·　时间均为北京时间</footer>
      {message && <Notice message={message} close={close} />}
    </Notify.Provider>
  )
}

function App() {
  const [user, set] = useState<User | null>()
  const [error, setError] = useState('')
  useEffect(() => {
    function signout() {
      set(null)
    }
    window.addEventListener('auth-lost', signout)
    api<User>('/me')
      .then(set)
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) set(null)
        else setError(e.message)
      })
    return () => window.removeEventListener('auth-lost', signout)
  }, [])
  if (user === undefined) return <Pending error={error} reload={() => location.reload()} />
  if (!user) return <Login done={set} />
  return <Workspace user={user} signout={() => set(null)} />
}

createRoot(document.getElementById('root')!).render(<App />)
