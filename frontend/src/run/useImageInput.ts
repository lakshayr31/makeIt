import { useCallback, useEffect, useRef, useState, type ChangeEvent, type DragEvent } from 'react'

const MAX_IMAGE_BYTES = 20 * 1024 * 1024

export function useImageInput({ onEscape, disabled }: { onEscape: () => void; disabled: boolean }) {
  const [image, setImage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [reading, setReading] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const readerRef = useRef<FileReader | null>(null)

  const takeFile = useCallback((file: File | null | undefined) => {
    if (disabled || !file) return

    // A replacement should win even if an older image is still being read.
    const previousReader = readerRef.current
    readerRef.current = null
    previousReader?.abort()
    if (!file.type.startsWith('image/')) {
      setReading(false)
      setError("That file isn't an image.")
      return
    }
    if (file.size > MAX_IMAGE_BYTES) {
      setReading(false)
      setError('That image is over 20 MB.')
      return
    }

    const reader = new FileReader()
    readerRef.current = reader
    setReading(true)
    setError(null)
    reader.onloadend = () => {
      if (readerRef.current !== reader) return
      readerRef.current = null
      setReading(false)
      if (typeof reader.result === 'string') setImage(reader.result)
      else setError("Couldn't read that image.")
    }
    reader.readAsDataURL(file)
  }, [disabled])

  useEffect(() => {
    function onPaste(event: ClipboardEvent) {
      if (disabled) return
      const item = Array.from(event.clipboardData?.items ?? []).find((item) => item.type.startsWith('image/'))
      if (item) {
        event.preventDefault()
        takeFile(item.getAsFile())
      }
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape' && !disabled) onEscape()
    }
    window.addEventListener('paste', onPaste)
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('paste', onPaste)
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [disabled, onEscape, takeFile])

  useEffect(() => {
    return () => {
      const reader = readerRef.current
      readerRef.current = null
      reader?.abort()
    }
  }, [])

  function clear() {
    const reader = readerRef.current
    readerRef.current = null
    reader?.abort()
    setReading(false)
    setImage(null)
    setError(null)
  }

  function choose() {
    if (!disabled) fileInputRef.current?.click()
  }

  function onFileChange(event: ChangeEvent<HTMLInputElement>) {
    takeFile(event.currentTarget.files?.[0])
    event.currentTarget.value = ''
  }

  const dropHandlers = {
    onDragOver(event: DragEvent<HTMLDivElement>) {
      if (!event.dataTransfer.types.includes('Files')) return
      event.preventDefault()
      event.dataTransfer.dropEffect = disabled ? 'none' : 'copy'
      if (!disabled) setDragging(true)
    },
    onDragLeave(event: DragEvent<HTMLDivElement>) {
      if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) {
        setDragging(false)
      }
    },
    onDrop(event: DragEvent<HTMLDivElement>) {
      if (!event.dataTransfer.types.includes('Files')) return
      event.preventDefault()
      setDragging(false)
      takeFile(event.dataTransfer.files[0])
    },
  }

  return { image, error, dragging: dragging && !disabled, reading, clear, choose, fileInputRef, onFileChange, dropHandlers }
}
