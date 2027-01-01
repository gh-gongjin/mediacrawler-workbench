import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { getApiErrorMessage } from '@/lib/apiError'
import { sourcePluginsApi, type SourcePluginInfo } from '@/lib/workbenchExtensionsApi'

export function usePrivateHealth(locked: boolean) {
  const queryClient = useQueryClient()
  const [globalProxyInput, setGlobalProxyInput] = useState('')
  const [detectedSystemProxy, setDetectedSystemProxy] = useState('')
  const [detectingProxy, setDetectingProxy] = useState(false)
  const [savingGlobalProxy, setSavingGlobalProxy] = useState(false)
  const [testingProxy, setTestingProxy] = useState(false)
  const [healthIntervalSec, setHealthIntervalSec] = useState('1800')
  const [checkingAllHealth, setCheckingAllHealth] = useState(false)
  const [testingPluginId, setTestingPluginId] = useState<string | null>(null)
  const [exportingBundle, setExportingBundle] = useState(false)
  const [importingBundle, setImportingBundle] = useState(false)
  const wasHealthCheckingRef = useRef(false)
  const lastHealthCompletedRef = useRef(-1)

  const { data: healthStatus } = useQuery({
    queryKey: ['sourceHealthStatus'],
    queryFn: sourcePluginsApi.getHealthStatus,
    enabled: !locked,
    refetchInterval: (query) => (checkingAllHealth || query.state.data?.checking_now ? 1200 : false),
  })

  useEffect(() => {
    if (!healthStatus) return
    if (healthStatus.checking_now) {
      wasHealthCheckingRef.current = true
      if (!checkingAllHealth) {
        setCheckingAllHealth(true)
      }
      if (healthStatus.completed !== lastHealthCompletedRef.current) {
        lastHealthCompletedRef.current = healthStatus.completed
        void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
      }
    } else if (wasHealthCheckingRef.current) {
      wasHealthCheckingRef.current = false
      lastHealthCompletedRef.current = -1
      setCheckingAllHealth(false)
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
      toast.success(
        `检测完成：连通 ${healthStatus.ok_count} 个，不通 ${healthStatus.fail_count} 个（已自动跳过）`,
      )
    }
  }, [healthStatus, checkingAllHealth, queryClient])

  const handleTestPlugin = async (plugin: SourcePluginInfo) => {
    setTestingPluginId(plugin.id)
    try {
      const health = await sourcePluginsApi.checkOneHealth(plugin.id)
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
      if (health.status === 'ok') {
        toast.success(`插件 ${plugin.manifest.name || plugin.id} 连通正常 (${health.latency_ms}ms)`)
      } else {
        toast.error(`插件 ${plugin.manifest.name || plugin.id} 不通：${health.error || '请求失败'}`)
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setTestingPluginId(null)
    }
  }

  const handleCheckAllHealth = async () => {
    setCheckingAllHealth(true)
    lastHealthCompletedRef.current = -1
    try {
      const res = await sourcePluginsApi.checkAllHealth(true, true)
      wasHealthCheckingRef.current = true
      if (res.busy) {
        toast.info('后台正在巡检中，已接入实时进度')
      } else {
        toast.info('已开始后台批量检测，进度将实时更新')
      }
      void queryClient.invalidateQueries({ queryKey: ['sourceHealthStatus'] })
    } catch (err) {
      setCheckingAllHealth(false)
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleSaveGlobalProxy = async () => {
    setSavingGlobalProxy(true)
    try {
      await sourcePluginsApi.saveGlobalConfig({
        default_proxy_url: globalProxyInput,
        health_interval_sec: Number(healthIntervalSec),
      })
      toast.success('全局代理与巡检配置已保存')
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setSavingGlobalProxy(false)
    }
  }

  const handleDetectSystemProxy = async () => {
    setDetectingProxy(true)
    try {
      const res = await sourcePluginsApi.detectSystemProxy()
      setDetectedSystemProxy(res.proxy_url || '')
      if (res.proxy_url) {
        setGlobalProxyInput(res.proxy_url)
        toast.success(`已读取系统代理：${res.proxy_url}`)
      } else {
        toast.info('未检测到系统代理，请确认代理软件已开启系统代理或手动填写')
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setDetectingProxy(false)
    }
  }

  const handleTestProxy = async () => {
    setTestingProxy(true)
    try {
      const res = await sourcePluginsApi.testProxy(globalProxyInput)
      if (res.ok) {
        toast.success(`代理连通正常 (${res.latency_ms}ms, HTTP ${res.status})`)
      } else {
        toast.error(`代理不通：${res.error || `HTTP ${res.status}`}`)
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setTestingProxy(false)
    }
  }

  const handleHealthIntervalChange = async (val: string) => {
    setHealthIntervalSec(val)
    try {
      await sourcePluginsApi.saveGlobalConfig({ health_interval_sec: Number(val) })
      toast.success(val === '0' ? '已关闭后台自动巡检' : `巡检周期已更新为每 ${Number(val) / 60} 分钟`)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    }
  }

  const handleExportBundle = async () => {
    setExportingBundle(true)
    try {
      const { blob, filename } = await sourcePluginsApi.exportBundle(true, false)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      a.click()
      URL.revokeObjectURL(url)
      toast.success('已导出插件源 ZIP 包（默认不含 Cookie，安全可同步至其他电脑）')
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setExportingBundle(false)
    }
  }

  const handleImportBundle = async (file: File) => {
    setImportingBundle(true)
    try {
      const res = await sourcePluginsApi.importBundle(file, true, false)
      toast.success(
        `导入完成：成功 ${res.imported_count} 个${res.failed_count ? `，失败 ${res.failed_count} 个` : ''}，恢复配置 ${res.config_restored_count} 项`,
      )
      void queryClient.invalidateQueries({ queryKey: ['sourcePlugins'] })
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setImportingBundle(false)
    }
  }

  return {
    globalProxyInput,
    setGlobalProxyInput,
    detectedSystemProxy,
    setDetectedSystemProxy,
    detectingProxy,
    savingGlobalProxy,
    testingProxy,
    healthIntervalSec,
    setHealthIntervalSec,
    checkingAllHealth,
    testingPluginId,
    healthStatus,
    exportingBundle,
    importingBundle,
    handleTestPlugin,
    handleCheckAllHealth,
    handleSaveGlobalProxy,
    handleDetectSystemProxy,
    handleTestProxy,
    handleHealthIntervalChange,
    handleExportBundle,
    handleImportBundle,
  }
}
