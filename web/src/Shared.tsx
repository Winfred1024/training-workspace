import { AlertCircle, ArrowUpRight, LoaderCircle, X, CheckCircle2 } from 'lucide-react'
import { createContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { safeUrl } from './api'

export const Notify = createContext<(message: string) => void>(() => {})

export function Notice({ message, close }: { message: string; close: () => void }) {
  useEffect(() => {
    const handle = setTimeout(close, 4800)
    return () => clearTimeout(handle)
  }, [message, close])
  return (
    <button className="notice" onClick={close} role="status">
      <CheckCircle2 size={18} />
      {message}
      <X size={15} />
    </button>
  )
}

export function ErrorLine({ text }: { text?: string }) {
  return text ? (
    <div className="error" role="alert">
      <AlertCircle size={16} />
      <span>{text}</span>
    </div>
  ) : null
}

export function Pending({ error, reload }: { error?: string; reload: () => void }) {
  return (
    <div className="row gap-3 justify-center p-8" role="status">
      {error ? (
        <>
          <ErrorLine text={error} />
          <button onClick={reload}>重试</button>
        </>
      ) : (
        <>
          <LoaderCircle className="spin" size={16} />
          正在加载
        </>
      )}
    </div>
  )
}

export function External({ href, children }: { href: string; children: ReactNode }) {
  const trial = /^\/api\/preview\/[123]$/.test(href)
  return trial ||
    safeUrl(href) ||
    href.startsWith('/api/resources/') ||
    href === '/api/tools/lab_export.pyz' ? (
    <a href={href} className="row" target="_blank" rel="noopener noreferrer">
      {children}
      {trial && <small>本机测试入口</small>}
      <ArrowUpRight size={16} />
    </a>
  ) : (
    <span>链接不可用</span>
  )
}

export function Modal({ title, children, close }: { title: string; children: ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current!
    d.showModal()
    return () => d.close()
  }, [])
  return (
    <dialog
      aria-label={title}
      ref={ref}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
    >
      <div className="between border-b pb-3">
        <h2>{title}</h2>
        <button className="icon" type="button" aria-label="关闭" onClick={close}>
          <X size={18} />
        </button>
      </div>
      <div className="stack mt-4">{children}</div>
    </dialog>
  )
}

export function useAction() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function run(action: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (err) {
      setError(err instanceof Error ? err.message : '操作失败，请重试')
    } finally {
      setBusy(false)
    }
  }
  return { run, busy, error, setError }
}
