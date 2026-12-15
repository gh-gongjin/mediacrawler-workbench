/**
 * 直播清晰度选择的两条判据（纯函数，起播前与会话中共用）。
 *
 * 为什么要单独拎出来：会话中「高亮哪个档位」和「点了要不要重开流」很容易写错，
 * 而这两种错都不会报错、只会表现成「点了没反应 / 一直在切」——
 * 用纯函数 + 断言钉住，比在几百行 JSX 里肉眼审靠谱。
 */

/**
 * 当前应当高亮的档位。
 *
 * 会话中必须用**服务端实给**的档位（`appliedQualityId`），不能用用户点过的值：
 * 抖音只下发一个档位时，点「高清」会照实回「原画」，把点过的值当结果就是在骗人。
 *
 * @param pendingId 起播前用户选的档位（'' = 自动）
 * @param sessionApplied 会话中服务端实给的档位；无会话时传 null
 */
export function activeQualityId(pendingId: string, sessionApplied: string | null): string {
  return sessionApplied === null ? pendingId : sessionApplied
}

/**
 * 会话中点这个档位要不要真的换流。
 *
 * 点当前实给的档位返回 false：每重开一次都是一次断流风险，连点不该重复触发。
 * 无会话时不存在「已生效档位」，一律返回 false（这时候只是记下选择，不起播）。
 */
export function shouldSwitchQuality(targetId: string, sessionApplied: string | null): boolean {
  if (sessionApplied === null) return false
  return targetId !== sessionApplied
}
