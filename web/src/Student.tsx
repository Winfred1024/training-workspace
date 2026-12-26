import { useContext, useEffect, useRef, useState, type FormEvent } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  CalendarDays,
  CheckCircle2,
  ChevronDown,
  Clock,
  FolderOpen,
  Video,
} from 'lucide-react'
import { date, post, size, useLoad } from './api'
import { ErrorLine, External, Notify, Pending, useAction } from './Shared'
import { FileLine, UploadBox } from './Upload'
import {
  courseNo,
  type Course,
  type Draft,
  type Resource,
  type Submission,
  type User,
  type Work,
} from './types'

export function Materials({ items }: { items: Resource[] }) {
  return (
    <div className="stack gap-2">
      {items.length ? (
        items.map((r, i) => (
          <div key={i} className="row">
            <span className="tag">{r.kind || '资料'}</span>
            <External href={r.url}>{r.title}</External>
          </div>
        ))
      ) : (
        <p className="muted">暂未添加资料。</p>
      )}
    </div>
  )
}

export function Answers({ s, c }: { s: Submission; c: Course }) {
  return (
    <div className="stack">
      {Object.entries(s.answers)
        .filter(([, v]) => v)
        .map(([k, v]) => (
          <div key={k}>
            <div className="label">{c.schema.properties[k]?.title || k}</div>
            <div className="pre mt-1">
              {/^https?:\/\/\S+$/i.test(v) ? <External href={v}>{v}</External> : v}
            </div>
          </div>
        ))}
      {s.files.map((f) => (
        <div key={f.id}>
          <small>{c.uploads.find((field) => field.key === f.field)?.title || f.field}</small>
          <FileLine file={f} />
        </div>
      ))}
    </div>
  )
}

function Advice({ text }: { text?: string }) {
  return text ? (
    <div className="advice">
      <b>改进建议</b>
      <p className="pre mt-1">{text}</p>
    </div>
  ) : null
}

function History({ c, versions }: { c: Course; versions: Submission[] }) {
  if (!versions.length) return null
  return (
    <section className="panel stack">
      <h2>提交回执与历史版本</h2>
      {versions.map((s, i) => (
        <div key={s.id} className="history stack">
          <div className="between">
            <div className="row">
              <CheckCircle2 size={17} color="var(--ok)" />
              <b>第 {s.version} 版</b>
              {i === 0 && <span className="tag ok">最新提交</span>}
            </div>
            <span>{date(s.submitted_at)}</span>
          </div>
          <small>回执编号　{s.receipt}</small>
          {s.status === '待补交' && <div className="warning">待补交　{s.reason}</div>}
          <Advice text={s.advice} />
          <details>
            <summary>
              查看内容及附件 <ChevronDown size={15} />
            </summary>
            <div className="pt-3">
              <Answers c={c} s={s} />
            </div>
          </details>
        </div>
      ))}
    </section>
  )
}

