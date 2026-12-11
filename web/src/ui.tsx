import { Dialog } from '@base-ui/react/dialog'
import { X } from 'lucide-react'
import type { ReactNode } from 'react'
import { useLang } from './i18n'

export function Modal({ title, children, onClose, closable = true, wide = false }: {
  title: string; children: ReactNode; onClose?: () => void; closable?: boolean; wide?: boolean
}) {
  const { t } = useLang()
  return <Dialog.Root open onOpenChange={open => { if (!open && closable) onClose?.() }}>
    <Dialog.Portal>
      <Dialog.Backdrop className="backdrop" />
      <Dialog.Popup className={'dialog' + (wide ? ' dialog-wide' : '')}>
        <div className="flex items-center justify-between gap-4">
          <Dialog.Title>{title}</Dialog.Title>
          {closable && <Dialog.Close className="icon-button" aria-label={t('close')}><X size={19} /></Dialog.Close>}
        </div>
        {children}
      </Dialog.Popup>
    </Dialog.Portal>
  </Dialog.Root>
}
