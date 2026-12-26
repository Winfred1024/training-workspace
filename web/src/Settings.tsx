import { useContext, useState, type FormEvent } from 'react'
import { Download, Plus, Trash2 } from 'lucide-react'
import { date, post, request, saveResponse, size, url, useLoad } from './api'
import { ErrorLine, Modal, Notify, Pending, useAction } from './Shared'
import { Materials } from './Student'
import { courseNo, roles, type Course, type Resource, type Roster, type User } from './types'

function ResourceForm({
  course,
  items,
  refresh,
}: {
  course?: Course
  items: Resource[]
  refresh: () => void
}) {
  const [rows, set] = useState(items)
  const { busy, error, run } = useAction()
  const notify = useContext(Notify)
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const body = Object.fromEntries(new FormData(e.currentTarget))
    if (
      course &&
      !course.published &&
      body.published &&
      !confirm('发布后，学员可以正式提交作业。确认已到课后发布时间？')
    )
      return
    run(async () => {
      if (course)
        await post('/courses/' + course.id + '/settings', {
          published: !!body.published,
          replay: body.replay,
          resources: rows,
        })
      else await post('/resources', { resources: rows })
      notify('设置已保存')
      refresh()
    })
  }
  async function upload(file: File) {
    const data = new FormData()
    data.append('file', file)
    const next = await post<Resource>('/resources/upload?course_id=' + (course?.id || 0), data)
    set((current) => [...current, next])
  }
  return (
    <form className="stack" onSubmit={submit}>
      {course && (
        <>
          <div className="between">
            <div>
              <b>{course.title}</b>
              <p className="muted mt-1">发布后开放正式提交 · {date(course.deadline)} 截止</p>
            </div>
            <label className="row">
              <input type="checkbox" name="published" defaultChecked={course.published} />
              已发布作业
            </label>
          </div>
          <label>
            课程回看链接
            <input
              type="text"
              inputMode="url"
              name="replay"
              defaultValue={course.replay || ''}
              placeholder="主办方提供的内部录像网址"
            />
            <small>
              以 /api/preview/ 开头的是本机测试入口。可清空或替换为主办方提供的 HTTP(S) 回看链接，然后保存。
            </small>
          </label>
          <details>
            <summary>查看作业要求 · 表单版本 {course.version}</summary>
            <div className="stack gap-1 mt-2">
              {Object.entries(course.schema.properties).map(([k, f]) => (
                <small key={k}>
                  {f.title} · {course.schema.required.includes(k) ? '必填' : '选填'}
                </small>
              ))}
              {course.uploads.map((f) => (
                <small key={f.key}>
                  {f.title} · {f.required ? '必交' : '选交'}（{f.accept}）
                </small>
              ))}
            </div>
          </details>
        </>
      )}
      <h3>{course ? '课程资料' : '公共工具箱'}</h3>
      {rows.map((item, i) => (
        <div className="flex gap-2 items-end flex-wrap" key={i}>
          {(['kind', 'title', 'url'] as const).map((k, j) => (
            <label key={k} className={j === 0 ? 'w-24' : 'flex-1 min-w-40'}>
              {['类型', '标题', '访问地址'][j]}
              <input
                value={item[k]}
                required
                onChange={(e) => set(rows.map((r, n) => (i === n ? { ...r, [k]: e.target.value } : r)))}
              />
            </label>
          ))}
          <button
            className="icon mb-1"
            type="button"
            aria-label="移除资料"
            onClick={() => set(rows.filter((_, n) => i !== n))}
          >
            <Trash2 size={15} />
          </button>
        </div>
      ))}
      <div className="between">
        <div className="row">
          <button type="button" onClick={() => set([...rows, { kind: '资料', title: '', url: '' }])}>
            <Plus size={16} />
            添加链接
          </button>
          <label className="button">
            上传资料
            <input
              className="sr-only"
              type="file"
              disabled={busy}
              onChange={(e) => {
                const f = e.target.files?.[0]
                e.target.value = ''
                if (f) run(() => upload(f))
              }}
            />
          </label>
        </div>
        <button className="primary" disabled={busy}>
          保存设置
        </button>
      </div>
      <small>链接与附件修改需要保存后才会生效。</small>
      <ErrorLine text={error} />
    </form>
  )
}

