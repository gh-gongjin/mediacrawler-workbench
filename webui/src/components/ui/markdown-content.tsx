import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'

/** 直链视频(本地或远程)的链接渲染成内联播放器，其余链接新窗口打开 */
const VIDEO_URL = /\.(mp4|webm|mov|m4v|mkv)(\?|#|$)/i

const components: Components = {
  a: ({ href, children }) => {
    const url = href ?? ''
    if (VIDEO_URL.test(url)) {
      return (
        <video
          controls
          playsInline
          preload="metadata"
          src={url}
          className="my-3 mx-auto block h-auto max-h-[560px] w-auto max-w-full overflow-hidden rounded-lg border border-line bg-black"
        />
      )
    }
    return (
      <a
        href={url}
        target="_blank"
        rel="noreferrer noopener"
        className="break-all text-info hover:underline"
      >
        {children}
      </a>
    )
  },
  img: ({ src, alt }) => (
    <img
      src={typeof src === 'string' ? src : undefined}
      alt={alt ?? ''}
      loading="lazy"
      referrerPolicy="no-referrer"
      className="my-3 max-h-[560px] w-auto max-w-full rounded-lg border border-line"
    />
  ),
  h1: ({ children }) => (
    <h1 className="mb-2.5 mt-5 text-[16px] font-semibold tracking-tight text-ink">{children}</h1>
  ),
  h2: ({ children }) => (
    <h2 className="mb-2 mt-5 text-[15px] font-semibold tracking-tight text-ink">{children}</h2>
  ),
  h3: ({ children }) => (
    <h3 className="mb-1.5 mt-4 text-[13.5px] font-semibold text-ink">{children}</h3>
  ),
  h4: ({ children }) => (
    <h4 className="mb-1.5 mt-3.5 text-[13px] font-semibold text-ink">{children}</h4>
  ),
  p: ({ children }) => (
    <p className="my-2.5 text-[13px] leading-6 text-ink-secondary [overflow-wrap:anywhere]">
      {children}
    </p>
  ),
  ul: ({ children }) => (
    <ul className="my-2.5 list-disc space-y-1 pl-5">{children}</ul>
  ),
  ol: ({ children }) => (
    <ol className="my-2.5 list-decimal space-y-1 pl-5">{children}</ol>
  ),
  li: ({ children }) => (
    <li className="text-[13px] leading-6 text-ink-secondary [overflow-wrap:anywhere]">
      {children}
    </li>
  ),
  blockquote: ({ children }) => (
    <blockquote className="my-3 border-l-2 border-line pl-3 text-ink-muted">
      {children}
    </blockquote>
  ),
  hr: () => <hr className="my-4 border-line" />,
  code: ({ children, className }) =>
    // 代码块在 pre 里已有自己的样式，这里只兜行内 code
    className?.includes('language-') ? (
      <code className={className}>{children}</code>
    ) : (
      <code className="rounded bg-app-surface-3 px-1 py-0.5 font-mono text-[12px] text-ink">
        {children}
      </code>
    ),
  pre: ({ children }) => (
    <pre className="my-3 overflow-x-auto rounded-lg bg-app-surface-3 p-3 font-mono text-[12px] leading-5 text-ink">
      {children}
    </pre>
  ),
  table: ({ children }) => (
    <table className="my-3 w-full border-collapse text-[12.5px] [overflow-wrap:anywhere]">
      {children}
    </table>
  ),
  th: ({ children }) => (
    <th className="border border-line bg-app-surface-2 px-2.5 py-1.5 text-left font-medium text-ink">
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="border border-line px-2.5 py-1.5 align-top text-ink-secondary">{children}</td>
  ),
}

/**
 * 站点文章正文的 Markdown 渲染：外层内容不可信，依赖 react-markdown 默认转义，
 * 不开 rehype-raw，视频/图片只认链接语法。
 */
export function MarkdownContent({ markdown }: { markdown: string }) {
  return (
    <div className="markdown-content">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {markdown}
      </ReactMarkdown>
    </div>
  )
}
