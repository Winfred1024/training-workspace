export type User = {
  id: string
  login: string
  name: string
  department: string
  project: string
  roles: string[]
}
export type Resource = { title: string; kind: string; url: string }
export type Field = {
  title: string
  type: string
  description?: string
  enum?: string[]
  widget?: string
  format?: string
  maxLength?: number
  minLength?: number
}
export type Upload = { key: string; title: string; required: boolean; accept: string }
export type Course = {
  id: number
  title: string
  lesson_date: string
  deadline: string
  published: boolean
  version: number
  schema: { 'x-order'?: string[]; properties: Record<string, Field>; required: string[] }
  uploads: Upload[]
  resources: Resource[]
  replay: string
  stats?: { expected: number; submitted: number; missing: number; pending: number; valid: number }
  mine?: {
    version: number
    status: string
    advice: string
    submitted_at: string
    deadline: string
    reason: string
  }
}
export type Attachment = {
  id: string
  name: string
  size: number
  field: string
  sha256: string
  status: string
}
export type Draft = { answers: Record<string, string>; files: Attachment[] }
export type Submission = Draft & {
  id: string
  version: number
  submitted_at: string
  receipt: string
  status: string
  advice?: string
  reason?: string
}
export type Work = {
  draft: Draft | null
  versions: Submission[]
  deadline: string
  reason: string
  open: boolean
}
export type Roster = {
  id: string
  login: string
  name: string
  department: string
  position: string
  activated: boolean
  courses: number[]
  submission_id: string | null
  version: number
  status: string
  deadline: string
  submitted_at: string
  published: boolean
  assistant_id?: string
}
export type Review = Submission & {
  evaluation: {
    advice: string
    score: number | null
    conclusion: string
    evidence: string
    published: boolean
  } | null
  sessions: { id: string; title: string; agent: string; count: number }[]
}
export const roles: Record<string, string> = {
  admin: '超级管理员',
  teacher: '讲师',
  assistant: '助教',
  manager: '主办方管理员',
  student: '学员',
}
export const courseNo = (k: number) => '第' + (['', '一', '二', '三'][k] || k) + '课'
export const canManage = (user: User) => user.roles.some((r) => r === 'admin' || r === 'teacher')
