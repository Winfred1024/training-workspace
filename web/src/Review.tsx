import { useContext, useState, type FormEvent } from 'react'
import { date, post, useLoad } from './api'
import { ErrorLine, Modal, Notify, Pending, useAction } from './Shared'
import { Answers } from './Student'
import { type Course, type Review, type Roster } from './types'

function Conversation({ id }: { id: string }) {
  const messages = useLoad<{ role: string; content: string }[]>('/sessions/' + id)
  if (!messages.data) return <Pending {...messages} />
  return (
    <div className="messages stack">
      {messages.data.length ? (
        messages.data.map((m, i) => (
          <div key={i}>
            <b>
              {({ user: '学员', assistant: 'Agent', tool: '工具' } as Record<string, string>)[m.role] ||
                m.role}
            </b>
            <div className="pre">{m.content}</div>
          </div>
        ))
      ) : (
        <p>暂无可读消息。</p>
      )}
    </div>
  )
}

type Props = { student: Roster; c: Course; edit: boolean; close: () => void; refresh: () => void }
export function ReviewDialog({ student, c, edit, close, refresh }: Props) {
  const path = '/submissions/' + student.submission_id
  const response = useLoad<Review>(path)
  const s = response.data
  const [selected, select] = useState('')
  const { run, busy, error } = useAction()
  const notify = useContext(Notify)
  function update(e: FormEvent<HTMLFormElement>, kind: 'evaluation' | 'status') {
    e.preventDefault()
    const obj = Object.fromEntries(new FormData(e.currentTarget))
    if (
      kind === 'evaluation' &&
      s?.evaluation?.published &&
      !confirm('修改已发布的评价后需要重新发布，确认继续？')
    )
      return
    run(async () => {
      await post(
        path + '/' + kind,
        kind === 'evaluation' ? { ...obj, score: obj.score === '' ? null : Number(obj.score) } : obj,
      )
      notify(kind === 'evaluation' ? '评价已保存，请核对后发布建议' : '核验状态已更新')
      refresh()
      close()
    })
  }
  const [tab, setTab] = useState('作业原件')
  return (
    <Modal title={student.name + ' · ' + c.title} close={close}>
      {s ? (
        <>
          <div className="between">
            <small>
              第 {s.version} 版 · {date(s.submitted_at)}
            </small>
            <small>回执 {s.receipt}</small>
          </div>
          <div className="row">
            {['作业原件', '会话记录', '有效性核验', ...(edit ? ['内部评价'] : [])].map((t) => (
              <button key={t} className={tab === t ? 'active' : ''} onClick={() => setTab(t)}>
                {t}
              </button>
            ))}
          </div>
          {tab === '作业原件' && <Answers c={c} s={s} />}
          {tab === '会话记录' &&
            (s.sessions?.length ? (
              <div className="stack">
                <label>
                  会话
                  <select value={selected} onChange={(e) => select(e.target.value)}>
                    <option value="">选择会话</option>
                    {s.sessions.map((a) => (
                      <option value={a.id} key={a.id}>
                        {a.agent} · {a.title}（{a.count} 条消息）
                      </option>
                    ))}
                  </select>
                </label>
                {selected && <Conversation id={selected} />}
              </div>
            ) : (
              <p className="muted">暂无已解析的会话。请检查原件及后台任务。</p>
            ))}
          {tab === '有效性核验' && (
            <form className="stack" onSubmit={(e) => update(e, 'status')}>
              <label>
                核验结果
                <select name="status" defaultValue={s.status}>
                  {['待核验', '有效', '无效', '待补交'].map((t) => (
                    <option key={t}>{t}</option>
                  ))}
                </select>
              </label>
              <label>
                核验说明
                <textarea
                  name="reason"
                  rows={3}
                  defaultValue={s.reason}
                  placeholder="若需补交，请说明具体问题。"
                />
              </label>
              <small>标记待补交后，讲师或管理员可根据双方确认的时间，在作业管理中单独调整该学员期限。</small>
              <button className="primary" disabled={busy}>
                更新核验结果
              </button>
            </form>
          )}
          {tab === '内部评价' && edit && (
            <form className="stack" onSubmit={(e) => update(e, 'evaluation')}>
              <small>仅改进建议会对学员发布，请勿在其中写入分数、等级或内部评价。</small>
              <label>
                内部评分
                <input
                  type="number"
                  name="score"
                  min={0}
                  max={100}
                  step="any"
                  defaultValue={s.evaluation?.score ?? ''}
                />
              </label>
              <label>
                评价结论
                <textarea name="conclusion" rows={2} required defaultValue={s.evaluation?.conclusion} />
              </label>
              <label>
                具体依据
                <textarea name="evidence" rows={3} required defaultValue={s.evaluation?.evidence} />
              </label>
              <label>
                给学员的改进建议
                <textarea name="advice" rows={4} required defaultValue={s.evaluation?.advice} />
              </label>
              <div className="between">
                <small>建议{s.evaluation?.published ? '已发布' : '未发布'}</small>
                <button className="primary" disabled={busy}>
                  保存评价
                </button>
              </div>
            </form>
          )}
          <ErrorLine text={error} />
        </>
      ) : (
        <Pending {...response} />
      )}
    </Modal>
  )
}

export function ImportReviews({ refresh }: { refresh: () => void }) {
  const { run, busy, error } = useAction()
  const notify = useContext(Notify)
  function importFile(file: File) {
    run(async () => {
      const data = JSON.parse(await file.text())
      const items = Array.isArray(data) ? data : data?.items
      if (!Array.isArray(items) || !items.length) throw new Error('需要 JSON 数组或含 items 数组的 JSON 对象')
      if (!confirm('即将写入 ' + items.length + ' 份内部评价。请确认版本及建议内容已核对。')) return
      await post('/evaluations', { items })
      notify('已写入评价，请核对后再发布建议')
      refresh()
    })
  }
  return (
    <details className="panel">
      <summary>批量导入 Agent 评价结果（JSON）</summary>
      <p className="muted mt-3">
        上传评价数组，每条记录包含 submission_id、score、conclusion、evidence、advice。只有 advice
        作为建议发布给学员。
      </p>
      <input
        type="file"
        disabled={busy}
        accept=".json"
        aria-label="上传评价结果"
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) importFile(f)
        }}
      />
      <ErrorLine text={error} />
    </details>
  )
}
