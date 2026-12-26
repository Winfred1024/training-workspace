import { useEffect, useState } from 'react'

export class ApiError extends Error {
  constructor(
    public status: number,
    msg: string,
  ) {
    super(msg)
  }
}

export const url = (path: string) => '/api' + path

export async function request(path: string, method = 'GET', value?: unknown, signal?: AbortSignal) {
  const headers: Record<string, string> = {}
  if (method !== 'GET') headers['X-LAB'] = '1'
  let body: BodyInit | undefined
  if (value instanceof FormData || value instanceof Blob) body = value
  else if (value !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(value)
  }
  let response: Response
  try {
    response = await fetch(url(path), { method, body, headers, signal, cache: 'no-store' })
  } catch {
    throw new ApiError(0, '网络连接中断，请检查网络后重试')
  }
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}))
    if (response.status === 401) window.dispatchEvent(new Event('auth-lost'))
    const fallback: Record<number, string> = {
      401: '请重新登录',
      403: '暂无此操作权限',
      404: '未找到记录',
      413: '文件太大',
      422: '请检查必填项及填写格式',
      429: '请求过于频繁，请稍后重试',
    }
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : fallback[response.status] || '操作失败，请稍后重试',
    )
  }
  return response
}

export async function api<T = void>(
  path: string,
  method = 'GET',
  value?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const res = await request(path, method, value, signal)
  return res.status === 204 ? (undefined as T) : res.json()
}

export const post = <T = void>(path: string, value?: unknown) => api<T>(path, 'POST', value)

export async function saveResponse(res: Response, name: string) {
  const anchor = document.createElement('a')
  const src = URL.createObjectURL(await res.blob())
  anchor.href = src
  anchor.download = name
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  setTimeout(() => URL.revokeObjectURL(src), 60000)
}

export function useLoad<T>(path: string | null) {
  const [stamp, bump] = useState(0)
  const [state, set] = useState<{ path: string; data?: T; error?: string }>()
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    const { signal } = controller
    api<T>(path, 'GET', undefined, signal)
      .then((data) => {
        if (!signal.aborted) set({ path, data })
      })
      .catch((error) => {
        if (!signal.aborted) set({ path, error: error.message })
      })
    return () => controller.abort()
  }, [path, stamp])
  return {
    data: state?.path === path ? state.data : undefined,
    error: state?.path === path ? state.error : undefined,
    reload: () => bump((i) => i + 1),
  }
}

const china = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})
export const date = (iso?: string | null) => (iso ? china.format(new Date(iso)) : '—')
export const size = (bytes: number) =>
  !bytes
    ? '0 MB'
    : bytes >= 1048576
      ? (bytes / 1048576).toFixed(1) + ' MB'
      : Math.max(1, Math.round(bytes / 1024)) + ' KB'
export const safeUrl = (v: string) => /^https?:\/\//i.test(v)
