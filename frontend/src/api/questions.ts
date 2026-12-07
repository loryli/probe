import { apiRequest } from './common'

export interface Question {
  id: string
  question_text: string
  standard_answer_text: string
  user_notes: string
  source: string
  category_id: string | null
  is_active: boolean
  content_version: number
  revision: number
  created_at: string
  updated_at: string
}
export interface Category { id: string; name: string; revision: number; question_count: number }
export interface QuestionScope { category?: string; search?: string; active?: string }
export interface QuestionPage { items: Question[]; total: number }

// 服务端补齐后在这里接入，当前页面不发送未实现的筛选或排序参数。
export const questionCapabilities = { categoryTree: false, sourceFilter: false, sourceOrder: false, importCategoryMapping: false } as const
export const questionApi = {
  categories: () => apiRequest<{ items: Category[]; uncategorized_count: number }>('/question-bank/categories'),
  list: (scope: QuestionScope, offset = 0, limit = 50) => {
    const params = new URLSearchParams({ offset: String(offset), limit: String(limit) })
    if (scope.category === 'none') params.set('uncategorized', 'true')
    else if (scope.category) params.set('category_id', scope.category)
    if (scope.search?.trim()) params.set('search', scope.search.trim())
    if (scope.active) params.set('is_active', scope.active)
    return apiRequest<QuestionPage>(`/question-bank/questions?${params}`)
  },
}