function Assignment({
  c,
  mock,
  back,
  refresh,
}: {
  c: Course
  mock: boolean
  back: () => void
  refresh: () => void
}) {
  const work = useLoad<Work>('/courses/' + c.id + '/work?mock=' + mock)
  const dirty = useRef(false)
  const [receipt, received] = useState<Submission>()
  useEffect(() => {
    window.scrollTo(0, 0)
    const leave = (e: BeforeUnloadEvent) => {
      if (dirty.current) e.preventDefault()
    }
    window.addEventListener('beforeunload', leave)
    return () => window.removeEventListener('beforeunload', leave)
  }, [])
  const [editing, edit] = useState(false)
  const data = work.data
  const latest = data?.versions[0]
  const submitted = receipt || latest
  const saved = !!data?.draft && (Object.keys(data.draft.answers).length > 0 || data.draft.files.length > 0)
  return (
    <div className="work stack">
      <button
        className="text self-start"
        onClick={() => {
          if (!dirty.current || confirm('有文件正在上传或草稿未保存，仍要返回吗？')) back()
        }}
      >
        <ArrowLeft size={16} />
        返回课程
      </button>
      <div>
        <h1>
          {c.title} · {mock ? '模拟提交' : '课程作业'}
        </h1>
        {mock ? (
          <div className="warning mt-3">此处仅供练习。模拟提交不会替代正式作业，也不会计入统计。</div>
        ) : (
          <p className="muted mt-2">
            提交截止于 {date(data?.deadline || c.deadline)}，以服务器正式接收时间为准。
          </p>
        )}
      </div>
      {!data ? (
        <Pending {...work} />
      ) : (
        <>
          {data.reason && <div className="warning">期限调整说明　{data.reason}</div>}
          {receipt && (
            <div className="advice" role="status">
              <b>
                {mock ? '模拟提交' : '正式提交'}成功 · 第 {receipt.version} 版
              </b>
              <p className="mt-1">回执编号　{receipt.receipt}</p>
              <p>
                {date(receipt.submitted_at)}　共 {receipt.files.length} 个附件
              </p>
            </div>
          )}
          {!data.open && (
            <div className="muted">{c.published ? '已截止，暂不能继续提交。' : '作业尚未发布。'}</div>
          )}
          {data.open &&
            (!submitted || editing ? (
              <Editor
                c={c}
                mock={mock}
                data={data}
                dirty={dirty}
                saved={saved}
                complete={(s) => {
                  dirty.current = false
                  received(s)
                  edit(false)
                  work.reload()
                  refresh()
                  window.scrollTo(0, 0)
                }}
              />
            ) : (
              <div className="between">
                <small>{saved ? '已有草稿，重新提交后才会生效。' : '以最后正式提交的版本为准。'}</small>
                <button
                  className="primary"
                  onClick={() => {
                    edit(true)
                    received(undefined)
                  }}
                  disabled={!!receipt && receipt.id !== latest?.id}
                >
                  {saved ? '继续编辑草稿' : '编辑并重新提交'}
                </button>
              </div>
            ))}
          <History
            c={c}
            versions={receipt && receipt.id !== latest?.id ? [receipt, ...data.versions] : data.versions}
          />
        </>
      )}
    </div>
  )
}

