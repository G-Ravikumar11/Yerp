import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { PrivacyPage, TermsPage } from './LegalPage'

describe('legal pages', () => {
  it('sends the old in-app terms address to the one page at /terms', () => {
    const replace = vi.fn()
    vi.stubGlobal('location', { ...window.location, replace })
    render(<MemoryRouter><TermsPage /></MemoryRouter>)
    expect(replace).toHaveBeenCalledWith('/terms')
    expect(screen.getByRole('link', { name: 'Read the Terms of Service' })).toHaveAttribute('href', '/terms')
    vi.unstubAllGlobals()
  })

  it('sends the old in-app privacy address to the one policy at /privacy', () => {
    const replace = vi.fn()
    vi.stubGlobal('location', { ...window.location, replace })
    render(<MemoryRouter><PrivacyPage /></MemoryRouter>)
    expect(replace).toHaveBeenCalledWith('/privacy')
    expect(screen.getByRole('link', { name: 'Read the Privacy Policy' })).toHaveAttribute('href', '/privacy')
    vi.unstubAllGlobals()
  })
})
