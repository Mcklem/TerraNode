import { Suspense } from 'react'
import type { Metadata } from 'next'
import ReadingsStudio from '@/components/readings/ReadingsStudio'

export const metadata: Metadata = {
  title: 'TerraNode | Centro de Lecturas y Gestión de Datos',
  description:
    'Búsqueda avanzada, analítica multi-sensor, borrado por periodos, compactación y mantenimiento SQLite de lecturas históricas.',
}

export default function ReadingsPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen bg-background text-muted-foreground flex items-center justify-center font-mono text-xs">
          Cargando Centro de Lecturas y Datos…
        </div>
      }
    >
      <ReadingsStudio />
    </Suspense>
  )
}
