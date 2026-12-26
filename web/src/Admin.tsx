import { useContext, useEffect, useState, type FormEvent } from 'react'
import {
  BookOpen,
  ClipboardList,
  Database,
  Download,
  LayoutDashboard,
  RefreshCw,
  Settings2,
  SquareCheckBig,
  Users,
} from 'lucide-react'
import { api, date, post, url, useLoad } from './api'
import { ErrorLine, Modal, Notify, Pending, useAction } from './Shared'
import { canManage, courseNo, type Course, type Roster, type User } from './types'
import { Account, ImportStudents, Settings, System } from './Settings'
import { ImportReviews, ReviewDialog } from './Review'

function Dashboard({ courses, selected, rows }: { courses: Course[]; selected: Course; rows: Roster[] }) {
  const depts = Array.from(new Set(rows.map((r) => r.department))).sort()
  const rate = (n: number, d: number) => (d ? ((100 * n) / d).toFixed(1) + '%' : '—')
  const active = rows.filter((r) => r.activated).length
  const expected = courses.reduce((n, c) => n + (c.stats?.expected || 0), 0)
  const done = courses.reduce((n, c) => n + (c.stats?.submitted || 0), 0)
  return (
    <>
      <section className="panel stack">
        <div className="between">
          <h2>课程进度</h2>
          <span>
            累计 {done} / {expected} 份 · {rate(done, expected)}
          </span>
        </div>
        {courses.map((c) => (
          <div className="stack gap-2" key={c.id}>
            <div className="between">
              <span>{c.title}</span>
              <span>
                {c.stats?.submitted || 0} / {c.stats?.expected || 0}
              </span>
            </div>
            <progress className="w-full" value={c.stats?.submitted || 0} max={c.stats?.expected || 1} />
          </div>
        ))}
        <small>按每人每课最后一次正式提交统计，已交包含待补交。模拟练习不纳入统计。</small>
      </section>
      <section className="panel stack">
        <div className="between">
          <h2>{selected.title} · 部门进度</h2>
          <span>
            已激活 {active} / {rows.length}
          </span>
        </div>
        <div className="table">
          <table>
            <thead>
              <tr>
                {['部门', '应交', '已交', '未交', '待补交', '有效', '提交率'].map((t) => (
                  <th key={t}>{t}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {depts.map((dep) => {
                const list = rows.filter((r) => r.department === dep)
                const sent = list.filter((r) => r.submission_id)
                return (
                  <tr key={dep}>
                    <td>{dep || '未设置'}</td>
                    <td>{list.length}</td>
                    <td>{sent.length}</td>
                    <td>{list.length - sent.length}</td>
                    <td>{list.filter((r) => r.status === '待补交').length}</td>
                    <td>{list.filter((r) => r.status === '有效').length}</td>
                    <td>{rate(sent.length, list.length)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}

type Props = { user: User; courses: Course[]; refresh: () => void }
type BatchProps = { c: Course; selected: Roster[]; close: () => void; refresh: () => void; mode: string }
function Batch({ c, selected, close, refresh, mode }: BatchProps) {
  const staff = useLoad<User[]>(mode === '分配助教' ? '/staff' : null)
  const { busy, error, run } = useAction()
  const notify = useContext(Notify)
  const ids = selected.map((r) => r.submission_id).filter(Boolean)
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const fields = new FormData(e.currentTarget)
    const student_ids = selected.map((r) => r.id)
    const path = '/courses/' + c.id
    run(async () => {
      if (mode === '分配助教')
        await post(path + '/assign', { student_ids, assistant_id: fields.get('assistant_id') })
      else if (mode === '调整期限')
        await post(path + '/extend', {
          student_ids,
          deadline: fields.get('deadline') + ':59+08:00',
          reason: fields.get('reason'),
        })
      else await post('/publish', { ids, published: mode === '发布建议' })
      notify(mode + '成功')
      refresh()
      close()
    })
  }
  return (
    <Modal title={mode + ' · ' + c.title} close={close}>
      <p>
        已选 {selected.length} 人 ·{' '}
        {selected
          .slice(0, 6)
          .map((r) => r.name)
          .join('、')}
        {selected.length > 6 ? '等' : ''}
      </p>
      <form className="stack" onSubmit={submit}>
        {mode === '分配助教' ? (
          staff.data ? (
            <label>
              选择助教
              <select name="assistant_id" required>
                <option value="">请选择</option>
                {staff.data
                  .filter((s) => s.roles.includes('assistant'))
                  .map((s) => (
                    <option value={s.id} key={s.id}>
                      {s.name}
                    </option>
                  ))}
              </select>
            </label>
          ) : (
            <Pending {...staff} />
          )
        ) : mode === '调整期限' ? (
          <>
            <label>
              新截止时间（北京时间，包含所选分钟）
              <input name="deadline" type="datetime-local" required />
            </label>
            <label>
              顺延原因或补交说明
              <textarea name="reason" required maxLength={500} />
            </label>
            <label className="row">
              <input type="checkbox" required />
              已取得双方确认，并已核对适用范围
            </label>
          </>
        ) : (
          <p className="warning">
            本次将对 {ids.length} 份已交作业{mode}。学员只能查看已发布的改进建议。
          </p>
        )}
        <ErrorLine text={error} />
        <button className="primary" disabled={busy}>
          确认{mode}
        </button>
      </form>
    </Modal>
  )
}

type ListProps = Props & { rows: Roster[]; c: Course; mode: string }
function List({ rows, c, user, courses, refresh, mode }: ListProps) {
  const [query, search] = useState('')
  const [filter, choose] = useState('全部')
  const [selected, setIds] = useState<string[]>([])
  const [action, batch] = useState('')
  const [account, edit] = useState<Roster>()
  const [review, inspect] = useState<Roster>()
  const [page, goto] = useState(0)
  const manage = canManage(user)
  const admin = user.roles.includes('admin')
  const assignments = mode === '作业管理'
  const evaluations = mode === '评价管理'
  const assistant = user.roles.includes('assistant')
  const canRead = (r: Roster) => r.id !== user.id && (manage || (assistant && r.assistant_id === user.id))
  const visible = rows.filter((r) => {
    if (
      query.trim() &&
      ![r.name, r.login, r.department, r.position]
        .join(' ')
        .toLowerCase()
        .includes(query.trim().toLowerCase())
    )
      return false
    switch (filter) {
      case '全部':
        return true
      case '已交':
        return !!r.submission_id
      case '未交':
        return !r.submission_id
      case '未激活':
        return !r.activated
      case '已发布':
        return !!r.published
      case '未发布':
        return r.submission_id && !r.published
      default:
        return r.status === filter
    }
  })
  const checked = visible.filter((r) => selected.includes(r.id))
  const pageSize = 25
  const maxPage = Math.max(Math.ceil(visible.length / pageSize) - 1, 0)
  const current = Math.min(page, maxPage)
  const slice = visible.slice(current * pageSize, (current + 1) * pageSize)
  const showSelection = manage && (assignments || evaluations)
  function reset() {
    setIds([])
    goto(0)
  }
  return (
    <>
      <section className="panel stack">
        <div className="between">
          <h2>
            {c.title} · {mode === '数据看板' ? '提交明细' : mode === '学员管理' ? '参训名单' : mode}
          </h2>
          <span className="muted">{visible.length} 人</span>
        </div>
        <div className="row">
          <input
            type="search"
            className="grow w-auto"
            placeholder="搜索姓名、工号、部门或岗位"
            aria-label="搜索名单"
            value={query}
            onChange={(e) => {
              search(e.target.value)
              reset()
            }}
          />
          <select
            className="w-auto"
            aria-label="筛选状态"
            value={filter}
            onChange={(e) => {
              choose(e.target.value)
              reset()
            }}
          >
            {[
              '全部',
              '未激活',
              '已交',
              '未交',
              '待补交',
              '待核验',
              '有效',
              '无效',
              ...(evaluations ? ['已发布', '未发布'] : []),
            ].map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
          {(manage || user.roles.includes('manager')) && (
            <a className="button" href={url('/roster.csv?k=' + c.id)}>
              <Download size={15} />
              导出本课全名单
            </a>
          )}
        </div>
        {showSelection && (
          <div className="between">
            <button
              className="text"
              disabled={!visible.length}
              onClick={() => setIds(checked.length === visible.length ? [] : visible.map((r) => r.id))}
            >
              {checked.length && checked.length === visible.length ? '取消全选' : '全选筛选结果'}（已选{' '}
              {checked.length}）
            </button>
            <div className="row">
              {(assignments ? ['分配助教', '调整期限'] : ['发布建议', '撤回建议']).map((t) => (
                <button
                  key={t}
                  disabled={!checked.length || (evaluations && !checked.some((r) => r.submission_id))}
                  onClick={() => batch(t)}
                >
                  {t}
                </button>
              ))}
            </div>
          </div>
        )}
        <div className="table">
          <table>
            <thead>
              <tr>
                {showSelection && <th>选择</th>}
                <th>学员 / 工号</th>
                <th>部门 / 岗位</th>
                <th>账号</th>
                <th>作业状态</th>
                <th>提交时间</th>
                {assignments && <th>个人截止时间</th>}
                {evaluations && <th>改进建议</th>}
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {slice.map((r) => (
                <tr key={r.id}>
                  {showSelection && (
                    <td>
                      <input
                        type="checkbox"
                        aria-label={'选择 ' + r.login}
                        checked={selected.includes(r.id)}
                        onChange={(e) =>
                          setIds(
                            e.target.checked ? [...selected, r.id] : selected.filter((id) => id !== r.id),
                          )
                        }
                      />
                    </td>
                  )}
                  <td>
                    {r.name}
                    <small className="block">{r.login}</small>
                  </td>
                  <td>
                    {r.department || '—'}
                    <small className="block">{r.position}</small>
                  </td>
                  <td>{r.activated ? '已激活' : '未激活'}</td>
                  <td>
                    <span className={'tag ' + (r.status === '待补交' ? 'warn' : r.submission_id ? 'ok' : '')}>
                      {r.status || '未交'}
                    </span>
                    {r.version ? <small className="block">第 {r.version} 版</small> : null}
                  </td>
                  <td>{date(r.submitted_at)}</td>
                  {assignments && (
                    <td>
                      {date(r.deadline)}
                      {r.assistant_id && <small className="block">已分配助教</small>}
                    </td>
                  )}
                  {evaluations && <td>{r.published ? '已发布' : '未发布'}</td>}
                  <td>
                    {admin && mode === '学员管理' && r.id !== user.id ? (
                      <button className="text" onClick={() => edit(r)}>
                        账号设置
                      </button>
                    ) : r.submission_id && canRead(r) ? (
                      <button className="text" onClick={() => inspect(r)}>
                        查看作业
                      </button>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!slice.length && <small>暂无符合条件的记录</small>}
        {maxPage > 0 && (
          <div className="row self-end">
            <button disabled={!current} onClick={() => goto(current - 1)}>
              上一页
            </button>
            <span>
              {current + 1} / {maxPage + 1}
            </span>
            <button disabled={current === maxPage} onClick={() => goto(current + 1)}>
              下一页
            </button>
          </div>
        )}
      </section>
      {action && (
        <Batch
          c={c}
          selected={checked}
          close={() => {
            batch('')
            setIds([])
          }}
          mode={action}
          refresh={refresh}
        />
      )}
      {account && (
        <Account student={account} courses={courses} close={() => edit(undefined)} refresh={refresh} />
      )}
      {review && (
        <ReviewDialog
          student={review}
          c={c}
          edit={manage}
          close={() => inspect(undefined)}
          refresh={refresh}
        />
      )}
    </>
  )
}

const tabs = [
  { label: '数据看板', icon: LayoutDashboard },
  { label: '学员管理', icon: Users },
  { label: '课程管理', icon: BookOpen },
  { label: '作业管理', icon: ClipboardList },
  { label: '评价管理', icon: SquareCheckBig },
  { label: '数据中心', icon: Database },
  { label: '系统管理', icon: Settings2 },
]

function useSnapshot() {
  const [id, setId] = useState('')
  const [status, setStatus] = useState('')
  const { busy, error, run, setError } = useAction()
  useEffect(() => {
    if (!id || status !== 'queued') return
    const controller = new AbortController()
    let timer: number
    async function poll() {
      try {
        const result = await api<{ status: string; error?: string }>(
          '/snapshots/' + id,
          'GET',
          undefined,
          controller.signal,
        )
        if (controller.signal.aborted) return
        if (result.status === 'done') setStatus('done')
        else if (result.status === 'failed' || result.status === 'expired') {
          setStatus('failed')
          setError(
            result.error ||
              (result.status === 'expired' ? '快照已过期，请重新生成。' : '快照任务失败，请检查后台任务。'),
          )
        } else timer = window.setTimeout(poll, 2000)
      } catch (e) {
        if (controller.signal.aborted) return
        setStatus('paused')
        setError((e as Error).message)
      }
    }
    timer = window.setTimeout(poll, 2000)
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [id, status])
  function start() {
    if (!confirm('确认生成本机联测项目快照？请妥善保管导出文件。')) return
    run(async () => {
      const next = await post<{ id: string }>('/snapshots', {})
      setId(next.id)
      setStatus('queued')
    })
  }
  return (
    <div className="stack gap-2">
      <div className="row">
        <button disabled={busy || status === 'queued'} onClick={start}>
          {busy ? '正在请求…' : status === 'queued' ? '正在生成快照…' : id ? '重新生成快照' : '生成 ZIP 快照'}
        </button>
        {status === 'paused' && (
          <button
            onClick={() => {
              setError('')
              setStatus('queued')
            }}
          >
            继续查询
          </button>
        )}
        {status === 'done' && (
          <a className="button" href={url('/snapshots/' + id + '/download')}>
            <Download size={16} />
            下载 ZIP 快照
          </a>
        )}
      </div>
      {id && <small>任务编号　{id}。快照完成后请在 24 小时内下载。</small>}
      <ErrorLine text={error} />
    </div>
  )
}

export function Admin({ user, courses, refresh }: Props) {
  const [page, open] = useState('数据看板')
  const [id, select] = useState(courses[0]?.id)
  const c = courses.find((c) => c.id === id) || courses[0]
  const roster = useLoad<Roster[]>(c ? '/roster?k=' + c.id : null)
  const admin = user.roles.includes('admin')
  const snapshot = useSnapshot()
  const manage = canManage(user)
  const reload = () => {
    roster.reload()
    refresh()
  }
  const show = (t: string) => admin || (t === '评价管理' ? manage : !['数据中心', '系统管理'].includes(t))
  if (!c) return <p>当前项目暂无课程。</p>
  return (
    <div className="admin">
      <aside>
        {tabs
          .filter((t) => show(t.label))
          .map((t) => (
            <button
              key={t.label}
              className={page === t.label ? 'active' : ''}
              onClick={() => {
                open(t.label)
                reload()
              }}
            >
              <t.icon size={17} />
              {t.label}
            </button>
          ))}
      </aside>
      <div className="stack min-w-0">
        <div className="between">
          <h1>{page}</h1>
          {!['数据中心', '系统管理'].includes(page) && (
            <div className="row">
              <select
                className="w-auto"
                value={id}
                onChange={(e) => select(Number(e.target.value))}
                aria-label="选择课程"
              >
                {courses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {courseNo(c.id)} · {c.title}
                  </option>
                ))}
              </select>
              <button className="icon" title="刷新" aria-label="刷新" onClick={reload}>
                <RefreshCw size={16} />
              </button>
            </div>
          )}
        </div>
        {page === '系统管理' ? (
          <System user={user} />
        ) : page === '数据中心' ? (
          <section className="panel stack">
            <h2>项目数据快照</h2>
            <p>包含原始作业和内部资料，限授权环境使用。下载不会将数据发送给外部模型。</p>
            {snapshot}
            <h3>课程进度报表</h3>
            {courses.map((x) => (
              <a key={x.id} href={url('/roster.csv?k=' + x.id)}>
                {x.title} · 名单 CSV
              </a>
            ))}
          </section>
        ) : page === '课程管理' ? (
          <Settings c={c} edit={manage} refresh={refresh} />
        ) : roster.data ? (
          <>
            {page === '数据看板' && <Dashboard courses={courses} selected={c} rows={roster.data} />}
            {page === '学员管理' && admin && <ImportStudents refresh={reload} />}
            {page === '评价管理' && manage && <ImportReviews refresh={reload} />}
            <List
              key={page + c.id}
              mode={page}
              c={c}
              user={user}
              courses={courses}
              refresh={reload}
              rows={roster.data}
            />
          </>
        ) : (
          <Pending {...roster} />
        )}
      </div>
    </div>
  )
}