export function Settings({ c, refresh, edit }: { c: Course; refresh: () => void; edit: boolean }) {
  const tools = useLoad<Resource[]>('/resources')
  return (
    <>
      <section className="panel">
        {edit ? (
          <ResourceForm key={c.id} course={c} items={c.resources} refresh={refresh} />
        ) : (
          <div className="stack">
            <h2>{c.title}</h2>
            <p>
              {c.published ? '已发布' : '未发布'} · 截止 {date(c.deadline)}
            </p>
            <Materials items={c.resources} />
          </div>
        )}
      </section>
      <section className="panel">
        {tools.data ? (
          edit ? (
            <ResourceForm items={tools.data} refresh={tools.reload} />
          ) : (
            <Materials items={tools.data} />
          )
        ) : (
          <Pending {...tools} />
        )}
      </section>
    </>
  )
}

export function ImportStudents({ refresh }: { refresh: () => void }) {
  const { busy, error, run } = useAction()
  const notify = useContext(Notify)
  async function upload(file: File) {
    if (!confirm('确认导入虚构学员名单并创建账号？请妥善保管下载的激活码表。')) return
    const data = new FormData()
    data.append('file', file)
    await saveResponse(await request('/import', 'POST', data), '联测账号发放表.xlsx')
    notify('导入完成，请查收账号发放表')
    refresh()
  }
  return (
    <div className="panel stack gap-2">
      <div className="between">
        <h2>批量开通账号</h2>
        <div className="row gap-4">
          <a href={url('/template.xlsx')} className="row">
            <Download size={16} />
            下载 Excel 模板
          </a>
          <label className="button">
            导入 Excel 名单
            <input
              type="file"
              className="sr-only"
              disabled={busy}
              accept=".xlsx"
              onChange={(e) => {
                const f = e.target.files?.[0]
                e.target.value = ''
                if (f) run(() => upload(f))
              }}
            />
          </label>
        </div>
      </div>
      <small>导入成功后自动下载激活码表。仅可使用联测名单，请勿上传真实员工资料。</small>
      <ErrorLine text={error} />
    </div>
  )
}

type Staff = Pick<User, 'name' | 'roles' | 'id'>
function Roles({ member, refresh }: { member: Staff; refresh: () => void }) {
  const { busy, error, run } = useAction()
  const notify = useContext(Notify)
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const next = new FormData(e.currentTarget).getAll('roles')
    if (!confirm('确认修改 ' + member.name + ' 的角色？此操作将改变其数据可见范围。')) return
    run(async () => {
      await post('/students/' + member.id + '/roles', { roles: next })
      notify('角色已更新')
      refresh()
    })
  }
  return (
    <form className="stack" onSubmit={submit}>
      <div className="row gap-4">
        {Object.entries(roles).map(([r, label]) => (
          <label className="row" key={r}>
            <input type="checkbox" name="roles" value={r} defaultChecked={member.roles.includes(r)} />
            {label}
          </label>
        ))}
      </div>
      <ErrorLine text={error} />
      <button className="self-start" disabled={busy}>
        保存角色
      </button>
    </form>
  )
}

export function Account({
  student,
  courses,
  close,
  refresh,
}: {
  student: Roster
  courses: Course[]
  close: () => void
  refresh: () => void
}) {
  const staff = useLoad<Staff[]>('/staff')
  const [code, setCode] = useState('')
  const { busy, error, run } = useAction()
  const notify = useContext(Notify)
  function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const next = new FormData(e.currentTarget).getAll('courses').map(Number)
    run(async () => {
      await post('/students/' + student.id + '/courses', { courses: next })
      notify('课程权限已更新')
      refresh()
      close()
    })
  }
  async function reset() {
    if (!confirm('确认重置 ' + student.name + ' 的密码？旧密码将立即失效，请单独保存新的激活码。')) return
    const { code } = await post<{ code: string }>('/students/' + student.id + '/reset', {})
    setCode(code)
    refresh()
  }
  return (
    <Modal title={student.name + ' · ' + student.login} close={close}>
      <h3>参训课程</h3>
      <form className="stack" onSubmit={save}>
        <div className="row gap-4">
          {courses.map((c) => (
            <label className="row" key={c.id}>
              <input
                type="checkbox"
                value={c.id}
                name="courses"
                defaultChecked={student.courses.includes(c.id)}
              />
              {courseNo(c.id)}
            </label>
          ))}
        </div>
        <button disabled={busy} className="self-start">
          保存课程权限
        </button>
      </form>
      <h3>账号角色</h3>
      {staff.data ? (
        <Roles
          member={staff.data.find((s) => s.id === student.id) || { ...student, roles: ['student'] }}
          refresh={() => {
            staff.reload()
            refresh()
          }}
        />
      ) : (
        <Pending {...staff} />
      )}
      <h3>登录凭据</h3>
      {code ? (
        <div className="warning">
          请单独保存一次性激活码　<strong>{code}</strong>
        </div>
      ) : (
        <button className="self-start" onClick={() => run(reset)} disabled={busy}>
          重置密码并生成激活码
        </button>
      )}
      <ErrorLine text={error} />
    </Modal>
  )
}

