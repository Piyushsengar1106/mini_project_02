import React, { useEffect, useMemo, useState } from 'react'
import { Activity, Archive, Check, ChevronLeft, ChevronRight, Clock3, Copy, Download, FileSpreadsheet, Plus, RotateCcw, Save, Search, ShieldCheck, Trash2, Upload, X } from 'lucide-react'
import { useNavigate } from 'react-router-dom'

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000/api'
const TABS = ['Overview', 'Bulk Add', 'Excel / CSV Import', 'Existing Ingredients', 'Ingredient Catalogue', 'Previous Lists', 'Bulk Edit', 'Drafts', 'Archived Records', 'Import History']
const headersFor = restaurant => restaurant ? ['ingredient', 'quantity', 'unit', 'delivery_date', 'budget'] : ['ingredient', 'stock', 'unit', 'price', 'moq', 'lead_time_days', 'delivery_capacity']
const makeRow = restaurant => ({ key: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`, ingredient: '', unit: '', ...(restaurant ? { quantity: '', delivery_date: '', budget: '' } : { stock: '', price: '', moq: '0', lead_time_days: '1', delivery_capacity: '' }) })

async function api(path, options = {}) {
  const token = localStorage.getItem('cpsid_token')
  const headers = { ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }), ...(token ? { Authorization: `Bearer ${token}` } : {}), ...options.headers }
  let response
  try { response = await fetch(`${API}${path}`, { ...options, headers }) } catch { throw new Error(`CPSID API is unreachable at ${API}.`) }
  if (response.status === 204) return null
  const contentType = response.headers.get('content-type') || ''
  const body = contentType.includes('json') ? await response.json().catch(() => ({})) : await response.blob()
  if (!response.ok) throw new Error(body?.detail || `Request failed (${response.status})`)
  return body
}

function number(value) { return value !== '' && value !== null && Number.isFinite(Number(value)) }
function validateLocal(row, restaurant) {
  const errors = []
  if (!String(row.ingredient || '').trim()) errors.push('Ingredient name is required.')
  if (!String(row.unit || '').trim()) errors.push('Unit is required.')
  const requiredNumeric = restaurant ? ['quantity'] : ['stock', 'price', 'moq', 'lead_time_days']
  for (const field of requiredNumeric) {
    if (!number(row[field])) errors.push(`${field.replaceAll('_', ' ')} must be a number.`)
    else if (Number(row[field]) < (field === 'moq' || field === 'lead_time_days' ? 0 : Number.MIN_VALUE)) errors.push(`${field.replaceAll('_', ' ')} is out of range.`)
  }
  if (!restaurant && row.delivery_capacity !== '' && (!number(row.delivery_capacity) || Number(row.delivery_capacity) <= 0)) errors.push('Delivery capacity must be greater than zero or blank.')
  if (restaurant && !row.delivery_date) errors.push('Required date is required.')
  if (restaurant && row.delivery_date && row.delivery_date < new Date().toISOString().slice(0, 10)) errors.push('Required date cannot be in the past.')
  if (restaurant && row.budget !== '' && (!Number.isInteger(Number(row.budget)) || Number(row.budget) <= 0)) errors.push('Budget must be a whole number of rupees.')
  return errors
}

export default function SmartIngredientManager({ user }) {
  const navigate = useNavigate()
  const admin = user.role === 'admin'
  const restaurant = user.role === 'restaurant'
  const fields = useMemo(() => headersFor(restaurant), [restaurant])
  const [tab, setTab] = useState(admin ? 4 : 0), [rows, setRows] = useState([]), [draftId, setDraftId] = useState(null)
  const [selectedRows, setSelectedRows] = useState([]), [message, setMessage] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false), [importDirty, setImportDirty] = useState(false)
  const [records, setRecords] = useState([]), [drafts, setDrafts] = useState([]), [catalogue, setCatalogue] = useState([]), [catalogueTotal, setCatalogueTotal] = useState(0), [history, setHistory] = useState([]), [previous, setPrevious] = useState([])
  const [search, setSearch] = useState(''), [selectedExisting, setSelectedExisting] = useState({}), [existingFilters, setExistingFilters] = useState({ category: '', unit: '' }), [existingOptions, setExistingOptions] = useState({ categories: [], units: [] }), [bulkChanges, setBulkChanges] = useState({}), [importPreview, setImportPreview] = useState(null), [importSummary, setImportSummary] = useState(null)
  const [catalogueForm, setCatalogueForm] = useState({ standard_name: '', category: 'Other', compatible_units: 'kg,g', aliases: '' }), [draggingFile, setDraggingFile] = useState(false)
  const [page, setPage] = useState(0), [totalRecords, setTotalRecords] = useState(0)

  const refreshRecords = async (includeArchived = false, offset = 0, q = '', archivedOnly = false) => {
    const data = await api(`/ingredients/records?include_archived=${includeArchived}&archived_only=${archivedOnly}&offset=${offset}&limit=50&q=${encodeURIComponent(q)}`)
    setRecords(data.items || []); setTotalRecords(data.total || 0)
  }
  useEffect(() => { setError(''); setMessage(''); setPage(0) }, [tab])
  useEffect(() => {
    let current = true
    const load = async () => {
      try {
        if (!admin && (tab === 0 || tab === 5)) { const p = await api('/ingredients/previous'); if (current) setPrevious(p) }
        if (!admin && (tab === 0 || tab === 6)) await refreshRecords(false, page * 50, search)
        if (!admin && (tab === 0 || tab === 7)) { const d = await api('/ingredients/drafts'); if (current) setDrafts(d) }
        if (tab === 4) { const c = await api(`/ingredients/catalogue?q=${encodeURIComponent(search)}&include_pending=${admin}&offset=${page * 50}&limit=50`); if (current) { setCatalogue(c.items || []); setCatalogueTotal(c.total || 0) } }
        if (tab === 7) { const d = await api('/ingredients/drafts'); if (current) setDrafts(d) }
        if (tab === 8) await refreshRecords(true, page * 50, search, true)
        if (tab === 9) { const h = await api('/ingredients/import/history'); if (current) setHistory(h) }
        if (tab === 3) { const e = await api(`/ingredients/existing?q=${encodeURIComponent(search)}&category=${encodeURIComponent(existingFilters.category)}&unit_filter=${encodeURIComponent(existingFilters.unit)}&offset=${page * 50}&limit=50`); if (current) { setCatalogue(e.items || []); setCatalogueTotal(e.total || 0); setExistingOptions({ categories: e.categories || [], units: e.units || [] }) } }
      } catch (e) { if (current) setError(e.message) }
    }
    load(); return () => { current = false }
  }, [tab, page, search, admin, existingFilters.category, existingFilters.unit])

  // Draft autosave is intentionally isolated from the published requirement/listing APIs.
  useEffect(() => {
    if (!rows.length) return undefined
    const timer = setTimeout(async () => {
      try {
        const body = { title: 'Smart Ingredient Manager draft', rows: rows.map(({ key, ...row }) => row) }
        if (draftId) await api(`/ingredients/drafts/${draftId}`, { method: 'PUT', body: JSON.stringify(body) })
        else { const saved = await api('/ingredients/drafts', { method: 'POST', body: JSON.stringify(body) }); setDraftId(saved.id) }
      } catch { /* Keep the editable rows in memory; explicit Save draft displays failures. */ }
    }, 1100)
    return () => clearTimeout(timer)
  }, [rows, draftId])

  const localErrors = rows.map(row => validateLocal(row, restaurant))
  const seenRows = new Set(), duplicateRows = new Set()
  rows.forEach((row, index) => {
    const key = `${String(row.ingredient || '').trim().toLocaleLowerCase()}|${String(row.unit || '').trim().toLocaleLowerCase()}`
    if (row.ingredient && row.unit && seenRows.has(key)) { duplicateRows.add(index); localErrors[index].push('Possible duplicate in this list: same ingredient and unit.') }
    else if (row.ingredient && row.unit) seenRows.add(key)
  })
  const validCount = localErrors.filter(list => !list.length).length
  const invalidCount = rows.length - validCount
  const notify = (text, failed = false) => { setMessage(failed ? '' : text); setError(failed ? text : '') }
  const updateRow = (key, field, value) => setRows(prev => prev.map(row => row.key === key ? { ...row, [field]: value } : row))
  const appendRows = additions => { setRows(prev => [...prev, ...additions.map(({ key, ...row }) => ({ ...makeRow(restaurant), ...row, key: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}` }))]); setTab(1) }

  async function saveDraft() {
    setBusy(true)
    try {
      const body = { title: 'Smart Ingredient Manager draft', rows: rows.map(({ key, ...row }) => row) }
      const saved = draftId ? await api(`/ingredients/drafts/${draftId}`, { method: 'PUT', body: JSON.stringify(body) }) : await api('/ingredients/drafts', { method: 'POST', body: JSON.stringify(body) })
      if (saved?.id) setDraftId(saved.id)
      notify('Draft saved securely to your account.')
    } catch (e) { notify(e.message, true) } finally { setBusy(false) }
  }
  async function submitBulk() {
    const toSend = rows.filter((_, index) => !localErrors[index].length).map(row => Object.fromEntries(fields.map(field => [field, row[field] === '' ? null : field === 'ingredient' || field === 'unit' || field === 'delivery_date' ? row[field] : Number(row[field])]).filter(([field, value]) => value !== null || (restaurant && field === 'budget'))))
    if (!toSend.length) return notify('Add at least one valid row before saving.', true)
    if (!window.confirm(`Submit ${toSend.length} valid ${restaurant ? 'requirements' : 'supplier listings'}? Duplicate rows will be reported and skipped.`)) return
    setBusy(true)
    try {
      const result = await api('/ingredients/bulk', { method: 'POST', body: JSON.stringify({ rows: toSend }) })
      setImportSummary(result); notify(`${result.created} created · ${result.duplicates} duplicates · ${result.invalid} invalid.`)
      if (draftId) { await api(`/ingredients/drafts/${draftId}`, { method: 'DELETE' }).catch(() => {}); setDraftId(null) }
      setRows([]); setSelectedRows([]); await refreshRecords()
    } catch (e) { notify(e.message, true) } finally { setBusy(false) }
  }
  async function download(path, filename) {
    try {
      const blob = await api(path)
      const href = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = href; a.download = filename; a.click(); URL.revokeObjectURL(href)
    } catch (e) { notify(e.message, true) }
  }
  async function uploadFile(file) {
    if (!file) return
    if (!/\.(csv|xlsx)$/i.test(file.name)) return notify('Choose a .csv or .xlsx file.', true)
    if (file.size > 2 * 1024 * 1024) return notify('File is larger than 2 MB. Split it or save as CSV.', true)
    setBusy(true); setImportSummary(null)
    try {
      const body = new FormData(); body.append('file', file)
      const preview = await api('/ingredients/import/preview', { method: 'POST', body })
      setImportPreview(preview); setImportDirty(false); setTab(2); notify('Preview ready. No requirements or listings have been saved yet.')
    } catch (e) { notify(e.message, true) } finally { setBusy(false) }
  }
  async function confirmImport() {
    if (!importPreview?.batch_id || !window.confirm('Confirm this import? Valid rows will be created, duplicates skipped, and invalid rows reported.')) return
    setBusy(true)
    try { const result = await api(`/ingredients/import/${importPreview.batch_id}/confirm`, { method: 'POST' }); setImportSummary(result); setImportPreview(null); notify(`${result.created} created · ${result.skipped} skipped · ${result.failed} failed.`) }
    catch (e) { notify(e.message, true) } finally { setBusy(false) }
  }
  async function recheckImport() {
    setBusy(true)
    try { const corrected = await api(`/ingredients/import/${importPreview.batch_id}`, { method: 'PATCH', body: JSON.stringify({ title: 'Import preview', rows: importPreview.rows.map(row => Object.fromEntries(fields.map(field => [field, row.data[field] ?? '']))) }) }); setImportPreview(corrected); setImportDirty(false); notify('Rows revalidated.') }
    catch (e) { notify(e.message, true) } finally { setBusy(false) }
  }
  async function resumeImport(id) {
    try { const result = await api(`/ingredients/import/${id}`); setImportPreview(result); setImportDirty(false); setTab(2) } catch (e) { notify(e.message, true) }
  }
  async function loadDraft(id) {
    try { const draft = await api(`/ingredients/drafts/${id}`); setDraftId(draft.id); setRows(draft.rows.map(row => ({ ...makeRow(restaurant), ...row, key: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}` }))); setTab(1); notify('Draft reopened for editing.') } catch (e) { notify(e.message, true) }
  }
  async function deleteDraft(id) {
    if (!window.confirm('Delete this saved draft?')) return
    try { await api(`/ingredients/drafts/${id}`, { method: 'DELETE' }); setDrafts(prev => prev.filter(d => d.id !== id)); notify('Draft deleted.') } catch (e) { notify(e.message, true) }
  }
  async function copyPrevious(list) {
    const mapped = list.rows.map(row => restaurant ? ({ ingredient: row.ingredient, quantity: row.quantity, unit: row.unit, delivery_date: '', budget: row.budget ?? '' }) : ({ ingredient: row.ingredient, stock: row.stock, unit: row.unit, price: row.price, moq: row.moq, lead_time_days: row.lead_time_days, delivery_capacity: row.delivery_capacity ?? '' }))
    appendRows(mapped); notify('Copied records into a new editable draft. No orders were copied.')
  }
  async function useExisting() {
    const items = Object.values(selectedExisting)
    if (restaurant) {
      const draftRows = items.map(item => ({ ingredient: item.ingredient, quantity: item.quantity ?? '', unit: item.unit,
        delivery_date: item.delivery_date ?? '', budget: item.budget ?? '' }))
      if (!draftRows.length) return
      try {
        const saved = await api('/ingredients/drafts', { method: 'POST', body: JSON.stringify({ title: 'Requirements draft', rows: draftRows }) })
        setSelectedExisting({}); navigate(`/requirements?draft_id=${saved.id}`)
      } catch (e) { notify(e.message, true) }
      return
    }
    appendRows(items.map(item => restaurant ? ({ ingredient: item.ingredient, unit: item.unit, quantity: '', delivery_date: '', budget: '' }) : ({ ingredient: item.ingredient, unit: item.unit, stock: '', price: '', moq: '0', lead_time_days: '1', delivery_capacity: '' })))
    setSelectedExisting({})
  }
  async function selectAllFilteredExisting(checked) {
    if (!checked) {
      const visible = new Set(catalogue.map(item => `${item.ingredient}|${item.unit}`))
      setSelectedExisting(prev => Object.fromEntries(Object.entries(prev).filter(([key]) => !visible.has(key))))
      return
    }
    setBusy(true)
    try {
      const first = await api(`/ingredients/existing?q=${encodeURIComponent(search)}&category=${encodeURIComponent(existingFilters.category)}&unit_filter=${encodeURIComponent(existingFilters.unit)}&offset=0&limit=100`)
      const all = [...first.items]
      for (let offset = 100; offset < first.total; offset += 100) {
        const next = await api(`/ingredients/existing?q=${encodeURIComponent(search)}&category=${encodeURIComponent(existingFilters.category)}&unit_filter=${encodeURIComponent(existingFilters.unit)}&offset=${offset}&limit=100`)
        all.push(...next.items)
      }
      setSelectedExisting(prev => ({ ...prev, ...Object.fromEntries(all.map(item => [`${item.ingredient}|${item.unit}`, item])) }))
      notify(`${all.length} matching ingredients selected.`)
    } catch (e) { notify(e.message, true) } finally { setBusy(false) }
  }
  async function suggestCatalogue(e) {
    e.preventDefault(); setBusy(true)
    try {
      const result = await api('/ingredients/catalogue/suggestions', { method: 'POST', body: JSON.stringify({ standard_name: catalogueForm.standard_name, category: catalogueForm.category, compatible_units: catalogueForm.compatible_units.split(',').map(x => x.trim()).filter(Boolean), aliases: catalogueForm.aliases.split(',').map(x => x.trim()).filter(Boolean) }) })
      const firstUnit = result.compatible_units[0]
      const key = `${result.standard_name}|${firstUnit}`
      const item = { source: 'suggestion', ingredient: result.standard_name, unit: firstUnit, category: result.category, compatible_units: result.compatible_units, aliases: [], pending_review: true }
      setCatalogue(prev => [item, ...prev]); setCatalogueTotal(prev => prev + 1); setSelectedExisting(prev => ({ ...prev, [key]: item }))
      setCatalogueForm({ standard_name: '', category: 'Other', compatible_units: 'kg,g', aliases: '' }); notify('New ingredient is selected for this draft and is pending administrator verification in the shared catalogue.')
    }
    catch (e) { notify(e.message, true) } finally { setBusy(false) }
  }
  async function reviewCatalogue(ingredientId, aliasId = null) {
    try {
      await api(aliasId ? `/ingredients/catalogue/aliases/${aliasId}/verify` : `/ingredients/catalogue/${ingredientId}/verify`, { method: 'PATCH' })
      const refreshed = await api(`/ingredients/catalogue?q=${encodeURIComponent(search)}&include_pending=true&offset=${page * 50}&limit=50`)
      setCatalogue(refreshed.items || []); setCatalogueTotal(refreshed.total || 0); notify(aliasId ? 'Alias verified.' : 'Ingredient verified.')
    } catch (e) { notify(e.message, true) }
  }
  async function applyBulkEdit() {
    const ids = selectedRows
    const changes = Object.fromEntries(Object.entries(bulkChanges).filter(([, v]) => v !== ''))
    if (!ids.length || !Object.keys(changes).length) return notify('Select records and enter at least one change.', true)
    const numeric = restaurant ? ['quantity', 'budget'] : ['stock', 'price', 'moq', 'lead_time_days', 'delivery_capacity']
    for (const key of numeric) if (key in changes && changes[key] !== null) changes[key] = Number(changes[key])
    if (restaurant && changes.budget === '') changes.budget = null
    if (!window.confirm(`Preview: update ${ids.length} selected records with ${Object.keys(changes).join(', ')}?`)) return
    setBusy(true)
    try { const result = await api('/ingredients/bulk-update', { method: 'POST', body: JSON.stringify({ ids, changes }) }); setImportSummary(result); notify(`${result.updated} updated · ${result.failed} failed.`); setSelectedRows([]); setBulkChanges({}); await refreshRecords(false, page * 50, search) }
    catch (e) { notify(e.message, true) } finally { setBusy(false) }
  }
  async function archiveAction(action, includeArchived = false, archivedOnly = false) {
    if (!selectedRows.length) return notify('Select at least one record.', true)
    const label = action === 'delete' ? 'Delete eligible records? Records linked to orders will be retained or archived.' : `${action === 'archive' ? 'Archive' : 'Restore'} ${selectedRows.length} selected records?`
    if (!window.confirm(label)) return
    setBusy(true)
    try { const result = await api('/ingredients/archive', { method: 'POST', body: JSON.stringify({ ids: selectedRows, action }) }); setImportSummary(result); notify(`${result.succeeded} completed · ${result.failed} failed.`); setSelectedRows([]); await refreshRecords(includeArchived, page * 50, search, archivedOnly) }
    catch (e) { notify(e.message, true) } finally { setBusy(false) }
  }

  const isArchivedView = tab === 8
  return <div className="smart-manager">
    <div className="page-title"><div><div className="eyebrow"><span/>SMART PROCUREMENT</div><h1>Smart Ingredient Manager</h1><p>{admin ? 'Review standardized ingredient and alias suggestions.' : `Manage your ${restaurant ? 'restaurant requirements' : 'supplier listings'} in organized batches.`}</p></div><span className="role-tag">{admin ? 'Catalogue admin' : restaurant ? 'Restaurant' : 'Supplier'}</span></div>
    {!admin && <div className="smart-tabs" role="tablist">{TABS.map((name, index) => <button key={name} role="tab" aria-selected={tab === index} className={tab === index ? 'active' : ''} onClick={() => { setTab(index); setSelectedRows([]) }}>{name}</button>)}</div>}
    {(error || message) && <div className={`alert ${error ? 'error' : 'success'}`} role="status">{error || message}<button className="alert-close" onClick={() => { setError(''); setMessage('') }} aria-label="Dismiss">×</button></div>}
    {importSummary && <section className="panel bulk-summary"><strong>Operation summary</strong><span>{JSON.stringify(importSummary)}</span></section>}

    {tab === 0 && <Overview records={records} recordCount={totalRecords} drafts={drafts} previous={previous} onTab={setTab} restaurant={restaurant}/>}
    {tab === 1 && <section className="panel bulk-panel"><div className="panel-head"><div><div className="eyebrow">MULTI-ROW ENTRY</div><h3>{restaurant ? 'Save restaurant ingredients' : 'Publish listings in bulk'}</h3><p className="subtle">{restaurant ? 'Saved ingredient data stays private here. Create supplier-visible requests from the Requirements page.' : 'Supplier listings publish to your catalogue when saved.'} · {validCount} valid · {invalidCount - duplicateRows.size} invalid · {duplicateRows.size} duplicates · {rows.length} total</p></div><div className="bulk-actions"><button className="btn secondary" onClick={() => setRows(prev => [...prev, makeRow(restaurant)])}><Plus size={15}/>Add row</button><button className="btn secondary" onClick={saveDraft} disabled={busy}><Save size={15}/>Save draft</button></div></div>
      <div className="bulk-toolbar"><button className="quiet-btn" onClick={() => setSelectedRows(rows.map(r => r.key))}>Select all</button><button className="quiet-btn" onClick={() => setSelectedRows([])}>Clear selection</button><button className="quiet-btn danger-text" onClick={() => { if (window.confirm('Clear every unsaved row from this list?')) { setRows([]); setSelectedRows([]) } }}><Trash2 size={14}/>Clear all rows</button><button className="quiet-btn" onClick={() => setTab(2)}><Upload size={14}/>Import file</button></div>
      {rows.length ? <div className="table-wrap"><table className="smart-table"><thead><tr><th><input type="checkbox" checked={rows.length > 0 && selectedRows.length === rows.length} onChange={e => setSelectedRows(e.target.checked ? rows.map(r => r.key) : [])}/></th><th>#</th>{fields.map(field => <th key={field}>{field.replaceAll('_', ' ')}</th>)}<th>Actions</th></tr></thead><tbody>{rows.map((row, index) => <React.Fragment key={row.key}><tr><td><input type="checkbox" checked={selectedRows.includes(row.key)} onChange={e => setSelectedRows(prev => e.target.checked ? [...prev, row.key] : prev.filter(k => k !== row.key))}/></td><td>{index + 1}</td>{fields.map(field => <td key={field}><input aria-label={`Row ${index + 1} ${field}`} type={field === 'delivery_date' ? 'date' : ['quantity','budget','stock','price','moq','lead_time_days','delivery_capacity'].includes(field) ? 'number' : 'text'} min={field === 'budget' || field === 'lead_time_days' || field === 'moq' ? '0' : field === 'delivery_date' ? undefined : '0.000001'} step={field === 'budget' || field === 'lead_time_days' ? '1' : ['quantity','stock','price','moq','delivery_capacity'].includes(field) ? 'any' : undefined} value={row[field] ?? ''} onChange={e => updateRow(row.key, field, e.target.value)} placeholder={field.replaceAll('_', ' ')}/></td>)}<td><button className="quiet-btn danger-text" aria-label={`Delete row ${index + 1}`} onClick={() => setRows(prev => prev.filter(r => r.key !== row.key))}><Trash2 size={14}/></button></td></tr>{localErrors[index].length > 0 && <tr className="row-error"><td/><td colSpan={fields.length + 2}>{localErrors[index].join(' ')}</td></tr>}</React.Fragment>)}</tbody></table></div> : <div className="empty"><div className="empty-icon"><Plus size={18}/></div><strong>No rows yet</strong><p>Add a row, import a file, or select ingredients you already use.</p><button className="btn primary" onClick={() => setRows([makeRow(restaurant)])}><Plus size={15}/>Start a list</button></div>}
      <div className="form-actions"><button className="btn primary" disabled={busy || validCount === 0} onClick={submitBulk}>{busy ? 'Saving…' : restaurant ? `Save ${validCount} ingredient records` : `Publish ${validCount} listings`}<Check size={15}/></button></div>
    </section>}

    {tab === 2 && <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">FILE IMPORT</div><h3>Excel / CSV import preview</h3><p className="subtle">CSV and XLSX only · maximum 2 MB and 500 rows. Uploads are staged until you confirm.</p></div><FileSpreadsheet size={19}/></div>
      <div className="manager-toolbar"><button className="btn secondary" onClick={() => download('/ingredients/template?format=csv', `cpsid-${user.role}-template.csv`)}><Download size={15}/>CSV template</button><button className="btn secondary" onClick={() => download('/ingredients/template?format=xlsx', `cpsid-${user.role}-template.xlsx`)}><Download size={15}/>Excel template</button><label className="btn primary import-file"><Upload size={15}/>{busy ? 'Uploading…' : 'Choose file'}<input type="file" accept=".csv,.xlsx" disabled={busy} onChange={e => { uploadFile(e.target.files?.[0]); e.target.value='' }}/></label></div>
      <div className={`upload-drop ${draggingFile?'dragging':''}`} onDragOver={e=>{e.preventDefault();setDraggingFile(true)}} onDragLeave={()=>setDraggingFile(false)} onDrop={e=>{e.preventDefault();setDraggingFile(false);uploadFile(e.dataTransfer.files?.[0])}}><FileSpreadsheet size={20}/><strong>Drag your {restaurant?'ingredient requirements':'stock / price list'} here</strong><span>CSV or Excel · 2 MB max · preview and fix rows before confirming import.</span></div>
      {importPreview && <><small className="field-hint">Edit or remove rows, then recheck to stage your changes before confirming.</small><div className="import-counts">{Object.entries(importPreview.summary || {}).filter(([,v]) => typeof v === 'number').map(([key,value]) => <div key={key}><strong>{value}</strong><small>{key.replaceAll('_',' ')}</small></div>)}</div><div className="table-wrap"><table className="smart-table"><thead><tr><th>Row</th>{fields.map(f=><th key={f}>{f.replaceAll('_',' ')}</th>)}<th>Validation</th><th>Remove</th></tr></thead><tbody>{importPreview.rows?.map((row,index)=><tr key={index} className={row.status !== 'valid' ? 'row-error' : ''}><td>{row.row}</td>{fields.map(f=><td key={f}><input type={f==='delivery_date'?'date':['quantity','budget','stock','price','moq','lead_time_days','delivery_capacity'].includes(f)?'number':'text'} step={f==='budget'||f==='lead_time_days'?'1':'any'} value={row.data?.[f] instanceof Date ? row.data[f].toISOString().slice(0,10) : (row.data?.[f] ?? '')} onChange={e=>{setImportDirty(true);setImportPreview(prev=>({...prev,rows:prev.rows.map((item,i)=>i===index?{...item,data:{...item.data,[f]:e.target.value}}:item)}))}}/></td>)}<td><strong>{row.status}</strong><small>{row.errors?.join(' ')}</small></td><td><button className="quiet-btn danger-text" onClick={()=>{setImportDirty(true);setImportPreview(prev=>({...prev,rows:prev.rows.filter((_,i)=>i!==index)}))}} aria-label="Remove import row"><Trash2 size={13}/></button></td></tr>)}</tbody></table></div><div className="form-actions"><button className="btn secondary" onClick={recheckImport} disabled={busy}>Recheck edited rows</button><button className="btn secondary" onClick={() => download(`/ingredients/import/${importPreview.batch_id}/errors.csv`,`cpsid-import-${importPreview.batch_id}-errors.csv`)}><Download size={14}/>Failed rows</button><button className="btn secondary" onClick={async()=>{if(window.confirm('Cancel this staged import?')){await api(`/ingredients/import/${importPreview.batch_id}`,{method:'DELETE'});setImportPreview(null)}}}>Cancel</button><button className="btn primary" onClick={confirmImport} disabled={busy||importDirty||!importPreview.rows?.length}>{busy?'Importing…':importDirty?'Recheck before import':'Confirm import'}</button></div></>}
      {!importPreview && <div className="empty"><div className="empty-icon"><FileSpreadsheet size={18}/></div><strong>Preview before saving</strong><p>Duplicate, missing, invalid and incompatible rows will be shown before any listings or requirements are created.</p></div>}
    </section>}

    {tab === 3 && <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">SEARCH &amp; ADD</div><h3>Find ingredients for your {restaurant?'requirements':'listings'}</h3><p className="subtle">Search the verified shared catalogue and your account history by name, alias, or category. Selected ingredients stay selected as you search and page.</p></div></div><label className="search-field"><Search size={15}/><input aria-label="Search ingredients" placeholder="Search name, verified alias, or category" value={search} onChange={e=>{setSearch(e.target.value);setPage(0)}}/></label><div className="form-grid search-filters"><label>Category<select value={existingFilters.category} onChange={e=>{setExistingFilters({...existingFilters,category:e.target.value});setPage(0)}}><option value="">All categories</option>{existingOptions.categories.map(c=><option key={c}>{c}</option>)}</select></label><label>Compatible unit<select value={existingFilters.unit} onChange={e=>{setExistingFilters({...existingFilters,unit:e.target.value});setPage(0)}}><option value="">All units</option>{existingOptions.units.map(u=><option key={u}>{u}</option>)}</select></label></div><div className="selection-toolbar"><label><input type="checkbox" disabled={busy||catalogueTotal===0} checked={catalogue.length>0&&catalogue.every(item=>selectedExisting[`${item.ingredient}|${item.unit}`])} onChange={e=>selectAllFilteredExisting(e.target.checked)}/> Select all {catalogueTotal} filtered results</label><strong>{Object.keys(selectedExisting).length} selected</strong></div><div className="existing-list">{catalogue.map((item,index)=><label key={`${item.ingredient}-${item.unit}-${index}`}><input type="checkbox" checked={!!selectedExisting[`${item.ingredient}|${item.unit}`]} onChange={e=>{const key=`${item.ingredient}|${item.unit}`;setSelectedExisting(prev=>{const next={...prev};if(e.target.checked)next[key]=item;else delete next[key];return next})}}/><span><strong>{item.ingredient}</strong><small>{item.unit} · {item.category} · {item.source==='catalogue'?'Verified catalogue':item.pending_review?'New suggestion · pending review':'Your account'}</small></span><small>{item.compatible_units?.join(', ')}{item.aliases?.length?` · ${item.aliases.join(', ')}`:''}</small></label>)}{!catalogue.length&&<p className="subtle">No matching ingredients found. You can suggest a new ingredient below.</p>}</div><Pager page={page} total={catalogueTotal} setPage={setPage}/>{Object.keys(selectedExisting).length>0&&<div className="selected-chips"><strong>Selected ingredients</strong>{Object.entries(selectedExisting).map(([key,item])=><button key={key} className="quiet-btn" onClick={()=>setSelectedExisting(prev=>{const next={...prev};delete next[key];return next})}>{item.ingredient} · {item.unit}<X size={13}/></button>)}</div>}<div className="form-actions"><button className="btn primary" disabled={!Object.keys(selectedExisting).length} onClick={useExisting}>{restaurant?'Create Requirements':'Add selected to listings table'} <Plus size={15}/></button></div><form className="catalogue-suggest" onSubmit={suggestCatalogue}><h4>Can’t find an ingredient?</h4><p className="subtle">Create a new ingredient suggestion. It is immediately selectable in this draft and remains pending shared-catalogue verification.</p><div className="form-grid"><label>Ingredient name<input required minLength="2" value={catalogueForm.standard_name} onChange={e=>setCatalogueForm({...catalogueForm,standard_name:e.target.value})}/></label><label>Category<input value={catalogueForm.category} onChange={e=>setCatalogueForm({...catalogueForm,category:e.target.value})}/></label><label>Compatible units (comma separated)<input required value={catalogueForm.compatible_units} onChange={e=>setCatalogueForm({...catalogueForm,compatible_units:e.target.value})}/></label><label>Suggested aliases<input value={catalogueForm.aliases} onChange={e=>setCatalogueForm({...catalogueForm,aliases:e.target.value})}/></label></div><button className="btn secondary" disabled={busy||!catalogueForm.standard_name.trim()}>Create and select ingredient</button></form></section>}

    {tab === 4 && <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">STANDARDIZED MASTER DATA</div><h3>{admin ? 'Catalogue verification queue' : 'Ingredient catalogue'}</h3><p className="subtle">Only explicit verified aliases are normalized. New suggestions remain pending administrator review.</p></div><ShieldCheck size={18}/></div><label className="search-field"><Search size={15}/><input placeholder="Search name, alias or category" value={search} onChange={e=>{setSearch(e.target.value);setPage(0)}}/></label><div className="table-wrap"><table><thead><tr><th>STANDARD NAME</th><th>CATEGORY</th><th>COMPATIBLE UNITS</th><th>ALIASES</th>{admin&&<th>REVIEW</th>}</tr></thead><tbody>{catalogue.map(item=><tr key={item.id}><td><strong>{item.standard_name}</strong><small>{item.verified?'Verified':'Pending review'}</small></td><td>{item.category}</td><td>{item.compatible_units?.join(', ')}</td><td>{item.aliases?.join(', ') || '—'}{admin&&item.alias_items?.filter(a=>!a.verified).map(a=><button key={a.id} className="quiet-btn" onClick={()=>reviewCatalogue(item.id,a.id)}>Verify “{a.alias}”</button>)}</td>{admin&&<td>{item.verified?'Approved':<button className="btn secondary" onClick={()=>reviewCatalogue(item.id)}>Verify ingredient</button>}</td>}</tr>)}</tbody></table></div><Pager page={page} total={catalogueTotal} setPage={setPage}/>{!admin&&<form className="catalogue-suggest" onSubmit={suggestCatalogue}><h4>Suggest a catalogue ingredient</h4><div className="form-grid"><label>Standard name<input required value={catalogueForm.standard_name} onChange={e=>setCatalogueForm({...catalogueForm,standard_name:e.target.value})}/></label><label>Category<input required value={catalogueForm.category} onChange={e=>setCatalogueForm({...catalogueForm,category:e.target.value})}/></label><label>Compatible units<input required value={catalogueForm.compatible_units} onChange={e=>setCatalogueForm({...catalogueForm,compatible_units:e.target.value})}/><small>Comma separated, for example kg,g</small></label><label>Possible aliases<input value={catalogueForm.aliases} onChange={e=>setCatalogueForm({...catalogueForm,aliases:e.target.value})}/><small>Aliases are unverified until admin review.</small></label></div><button className="btn secondary" disabled={busy}>Submit for review</button></form>}</section>}

    {tab === 5 && <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">PREVIOUS RECORDS</div><h3>Copy a previous list</h3><p className="subtle">Copy selected ingredient records into a fresh draft. Previous orders are never copied as new orders.</p></div></div>{previous.map((list,index)=><PreviousList key={`${list.date}-${index}`} list={list} fields={fields} onCopy={copyPrevious}/>)}{!previous.length&&<div className="empty"><div className="empty-icon"><Copy size={18}/></div><strong>No previous lists</strong><p>Your saved requirements or listings will appear here.</p></div>}</section>}

    {tab === 6 && <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">BULK EDIT</div><h3>Update existing records</h3><p className="subtle">Select rows and preview field changes. Records outside your account are never returned or updated.</p></div><button className="quiet-btn" onClick={()=>refreshRecords(false,page*50,search)}><Activity size={14}/>Refresh</button></div><label className="search-field"><Search size={15}/><input placeholder="Filter records" value={search} onChange={e=>{setSearch(e.target.value);setPage(0)}}/></label><RecordTable records={records} selected={selectedRows} setSelected={setSelectedRows}/><Pager page={page} total={totalRecords} setPage={setPage}/><div className="bulk-edit-controls"><div className="form-grid">{(restaurant?['quantity','delivery_date','budget']:['stock','price','moq','lead_time_days','delivery_capacity']).map(field=><label key={field}>{field.replaceAll('_',' ')}<input type={field==='delivery_date'?'date':'number'} step={field==='budget'||field==='lead_time_days'?'1':'any'} placeholder="Leave blank to keep unchanged" value={bulkChanges[field]??''} onChange={e=>setBulkChanges({...bulkChanges,[field]:e.target.value})}/></label>)}</div><p className="subtle">Preview: {selectedRows.length} selected · {Object.entries(bulkChanges).filter(([,v])=>v!=='').map(([k,v])=>`${k.replaceAll('_',' ')} → ${v}`).join(' · ') || 'No changes entered'}</p><button className="btn primary" disabled={busy||!selectedRows.length} onClick={applyBulkEdit}>Review and apply changes</button></div></section>}

    {tab === 7 && <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">SAVED WORK</div><h3>Drafts</h3><p className="subtle">Drafts are private to your account and never create published listings or requirements by themselves.</p></div><Clock3 size={18}/></div>{drafts.map(d=><div className="draft-card" key={d.id}><div><strong>{d.title}</strong><small>{d.rows.length} rows · Updated {new Date(d.updated_at).toLocaleString()}</small></div><div><button className="btn secondary" onClick={()=>loadDraft(d.id)}>Resume</button><button className="quiet-btn danger-text" onClick={()=>deleteDraft(d.id)}><Trash2 size={14}/>Delete</button></div></div>)}{!drafts.length&&<div className="empty"><div className="empty-icon"><Save size={18}/></div><strong>No saved drafts</strong><p>Ingredient rows autosave here after you begin editing.</p></div>}</section>}

    {tab === 8 && <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">RECORD MANAGEMENT</div><h3>Archived records</h3><p className="subtle">Order-linked records stay retained. Supplier listings use the existing inactive state when archived.</p></div></div><label className="search-field"><Search size={15}/><input placeholder="Filter archived records" value={search} onChange={e=>{setSearch(e.target.value);setPage(0)}}/></label><RecordTable records={records.filter(r=>r.archived)} selected={selectedRows} setSelected={setSelectedRows}/><Pager page={page} total={totalRecords} setPage={setPage}/><div className="form-actions"><button className="btn secondary" disabled={!selectedRows.length} onClick={()=>archiveAction('restore',true,true)}><RotateCcw size={15}/>Restore selected</button><button className="btn destructive" disabled={!selectedRows.length} onClick={()=>archiveAction('delete',true,true)}><Trash2 size={15}/>Delete where permitted</button></div></section>}

    {tab === 9 && <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">IMPORT AUDIT</div><h3>Import history</h3><p className="subtle">Review staged previews, confirmed imports and row-level results.</p></div></div>{history.map(item=><div className="draft-card" key={item.id}><div><strong>{item.filename}</strong><small>{item.status} · {new Date(item.created_at).toLocaleString()} · {item.summary.total ?? 0} rows</small></div><div><span className="soft-tag">{item.summary.created ?? item.summary.valid ?? 0} created / valid</span>{item.status==='preview'&&<button className="btn secondary" onClick={()=>resumeImport(item.id)}>Resume preview</button>}<button className="quiet-btn" onClick={()=>download(`/ingredients/import/${item.id}/errors.csv`,`cpsid-import-${item.id}-errors.csv`)}><Download size={14}/>Error report</button></div></div>)}{!history.length&&<div className="empty"><div className="empty-icon"><FileSpreadsheet size={18}/></div><strong>No import history</strong><p>Uploaded previews and confirmed imports will be listed here.</p></div>}</section>}
  </div>
}

function Overview({ records, recordCount, drafts, previous, onTab, restaurant }) {
  return <><div className="smart-overview-grid"><div className="stat-card"><div className="stat-label">Active ingredient records</div><div className="stat-value">{recordCount}</div><div className="stat-note">Across your account</div></div><div className="stat-card"><div className="stat-label">Saved drafts</div><div className="stat-value">{drafts.length}</div><div className="stat-note">Private to this account</div></div><div className="stat-card"><div className="stat-label">Previous lists</div><div className="stat-value">{previous.length}</div><div className="stat-note">Reusable {restaurant ? 'requirements' : 'catalogue lists'}</div></div></div><section className="panel manager-shortcuts"><div className="panel-head"><div><div className="eyebrow">SMART INGREDIENT WORKFLOW</div><h3>Choose where to start</h3><p className="subtle">Bulk entry, file import and saved lists all stay editable until you submit.</p></div></div><div className="shortcut-grid">{[[1,'Bulk Add','Build a multi-row list'],[2,'Excel / CSV Import','Preview and validate a workbook'],[3,'Existing Ingredients','Reuse account or catalogue names'],[4,'Ingredient Catalogue','Search standardized names and aliases'],[5,'Previous Lists','Copy requirements or listings'],[7,'Drafts','Resume autosaved work']].map(([i,title,desc])=><button key={i} onClick={()=>onTab(i)}><span>{title}</span><small>{desc}</small><ChevronRight size={15}/></button>)}</div></section></>
}

function PreviousList({ list, fields, onCopy }) {
  const [chosen,setChosen]=useState([])
  return <div className="previous-list"><div className="previous-head"><strong>{list.title}</strong><small>{list.rows.length} records</small><button className="quiet-btn" onClick={()=>setChosen(chosen.length===list.rows.length?[]:list.rows.map(row=>row.id))}>{chosen.length===list.rows.length?'Clear':'Select all'}</button><button className="btn secondary" disabled={!chosen.length} onClick={()=>onCopy({...list,rows:list.rows.filter(row=>chosen.includes(row.id))})}><Copy size={14}/>Copy selected</button></div>{list.rows.map(row=><label key={row.id}><input type="checkbox" checked={chosen.includes(row.id)} onChange={e=>setChosen(prev=>e.target.checked?[...prev,row.id]:prev.filter(id=>id!==row.id))}/><span>{row.ingredient}</span><small>{row.unit} · {row.quantity ?? row.stock}</small></label>)}</div>
}

function RecordTable({ records, selected, setSelected }) {
  const restaurantRows = records[0]?.kind === 'saved_ingredient'
  return records.length ? <div className="table-wrap"><table className="smart-table"><thead><tr><th><input type="checkbox" checked={records.length>0&&records.every(r=>selected.includes(r.id))} onChange={e=>setSelected(e.target.checked?records.map(r=>r.id):[])}/></th><th>INGREDIENT</th><th>UNIT</th><th>{restaurantRows?'QUANTITY / DATE':'STOCK / PRICE'}</th><th>STATUS</th></tr></thead><tbody>{records.map(r=><tr key={`${r.kind}-${r.id}`}><td><input type="checkbox" checked={selected.includes(r.id)} onChange={e=>setSelected(prev=>e.target.checked?[...prev,r.id]:prev.filter(id=>id!==r.id))}/></td><td><strong>{r.ingredient}</strong><small>#{r.id}</small></td><td>{r.unit}</td><td>{restaurantRows?`${r.quantity} · ${r.delivery_date} · ${r.budget == null ? 'Flexible' : `₹${Number(r.budget).toFixed(0)}`}`:`${r.stock} · ₹${Number(r.price).toFixed(2)}`}</td><td><span className={`status ${r.archived?'status-archived':'status-open'}`}>{r.status}</span></td></tr>)}</tbody></table></div> : <div className="empty"><div className="empty-icon"><Archive size={18}/></div><strong>No records in this view</strong><p>There are no matching records for your account.</p></div>
}

function Pager({ page, total, setPage }) {
  const last = Math.max(0,Math.ceil(total/50)-1)
  return <div className="manager-pager"><small>{total} records · page {page+1} of {last+1}</small><button className="quiet-btn" disabled={page===0} onClick={()=>setPage(page-1)}><ChevronLeft size={14}/>Previous</button><button className="quiet-btn" disabled={page>=last} onClick={()=>setPage(page+1)}>Next<ChevronRight size={14}/></button></div>
}
