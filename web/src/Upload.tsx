import { useState, type ClipboardEvent } from 'react'
import { FileText, Paperclip, RotateCw, X } from 'lucide-react'
import { ApiError, post, request, size, url } from './api'
import type { Attachment, Upload } from './types'
import { ErrorLine } from './Shared'

const MiB = 1024 * 1024

async function retry<T>(fn: () => Promise<T>) {
  for (let i = 0; ; i++) {
    try {
      return await fn()
    } catch (e) {
      if (i === 3 || !(e instanceof ApiError) || !(e.status === 0 || e.status === 429 || e.status >= 500))
        throw e
      await new Promise((r) => setTimeout(r, 500 * 2 ** i))
    }
  }
}

type Ticket = { id: string; received: number[]; chunk_size: number; ready: boolean }
async function send(file: File, course: number, mock: boolean, field: string, progress: (n: number) => void) {
  if (!crypto.subtle) throw new Error('文件校验需要安全连接，请使用本机地址或 HTTPS')
  const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  const sha256 = Array.from(new Uint8Array(hash), (n) => n.toString(16).padStart(2, '0')).join('')
  const { id, chunk_size, received, ready } = await retry(() =>
    post<Ticket>('/courses/' + course + '/uploads', {
      mock,
      field,
      name: file.name,
      size: file.size,
      sha256,
    }),
  )
  const path = '/uploads/' + id
  if (!ready) {
    for (let start = 0, index = 0; start < file.size; start += chunk_size, index++) {
      const end = Math.min(start + chunk_size, file.size)
      if (!received.includes(index))
        await retry(() =>
          request(path + '/' + index, 'PUT', file.slice(start, end, 'application/octet-stream')),
        )
      progress(Math.floor((95 * end) / file.size))
    }
  }
  return retry(() => post<Attachment>(path + '/finish', {}))
}

export function FileLine({ file, remove }: { file: Attachment; remove?: () => void }) {
  const [preview, setPreview] = useState(false)
  const image = /\.(?:jpe?g|png|webp)$/i.test(file.name)
  const href = url('/files/' + file.id)
  return (
    <div>
      <div className="row">
        <FileText size={15} />
        <a href={href} download={file.name}>
          {file.name}
        </a>
        <small>{size(file.size)}</small>
        {file.status && !['done', 'ready', 'ok', 'completed'].includes(file.status) && (
          <small>{file.status}</small>
        )}
        {image && (
          <button className="text" type="button" onClick={() => setPreview(!preview)}>
            {preview ? '收起' : '预览'}
          </button>
        )}
        {remove && (
          <button type="button" className="icon" aria-label={'移除 ' + file.name} onClick={remove}>
            <X size={14} />
          </button>
        )}
      </div>
      {preview && <img className="max-h-60 mt-2" src={href} alt={file.name} />}
    </div>
  )
}

type Props = {
  field: Upload
  mock: boolean
  course: number
  files: Attachment[]
  onChange: (files: Attachment[]) => void
  locked: boolean
  onBusy: (b: boolean) => void
}

export function UploadBox({ field, mock, course, files, onChange, locked, onBusy }: Props) {
  const [upload, setUpload] = useState<{ file: File; pct: number; error?: string }>()
  const [over, drag] = useState(false)
  async function handle(added: File[]) {
    if (locked || !added.length) return
    onBusy(true)
    let current = files
    for (const file of added) {
      try {
        setUpload({ file, pct: 0 })
        if (!file.size || file.size > 50 * MiB) throw new Error('请选择非空文件，单个文件不超过 50 MB')
        const accept = field.accept
          ?.toLowerCase()
          .split(',')
          .map((i) => i.trim())
        if (accept?.length && !accept.some((ext) => file.name.toLowerCase().endsWith(ext)))
          throw new Error('可上传的文件类型为 ' + field.accept)
        if (current.reduce((n, f) => n + f.size, 0) + file.size > 100 * MiB)
          throw new Error('本份作业附件总量不得超过 100 MB，请移除部分文件')
        const added = await send(file, course, mock, field.key, (pct) => setUpload({ file, pct }))
        if (!current.some((i) => i.id === added.id)) {
          current = [...current, added]
          onChange(current)
        }
        setUpload(undefined)
      } catch (error) {
        setUpload({ file, pct: 0, error: (error as Error).message })
        break
      }
    }
    onBusy(false)
  }
  function paste(e: ClipboardEvent) {
    if (e.clipboardData.files.length) {
      e.preventDefault()
      handle(Array.from(e.clipboardData.files))
    }
  }
  const own = files.filter((f) => f.field === field.key)
  return (
    <section className="stack gap-2">
      <div className="label">
        {field.title} {field.required && <span className="required">*</span>}
      </div>
      <label
        tabIndex={0}
        onPaste={paste}
        className={'drop ' + (over ? 'over' : '')}
        onDragOver={(e) => {
          e.preventDefault()
          drag(true)
        }}
        onDragLeave={() => drag(false)}
        onDrop={(e) => {
          e.preventDefault()
          drag(false)
          handle(Array.from(e.dataTransfer.files))
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && e.target === e.currentTarget)
            e.currentTarget.querySelector('input')?.click()
        }}
      >
        <Paperclip size={15} />
        选择文件，或拖放到此处
        <input
          type="file"
          className="sr-only"
          multiple
          disabled={locked}
          accept={field.accept}
          onChange={(e) => {
            handle(Array.from(e.target.files || []))
            e.target.value = ''
          }}
        />
      </label>
      <small>
        {field.accept}
        {/png/i.test(field.accept) && '　可聚焦上传框后粘贴截图'}
      </small>
      {upload && (
        <div>
          <div className="row">
            <span>{upload.file.name}</span>
            {!upload.error ? (
              <>
                <progress value={upload.pct} max="100" />
                {upload.pct}%
              </>
            ) : (
              <>
                <button
                  className="text"
                  type="button"
                  disabled={locked}
                  onClick={() => handle([upload.file])}
                >
                  <RotateCw size={14} />
                  重试
                </button>
                <button
                  type="button"
                  className="icon"
                  aria-label="移除失败任务"
                  onClick={() => setUpload(undefined)}
                >
                  <X size={14} />
                </button>
              </>
            )}
          </div>
          <ErrorLine text={upload.error} />
        </div>
      )}
      {own.map((f) => (
        <FileLine
          key={f.id}
          file={f}
          remove={locked ? undefined : () => onChange(files.filter((x) => x.id !== f.id))}
        />
      ))}
    </section>
  )
}
