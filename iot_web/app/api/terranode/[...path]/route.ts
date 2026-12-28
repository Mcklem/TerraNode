import { NextRequest, NextResponse } from 'next/server'

const baseUrl = process.env.TERRANODE_API_URL || 'http://127.0.0.1:8000'
const apiKey = process.env.TERRANODE_API_KEY || ''
const allowedMethods = new Set(['GET', 'POST', 'DELETE', 'PUT', 'PATCH', 'OPTIONS'])

export async function GET(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  return forward(request, (await params).path)
}

export async function POST(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  return forward(request, (await params).path)
}

export async function DELETE(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  return forward(request, (await params).path)
}

export async function PUT(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  return forward(request, (await params).path)
}

export async function PATCH(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  return forward(request, (await params).path)
}

export async function OPTIONS() {
  return new NextResponse(null, { status: 204 })
}

async function forward(request: NextRequest, pathParts: string[]) {
  if (!allowedMethods.has(request.method) || pathParts.some((part) => part.includes('..'))) {
    return NextResponse.json({ detail: 'Ruta no permitida o método no soportado' }, { status: 400 })
  }

  const pathStr = pathParts.map(encodeURIComponent).join('/')
  const targetUrl = new URL(`/api/v1/${pathStr}`, baseUrl)

  // Preservar parámetros de búsqueda de la URL original
  request.nextUrl.searchParams.forEach((value, key) => {
    targetUrl.searchParams.append(key, value)
  })

  const incomingContentType = request.headers.get('content-type') || ''
  const isBinaryUpload = incomingContentType.includes('application/octet-stream')
  let body: ArrayBuffer | string | undefined = undefined
  if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(request.method)) {
    if (isBinaryUpload) {
      body = await request.arrayBuffer()
    } else {
      const rawText = await request.text()
      body = rawText.length > 0 ? rawText : undefined
    }
  }

  // Mayor tiempo de espera para operaciones pesadas (compilación/sincronización de firmware, recarga de configuración, mantenimiento/exportación SQLite)
  const isFirmwareBuild = pathParts.includes('firmware') && (pathParts.includes('compile') || pathParts.includes('sync') || pathParts.includes('upload'))
  const isConfigReload = pathParts.includes('apply') || pathParts.includes('config')
  const isHeavyHistoryOp =
    pathParts.includes('history') &&
    (pathParts.includes('export') ||
      pathParts.includes('compact') ||
      pathParts.includes('maintenance') ||
      pathParts.includes('delete') ||
      pathParts.includes('purge'))
  const timeoutMs = isFirmwareBuild ? 120000 : isConfigReload || isHeavyHistoryOp ? 60000 : 30000

  const controller = new AbortController()
  let timedOut = false
  const timeoutId = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)

  // Propagate browser request cancellation to upstream backend fetch
  const onClientAbort = () => controller.abort()
  if (request.signal.aborted) {
    controller.abort()
  } else {
    request.signal.addEventListener('abort', onClientAbort, { once: true })
  }

  try {
    const isProduction = process.env.NODE_ENV === 'production'
    const incomingApiKey = request.headers.get('x-api-key')
    const incomingAuth = request.headers.get('authorization')

    // In production, require client-supplied authentication rather than blindly acting as confused deputy
    if (isProduction && !incomingApiKey && !incomingAuth && apiKey) {
      return NextResponse.json(
        { detail: 'Acceso no autorizado: Se requiere cabecera de autenticación X-API-Key o Bearer en producción.' },
        { status: 401 }
      )
    }

    const forwardHeaders: Record<string, string> = {
      Accept: '*/*',
    }
    if (incomingApiKey) {
      forwardHeaders['X-API-Key'] = incomingApiKey
    } else if (apiKey) {
      forwardHeaders['X-API-Key'] = apiKey
    }

    if (incomingAuth) {
      forwardHeaders['Authorization'] = incomingAuth
    }
    if (body) {
      forwardHeaders['Content-Type'] = isBinaryUpload ? 'application/octet-stream' : 'application/json'
    }

    const response = await fetch(targetUrl.toString(), {
      method: request.method,
      headers: forwardHeaders,
      body,
      cache: 'no-store',
      signal: controller.signal,
    })

    const contentType = response.headers.get('content-type') || ''
    const disposition = response.headers.get('content-disposition') || ''
    const isAttachmentDownload = disposition.toLowerCase().includes('attachment')

    // Si es un archivo binario, zip o exportación descargable (CSV/JSON attachment), pasar el stream con sus cabeceras
    if (
      isAttachmentDownload ||
      contentType.includes('application/octet-stream') ||
      contentType.includes('application/zip') ||
      contentType.includes('application/x-zip') ||
      contentType.includes('text/csv') ||
      contentType.includes('application/csv')
    ) {
      const headers = new Headers()
      if (contentType) headers.set('Content-Type', contentType)
      if (disposition) headers.set('Content-Disposition', disposition)
      const len = response.headers.get('content-length')
      if (len) headers.set('Content-Length', len)

      return new NextResponse(response.body, {
        status: response.status,
        headers,
      })
    }

    const data = await response.json().catch(() => ({ detail: 'Respuesta con formato no válido del controlador' }))
    return NextResponse.json(data, { status: response.status })
  } catch (error: any) {
    if (request.signal.aborted && !timedOut) {
      return new NextResponse(null, { status: 499 })
    }
    const isTimeout = timedOut || error?.name === 'AbortError'
    return NextResponse.json(
      {
        detail: isTimeout
          ? `Tiempo de espera agotado al conectar con TerraNode API en ${baseUrl}`
          : `No se pudo conectar con el controlador TerraNode en ${baseUrl}`,
      },
      { status: 503 }
    )
  } finally {
    clearTimeout(timeoutId)
    request.signal.removeEventListener('abort', onClientAbort)
  }

}
