/**
 * 批量「移动分组」前先算清楚哪些条目真的要动。
 *
 * 后端只有单条 assign 接口，批量只能前端逐条打；已经在目标分组里的必须剔掉，
 * 否则「全选 → 移入当前分组」会打一串空请求，用户也看不出到底动没动。
 * group_id 的缺失要当成「未分组」（null）来比，不能直接 `${a} !== ${b}`。
 */
export function pickJobsToMove<T extends { id: string; group_id?: string | null }>(
  targets: readonly T[],
  groupId: string | null,
): { todo: T[]; skipped: number } {
  const todo = targets.filter((job) => (job.group_id ?? null) !== groupId)
  return { todo, skipped: targets.length - todo.length }
}
