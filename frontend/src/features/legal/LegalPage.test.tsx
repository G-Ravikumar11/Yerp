import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { PrivacyPage, TermsPage } from './LegalPage'

describe('legal pages', () => {
  it('shows the Terms of Service with its date line and sections', () => {
    render(<MemoryRouter><TermsPage /></MemoryRouter>)
    expect(screen.getByRole('heading', { level: 1, name: 'Terms of Service' })).toBeInTheDocument()
    expect(screen.getAllByText(/Last updated:/).length).toBeGreaterThan(0)
    expect(screen.getByRole('heading', { name: /Acceptance of these terms/ })).toBeInTheDocument()
  })

  it('sends the old in-app privacy address to the one policy at /privacy', () => {
    const replace = vi.fn()
    vi.stubGlobal('location', { ...window.location, replace })
    render(<MemoryRouter><PrivacyPage /></MemoryRouter>)
    expect(replace).toHaveBeenCalledWith('/privacy')
    expect(screen.getByRole('link', { name: 'Read the Privacy Policy' })).toHaveAttribute('href', '/privacy')
    vi.unstubAllGlobals()
  })

  it('links the terms to the privacy policy', () => {
    render(<MemoryRouter><TermsPage /></MemoryRouter>)
    expect(screen.getByRole('link', { name: 'Privacy Policy' })).toHaveAttribute('href', '/privacy')
  })
})
