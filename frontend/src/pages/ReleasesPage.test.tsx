import { useState } from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { RawDialog } from './ReleasesPage'
import type { Release } from '../types'

afterEach(cleanup)

const releaseA: Release = { id: 'draft', config: { model: 'A/alpha' }, rules: {}, skills: {} }
const releaseB: Release = { id: 'draft', config: { model: 'B/beta', unknown: true }, rules: { newer: 'body' }, skills: {} }

function RawHarness() {
  const [release, setRelease] = useState(releaseA)
  const [open, setOpen] = useState(false)
  return <>
    <button onClick={() => setOpen(true)}>打开 JSON</button>
    <button onClick={() => setRelease(releaseB)}>载入新版本</button>
    {open && <RawDialog open release={release} onClose={() => setOpen(false)} onApply={setRelease} />}
  </>
}

describe('RawDialog state lifecycle', () => {
  it('drops cancelled raw edits and initializes from a newly loaded release', () => {
    render(<RawHarness />)
    fireEvent.click(screen.getByText('打开 JSON'))
    fireEvent.change(screen.getByLabelText('完整草稿 JSON'), { target: { value: '{"typed":"discard"}' } })
    fireEvent.click(screen.getByText('取消'))
    fireEvent.click(screen.getByText('载入新版本'))
    fireEvent.click(screen.getByText('打开 JSON'))
    expect(screen.getByLabelText('完整草稿 JSON')).toHaveValue(JSON.stringify(releaseB, null, 2))
  })
})