type Audit = { created_at: string; actor: string; action: string; target: string }
type Job = { id: string; kind: string; status: string; attempts: number; error: string; created_at: string }
type Backup = { name: string; size: number; created_at: string }
export function System({ user }: { user: User }) {
  const audits = useLoad<Audit[]>('/audit')
  const jobs = useLoad<Job[]>('/jobs')
  const staff = useLoad<Staff[]>('/staff')
  const backups = useLoad<Backup[]>('/backups')
  return (
    <>
      <div className="panel stack">
        <h2>项目成员权限</h2>
        {staff.data ? (
          staff.data.map((s) => (
            <details key={s.id}>
              <summary>
                {s.name}
                <small>{s.roles.map((r) => roles[r]).join(' / ')}</small>
              </summary>
              <div className="pt-3">
                {s.id === user.id ? <p>无法调整自己的角色。</p> : <Roles member={s} refresh={staff.reload} />}
              </div>
            </details>
          ))
        ) : (
          <Pending {...staff} />
        )}
      </div>
      <div className="panel stack">
        <div className="between">
          <h2>本机备份</h2>
          <button onClick={backups.reload}>刷新</button>
        </div>
        {backups.data ? (
          backups.data.length ? (
            backups.data.map((b) => (
              <div className="between" key={b.name}>
                <span>{b.name}</span>
                <small>
                  {date(b.created_at)} · {size(b.size)}
                </small>
              </div>
            ))
          ) : (
            <small>暂无备份记录</small>
          )
        ) : (
          <Pending {...backups} />
        )}
        <small>备份与恢复通过本机运维脚本执行。请先恢复到独立库核验。</small>
      </div>
      <div className="panel stack">
        <div className="between">
          <h2>后台任务</h2>
          <button onClick={jobs.reload}>刷新</button>
        </div>
        {jobs.data ? (
          <div className="table">
            <table>
              <thead>
                <tr>
                  <th>创建时间</th>
                  <th>任务</th>
                  <th>状态</th>
                  <th>尝试次数</th>
                  <th>异常</th>
                </tr>
              </thead>
              <tbody>
                {jobs.data.map((j) => (
                  <tr key={j.id}>
                    <td>{date(j.created_at)}</td>
                    <td>{j.kind}</td>
                    <td>{j.status}</td>
                    <td>{j.attempts}</td>
                    <td>{j.error || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!jobs.data.length && <small>暂无任务</small>}
          </div>
        ) : (
          <Pending {...jobs} />
        )}
      </div>
      <div className="panel stack">
        <div className="between">
          <h2>操作日志</h2>
          <button onClick={audits.reload}>刷新</button>
        </div>
        {audits.data ? (
          <div className="table">
            <table>
              <thead>
                <tr>
                  <th>时间</th>
                  <th>账号</th>
                  <th>操作</th>
                  <th>对象</th>
                </tr>
              </thead>
              <tbody>
                {audits.data.map((e, i) => (
                  <tr key={i}>
                    <td>{date(e.created_at)}</td>
                    <td>{e.actor}</td>
                    <td>{e.action}</td>
                    <td>{e.target}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Pending {...audits} />
        )}
      </div>
    </>
  )
}
