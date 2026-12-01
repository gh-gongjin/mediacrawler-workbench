import { API_BASE } from '@/lib/api'
import type {
  MusicLibraryTrack,
  MusicPlayerTrack,
  MusicQuality,
  MusicQualityOption,
  MusicTrack,
} from '@/types/music'

export const QUALITY_SHORT: Record<string, string> = {
  flac: 'FLAC',
  ape: 'APE',
  mp3_320: '320K',
  mp3_192: '192K',
  mp3_128: '128K',
  aac: 'AAC',
}

const QUALITY_RANK: Record<string, number> = {
  aac: 1,
  mp3_128: 1,
  mp3_192: 2,
  mp3_320: 3,
  flac: 4,
  ape: 4,
}

const QUALITY_KBPS: Record<string, number> = {
  flac: 900,
  ape: 900,
  mp3_320: 320,
  mp3_192: 192,
  mp3_128: 128,
  aac: 96,
}

export const COVER_GRADIENTS = [
  'linear-gradient(135deg, #667eea, #764ba2)',
  'linear-gradient(135deg, #f0932b, #eb4d4b)',
  'linear-gradient(135deg, #22a6b3, #130f40)',
  'linear-gradient(135deg, #6ab04c, #2f3640)',
  'linear-gradient(135deg, #e056fd, #686de0)',
  'linear-gradient(135deg, #c0392b, #8e44ad)',
  'linear-gradient(135deg, #0984e3, #00b894)',
  'linear-gradient(135deg, #d35400, #c0392b)',
]

export function musicMediaUrl(path: string): string {
  return `${API_BASE}/data/media/${path.split('/').map(encodeURIComponent).join('/')}`
}

export function toPlayerTrack(track: MusicLibraryTrack): MusicPlayerTrack {
  const cover = track.cover_path
    ? musicMediaUrl(track.cover_path)
    : track.cover
      ? `${API_BASE}/music/cover?u=${encodeURIComponent(track.cover)}`
      : ''
  return {
    id: track.id,
    title: track.title,
    artist: track.artist,
    album: track.album,
    cover,
    media: track.media_path ? musicMediaUrl(track.media_path) : '',
    path: track.path,
    hasLyrics: track.has_lyrics,
    duration: track.duration,
  }
}

export function qualityLabel(
  quality: string,
  ext?: string,
  bitrate?: number,
  unknownLabel = '',
): string {
  if (quality && quality !== 'unknown' && QUALITY_SHORT[quality]) {
    return QUALITY_SHORT[quality]
  }
  const format = (ext || '').trim().toUpperCase()
  if (format && bitrate && bitrate > 0) {
    return `${format} ${bitrate}K`
  }
  return unknownLabel
}

export function effectiveQuality(
  track: MusicTrack,
  option: MusicQualityOption,
  loggedIn: boolean,
): MusicQuality | '' {
  const available = [...(track.qualities || [])]
  if (available.length === 0) return ''
  const allowed =
    track.vip && !loggedIn
      ? available.filter((quality) => QUALITY_RANK[quality] <= 1)
      : available
  const pool = allowed.length > 0 ? allowed : available.slice(0, 1)
  const wanted = option === 'auto' ? Number.MAX_SAFE_INTEGER : QUALITY_RANK[option] || 0
  const eligible = pool.filter((quality) => QUALITY_RANK[quality] <= wanted)
  const usable = eligible.length > 0 ? eligible : pool
  const sorted = [...usable].sort((a, b) => QUALITY_RANK[a] - QUALITY_RANK[b])
  return sorted[sorted.length - 1] || ''
}

export function trackSizeMb(duration: number, quality: string): number {
  const kbps = QUALITY_KBPS[quality] || 320
  return Math.max(0, Math.round((duration * kbps) / 8 / 1024))
}

export function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return '--:--'
  const minutes = Math.floor(seconds / 60)
  const rest = Math.floor(seconds % 60)
  return `${minutes}:${String(rest).padStart(2, '0')}`
}

export function formatSize(bytes: number): string {
  if (!bytes || bytes <= 0) return ''
  const mb = bytes / 1024 / 1024
  return mb >= 10 ? `${Math.round(mb)} MB` : `${mb.toFixed(1)} MB`
}

export function minutesSince(iso: string): number {
  if (!iso) return 0
  const time = Date.parse(iso)
  if (Number.isNaN(time)) return 0
  return Math.max(0, Math.floor((Date.now() - time) / 60000))
}
