import { Analytics } from '@vercel/analytics/next'
import type { Metadata, Viewport } from 'next'
import { ApiKeyModalProvider } from '@/components/auth/ApiKeyModalProvider'
import './globals.css'

export const metadata: Metadata = {
  title: 'TerraNode | IoT Control Center',
  description: 'Live telemetry and hardware control for the TerraNode greenhouse network.',
  generator: 'v0.app',
}

export const viewport: Viewport = {
  colorScheme: 'dark',
  themeColor: '#081014',
}

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className="bg-background">
      <body className="antialiased">
        <ApiKeyModalProvider>{children}</ApiKeyModalProvider>
        {process.env.VERCEL === '1' && <Analytics />}
      </body>
    </html>
  )
}