type Props = {
  c: Course
  mock: boolean
  data: Work
  dirty: { current: boolean }
  saved: boolean
  complete: (s: Submission) => void
}
function Editor({ c, mock, data, dirty, saved, complete }: Props) {
  const notify = useContext(Notify)
  const start = saved ? data.draft! : data.versions[0]
  const [draft, setDraft] = useState<Draft>(() => ({
    answers: start?.answers || {},
    files: start?.files || [],
  }))
  const [label, status] = useState(saved ? '已加载草稿' : start ? '已载入最新提交' : '填写后自动保存')
  const [saveError, warn] = useState('')
  const [uploading, upload] = useState(false)
  const { run, busy, error, setError } = useAction()
  const current = useRef(draft)
  const clean = useRef(draft)
  const key = useRef('')
  const queue = useRef(Promise.resolve())
  const timer = useRef<number>(undefined)
  const path = '/courses/' + c.id
  const payload = (d: Draft) => ({
    mock,
    answers: d.answers,
    file_ids: d.files.map((f) => f.id),
    schema_version: c.version,
  })
  function save(d: Draft) {
    status('正在保存…')
    const task = queue.current.then(async () => {
      await post(path + '/draft', payload(d))
      clean.current = d
      if (current.current === d) {
        status('草稿已保存')
        warn('')
      }
    })
    queue.current = task.catch((e) => {
      if (current.current === d) {
        status('自动保存失败')
        warn(e.message)
      }
    })
    return queue.current
  }
  function update(d: Draft) {
    key.current = ''
    current.current = d
    dirty.current = true
    setDraft(d)
    setError('')
    warn('')
    status('尚未保存')
    clearTimeout(timer.current)
    timer.current = window.setTimeout(() => save(d), 800)
  }
  useEffect(() => () => clearTimeout(timer.current), [])
  useEffect(() => {
    dirty.current = uploading || busy || current.current !== clean.current
  }, [uploading, busy, label, draft, dirty])
  const order = c.schema['x-order'] || c.schema.required
  const keys = Array.from(new Set([...order, ...Object.keys(c.schema.properties)]))
  const required = c.uploads.filter((u) => u.required && !draft.files.some((f) => f.field === u.key))
  function submit(e: FormEvent) {
    e.preventDefault()
    if (uploading || busy) return
    if (required.length) return setError('还需上传 ' + required.map((u) => u.title).join('、'))
    if (!mock && !confirm('确认正式提交本版作业？请先检查内容、附件及敏感信息。')) return
    run(async () => {
      clearTimeout(timer.current)
      await queue.current
      if (!key.current) key.current = crypto.randomUUID()
      const s = await post<Submission>(path + '/submit', { ...payload(draft), request_id: key.current })
      notify(mock ? '已完成模拟提交' : '作业提交成功')
      complete(s)
    })
  }
  return (
    <form className="stack" onSubmit={submit}>
      <section className="panel stack">
        <div className="between">
          <h2>作业内容</h2>
          <small>标 * 为必填项</small>
        </div>
        {keys.map((k) => {
          const f = c.schema.properties[k]
          if (!f) return null
          const attrs = {
            name: k,
            value: draft.answers[k] || '',
            disabled: busy,
            required: c.schema.required.includes(k),
            onChange: (e: { target: { value: string } }) =>
              update({ ...current.current, answers: { ...current.current.answers, [k]: e.target.value } }),
          }
          return (
            <label key={k}>
              {f.title} {attrs.required && <span className="required">*</span>}
              {f.description && <small className="block mt-1">{f.description}</small>}
              {f.enum ? (
                <select {...attrs}>
                  <option value="">请选择</option>
                  {f.enum.map((v) => (
                    <option key={v}>{v}</option>
                  ))}
                </select>
              ) : f.widget === 'textarea' ? (
                <textarea {...attrs} rows={4} maxLength={f.maxLength} minLength={f.minLength} />
              ) : (
                <input
                  {...attrs}
                  type={k === 'link' || f.format === 'uri' || f.widget === 'url' ? 'url' : 'text'}
                  maxLength={f.maxLength}
                  minLength={f.minLength}
                />
              )}
            </label>
          )
        })}
      </section>
      <section className="panel stack gap-6">
        <div className="between">
          <h2>作业附件</h2>
          <small>已添加 {size(draft.files.reduce((n, f) => n + f.size, 0))} / 100 MB</small>
        </div>
        <div className="info">
          每个文件不超过 50
          MB，上传中断后重新选择同一文件可继续。请先移除账号密码、密钥及真实员工信息。会话包仅选择与本次作业有关的记录。
        </div>
        {c.uploads.map((field) => (
          <UploadBox
            key={field.key}
            {...{
              field,
              mock,
              course: c.id,
              files: draft.files,
              locked: uploading || busy,
              onBusy: upload,
              onChange: (files) => update({ ...current.current, files }),
            }}
          />
        ))}
      </section>
      <section className="panel stack">
        <ErrorLine text={error || saveError} />
        <div className="between">
          <span role="status" className="muted">
            {uploading ? '附件上传中…' : label}
          </span>
          <div className="row">
            <button
              type="button"
              disabled={uploading || busy}
              onClick={() => {
                clearTimeout(timer.current)
                save(draft)
              }}
            >
              保存草稿
            </button>
            <button className="primary" disabled={uploading || busy}>
              {busy ? '正在提交…' : mock ? '模拟提交' : data.versions.length ? '重新正式提交' : '正式提交'}
            </button>
          </div>
        </div>
        <small>保存草稿不会提交。请在截止前完成提交并确认收到回执。</small>
      </section>
    </form>
  )
}

