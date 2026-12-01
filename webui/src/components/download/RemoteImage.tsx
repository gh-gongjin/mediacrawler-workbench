import { useEffect, useRef } from 'react'

interface RemoteImageProps {
  src: string
  alt?: string
  className?: string
}

// 图床会拒绝本站 Referer（返回 403 页面），需在发起请求前设好 no-referrer；
// 声明式写法会先设 src 再设策略，用命令式创建保证顺序。
export function RemoteImage({ src, alt = '', className }: RemoteImageProps) {
  const hostRef = useRef<HTMLSpanElement>(null)

  useEffect(() => {
    const host = hostRef.current
    if (!host) return
    host.replaceChildren()
    if (!src) return

    const img = new Image()
    img.referrerPolicy = 'no-referrer'
    img.alt = alt
    if (className) img.className = className
    img.addEventListener('error', () => {
      img.style.visibility = 'hidden'
    })
    img.src = src
    host.appendChild(img)

    return () => {
      img.remove()
    }
  }, [src, alt, className])

  return <span ref={hostRef} className="contents" />
}