export function Student({ user, courses, refresh }: { user: User; courses: Course[]; refresh: () => void }) {
  const tools = useLoad<Resource[]>('/resources')
  const [selected, select] = useState<{ id: number; mock: boolean }>()
  const chosen = courses.find((c) => c.id === selected?.id)
  const visible = courses.filter((c) => c.mine || user.roles.length === 1)
  const done = visible.filter((c) => c.mine?.version).length
  if (chosen && selected)
    return (
      <Assignment
        c={chosen}
        mock={selected.mock}
        refresh={refresh}
        back={() => {
          select(undefined)
          refresh()
          window.scrollTo(0, 0)
        }}
      />
    )
  return (
    <div className="student stack gap-6">
      <div className="between">
        <div>
          <h1>你好，{user.name}</h1>
          <p className="muted mt-1">我的课程与作业</p>
        </div>
        <div className="row">
          <span>
            已提交 {done} / {visible.length}
          </span>
          <progress max={visible.length || 1} value={done} />
        </div>
      </div>
      {!visible.length && <p>尚未分配课程，请联系管理员核对名单。</p>}
      {visible.map((c) => {
        const deadline = c.mine?.deadline || c.deadline
        const left = Date.parse(deadline) - Date.now()
        const submitted = !!c.mine?.version
        const pending = c.mine?.status === '待补交'
        const upcoming = !submitted && c.published && left > 0 && left < 86400000
        return (
          <section key={c.id} className="panel stack">
            <div className="between">
              <div className="row gap-3">
                <span className="course-number">{courseNo(c.id)}</span>
                <h2>{c.title}</h2>
              </div>
              <span className={'tag ' + (pending || upcoming ? 'warn' : submitted ? 'ok' : '')}>
                {pending
                  ? '待补交'
                  : submitted
                    ? '已提交 · 第 ' + c.mine!.version + ' 版'
                    : !c.published
                      ? '未发布'
                      : left <= 0
                        ? '已截止'
                        : upcoming
                          ? '即将截止'
                          : '待提交'}
              </span>
            </div>
            <div className="row muted gap-4">
              <span className="row">
                <CalendarDays size={15} />
                {c.lesson_date?.slice(0, 10)} 上课
              </span>
              <span className="row">
                <Clock size={15} />
                {date(deadline)} 截止
              </span>
            </div>
            <Advice text={c.mine?.advice} />
            <div className="between">
              <div className="row gap-5">
                {c.replay ? (
                  <External href={c.replay}>
                    <Video size={16} />
                    课程回看
                  </External>
                ) : (
                  <small>回看待更新</small>
                )}
                <button className="text" onClick={() => select({ id: c.id, mock: true })}>
                  模拟提交练习
                </button>
              </div>
              <button
                className={submitted && !pending ? '' : 'primary'}
                disabled={!c.published && !submitted}
                onClick={() => select({ id: c.id, mock: false })}
              >
                {pending
                  ? '查看补交'
                  : submitted
                    ? '查看作业'
                    : !c.published
                      ? '作业未发布'
                      : left <= 0
                        ? '查看作业'
                        : '提交作业'}{' '}
                <ArrowRight size={16} />
              </button>
            </div>
            <details className="border-t pt-3">
              <summary>
                <FolderOpen size={16} />
                课程资料 <small>{c.resources.length} 项</small>
                <ChevronDown size={15} />
              </summary>
              <div className="mt-3">
                <Materials items={c.resources} />
              </div>
            </details>
          </section>
        )
      })}
      <section className="panel stack">
        <h2>公共工具箱</h2>
        {tools.data ? <Materials items={tools.data} /> : <Pending {...tools} />}
        <details>
          <summary>
            如何提交 Agent 会话？
            <ChevronDown size={15} />
          </summary>
          <ol className="muted mt-2 pl-5 list-decimal space-y-2">
            <li>
              下载导出助手，在下载目录打开终端。Windows 运行 <code>py -3.14 lab_export.pyz</code>，macOS 或
              Linux 运行 <code>python3.14 lab_export.pyz</code>。DSH 默认压缩日志需要 Python 3.14。
            </li>
            <li>
              选择 <code>codex</code> 或 <code>dsh</code>
              ，输入作业工程完整路径。助手仅匹配指定目录，不自动包含子目录或历史路径。
            </li>
            <li>
              输入 <code>all</code>{' '}
              全选或输入编号选择会话。正编号预览，负编号移除。请检查并移除密钥、员工资料及其他项目的记录。
            </li>
            <li>
              输入 <code>EXPORT</code> 保存 ZIP，添加到「Agent
              会话历史」。若工具不支持导出，也可以手动提交脱敏摘录或截图。
            </li>
          </ol>
        </details>
        <details>
          <summary>
            如何确认提交成功？
            <ChevronDown size={15} />
          </summary>
          <p className="muted mt-2">
            正式提交后会显示回执编号、时间及版本。作业截止前可以重新提交，最后一版生效。模拟练习与正式记录各自独立。
          </p>
        </details>
      </section>
    </div>
  )
}
