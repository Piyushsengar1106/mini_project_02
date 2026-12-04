import React, { useEffect, useMemo, useState } from 'react'
import { Check, ChevronLeft, ChevronRight, Download, FileSpreadsheet, Plus, Search, Save, Trash2, Upload, X } from 'lucide-react'

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000/api'
const today = () => new Date().toISOString().slice(0, 10)
const makeRow = item => ({ key: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`, ingredient: item?.ingredient || '', quantity: item?.quantity ?? '', unit: item?.unit || '', budget: item?.budget ?? '', delivery_date: item?.delivery_date || '', importErrors: item?.importErrors || [] })

async function request(path, options = {}) {
  const token = localStorage.getItem('cpsid_token')
  const headers = { ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }), ...(token ? { Authorization: `Bearer ${token}` } : {}), ...options.headers }
  let response
  try { response = await fetch(`${API}${path}`, { ...options, headers }) } catch { throw new Error(`CPSID API is unreachable at ${API}.`) }
  if (response.status === 204) return null
  const type = response.headers.get('content-type') || ''
  const body = type.includes('json') ? await response.json().catch(() => ({})) : await response.blob()
  if (!response.ok) throw new Error(body?.detail || `Request failed (${response.status})`)
  return body
}

function errorsFor(row) {
  const errors = [...(row.importErrors || [])]
  if (!row.ingredient.trim()) errors.push('Ingredient name is required.')
  if (!row.unit.trim()) errors.push('Unit is required.')
  if (row.quantity === '' || !Number.isFinite(Number(row.quantity)) || Number(row.quantity) <= 0) errors.push('Quantity must be greater than zero.')
  if (row.budget !== '' && (!Number.isInteger(Number(row.budget)) || Number(row.budget) <= 0)) errors.push('Budget must be a positive whole number of rupees.')
  if (!row.delivery_date || row.delivery_date < today()) errors.push('Delivery date must be today or later.')
  return errors
}

function cleanName(value) { return value.trim().toLocaleLowerCase().replace(/\s+/g, ' ') }

export default function RequirementsComposer({ onClose, onSubmitted, notify }) {
  const [rows, setRows] = useState([]), [selected, setSelected] = useState([]), [selectedIngredients, setSelectedIngredients] = useState([]), [selectedIngredientItems, setSelectedIngredientItems] = useState({}), [review, setReview] = useState(false), [draggingFile, setDraggingFile] = useState(false)
  const [search, setSearch] = useState(''), [filters, setFilters] = useState({ category: '', unit: '' }), [options, setOptions] = useState({ categories: [], units: [] })
  const [results, setResults] = useState([]), [resultTotal, setResultTotal] = useState(0), [searchPage, setSearchPage] = useState(0)
  const [chosenPrevious, setChosenPrevious] = useState({}), [previous, setPrevious] = useState([]), [drafts, setDrafts] = useState([])
  const [draftId, setDraftId] = useState(null), [bulkEdit, setBulkEdit] = useState({}), [showBulkEdit, setShowBulkEdit] = useState(false)
  const [newIngredient, setNewIngredient] = useState({ ingredient: '', category: 'Other', unit: 'kg', aliases: '' })
  const [message, setMessage] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false), [operationSummary, setOperationSummary] = useState(null)
  const [duplicates, validRows] = useMemo(() => {
    const first = new Map(), duplicateSet = new Set(), issueRows = rows.map(errorsFor), aliases = new Map()
    for (const item of [...results, ...Object.values(selectedIngredientItems)]) {
      const standard = cleanName(item.ingredient)
      aliases.set(standard, standard)
      for (const alias of item.aliases || []) aliases.set(cleanName(alias), standard)
    }
    rows.forEach((row, index) => { if (!row.ingredient.trim() || !row.unit.trim()) return; const canonical = aliases.get(cleanName(row.ingredient)) || cleanName(row.ingredient); const key = `${canonical}|${row.unit.trim().toLocaleLowerCase()}|${row.delivery_date}`; if (first.has(key)) duplicateSet.add(index); else first.set(key, index) })
    return [duplicateSet, rows.filter((_, index) => issueRows[index].length === 0 && !duplicateSet.has(index))]
  }, [rows, results, selectedIngredientItems])
  const totalInvalid = rows.length - validRows.length - duplicates.size

  useEffect(() => {
    let alive = true
    const load = async () => {
      try {
        const params = new URLSearchParams({ q: search, category: filters.category, unit_filter: filters.unit, offset: String(searchPage * 50), limit: '50' })
        const [ingredients, oldLists, savedDrafts] = await Promise.all([
          request(`/ingredients/existing?${params}`), request('/requirements/previous'), request('/ingredients/drafts')
        ])
        if (!alive) return
        setResults(ingredients.items || []); setResultTotal(ingredients.total || 0)
        setOptions({ categories: ingredients.categories || [], units: ingredients.units || [] })
        setPrevious(oldLists || []); setDrafts(savedDrafts || [])
      } catch (e) { if (alive) setError(e.message) }
    }
    load(); return () => { alive = false }
  }, [search, filters.category, filters.unit, searchPage])

  useEffect(() => {
    if (!rows.length) return undefined
    const timer = setTimeout(async () => {
      try {
        const body = { title: 'Requirements draft', rows: rows.map(({ key, ...row }) => row) }
        if (draftId) await request(`/ingredients/drafts/${draftId}`, { method: 'PUT', body: JSON.stringify(body) })
        else { const saved = await request('/ingredients/drafts', { method: 'POST', body: JSON.stringify(body) }); setDraftId(saved.id) }
      } catch { /* Draft remains available in the current form; explicit save reports failures. */ }
    }, 900)
    return () => clearTimeout(timer)
  }, [rows, draftId])

  const updateRow = (key, field, value) => setRows(prev => prev.map(row => row.key === key ? { ...row, [field]: value, importErrors: [] } : row))
  function addRows(items) {
    if (rows.length + items.length > 500) { setError('A requirements draft can contain at most 500 rows.'); return }
    setRows(prev => [...prev, ...items.map(makeRow)])
  }
  const addRow = item => addRows([item || {}])
  const selectedKeys = results.map(item => `${item.ingredient}|${item.unit}`)
  const allCurrentSelected = selectedKeys.length > 0 && selectedKeys.every(key => selectedIngredients.includes(key))

  async function selectFiltered(checked) {
    if (!checked) { setSelectedIngredients([]); setSelectedIngredientItems({}); return }
    setBusy(true)
    try {
      const all = []
      for (let offset = 0; offset < resultTotal; offset += 100) {
        const params = new URLSearchParams({ q: search, category: filters.category, unit_filter: filters.unit, offset: String(offset), limit: '100' })
        const page = await request(`/ingredients/existing?${params}`); all.push(...page.items)
      }
      setSelectedIngredients(prev => [...new Set([...prev, ...all.map(item => `${item.ingredient}|${item.unit}`)])])
      setSelectedIngredientItems(prev => ({ ...prev, ...Object.fromEntries(all.map(item => [`${item.ingredient}|${item.unit}`, item])) }))
      setMessage(`${all.length} matching ingredients selected.`)
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }

  function addSelected() {
    const selectedItems = selectedIngredients.map(key => selectedIngredientItems[key]).filter(Boolean)
    addRows(selectedItems); setSelectedIngredients([]); setSelectedIngredientItems({})
  }

  async function importFile(file) {
    if (!file) return
    if (!/\.(csv|xlsx)$/i.test(file.name)) { setError('Choose a .csv or .xlsx file.'); return }
    if (file.size > 2 * 1024 * 1024) { setError('File is larger than 2 MB. Split the file or save it as CSV.'); return }
    setBusy(true); setError(''); setMessage('')
    try {
      const data = new FormData(); data.append('file', file)
      const preview = await request('/ingredients/import/preview', { method: 'POST', body: data })
      const imported = (preview.rows || []).map(item => makeRow({ ...(item.data || {}), importErrors: item.status === 'invalid' ? (item.errors || []) : [] }))
      if (rows.length + imported.length > 500) { await request(`/ingredients/import/${preview.batch_id}`, { method: 'DELETE' }).catch(() => {}); setError('This import would exceed the 500-row requirements limit. Remove draft rows or split the file into smaller submissions.'); return }
      addRows(imported)
      await request(`/ingredients/import/${preview.batch_id}`, { method: 'DELETE' }).catch(() => {})
      setMessage(`Added ${imported.length} imported rows to this unsent draft. Review errors in the table; no requirements were submitted.`)
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }

  async function addNewIngredient(e) {
    e.preventDefault(); setBusy(true); setError('')
    try {
      const result = await request('/ingredients/catalogue/suggestions', { method: 'POST', body: JSON.stringify({
        standard_name: newIngredient.ingredient, category: newIngredient.category,
        compatible_units: [newIngredient.unit], aliases: newIngredient.aliases.split(',').map(v => v.trim()).filter(Boolean)
      }) })
      addRow({ ingredient: result.standard_name, unit: newIngredient.unit })
      setNewIngredient({ ingredient: '', category: 'Other', unit: 'kg', aliases: '' })
      setMessage('Ingredient added to this draft. The shared catalogue suggestion is pending administrator review.')
    } catch (e2) { setError(e2.message) } finally { setBusy(false) }
  }

  async function loadDraft(id) {
    setBusy(true)
    try {
      const draft = await request(`/ingredients/drafts/${id}`)
      setRows(draft.rows.map(makeRow)); setDraftId(draft.id); setReview(false); setMessage('Requirements draft resumed.')
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  async function saveDraft() {
    setBusy(true)
    try {
      const body = { title: 'Requirements draft', rows: rows.map(({ key, ...row }) => row) }
      const result = draftId ? await request(`/ingredients/drafts/${draftId}`, { method: 'PUT', body: JSON.stringify(body) }) : await request('/ingredients/drafts', { method: 'POST', body: JSON.stringify(body) })
      if (result?.id) setDraftId(result.id)
      setMessage('Requirements draft saved to your account.')
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  function applyBulkEdit() {
    const changes = Object.fromEntries(Object.entries(bulkEdit).filter(([, value]) => value !== ''))
    if (!selected.length || !Object.keys(changes).length) { setError('Select draft rows and enter at least one bulk edit value.'); return }
    const keys = new Set(selected)
    setRows(prev => prev.map(row => keys.has(row.key) ? { ...row, ...changes, importErrors: [] } : row))
    setBulkEdit({}); setSelected([]); setShowBulkEdit(false); setMessage('Bulk changes applied to the draft. Review each row before submission.')
  }

  async function postAll() {
    const toSend = rows.filter((row, index) => !errorsFor(row).length && !duplicates.has(index))
    if (!toSend.length) { setError('There are no valid, nonduplicate rows to submit. Edit the highlighted rows first.'); return }
    if (!window.confirm(`Submit ${toSend.length} valid requirements to suppliers now?`)) return
    setBusy(true); setError(''); setOperationSummary(null)
    try {
      const result = await request('/requirements/bulk', { method: 'POST', body: JSON.stringify({ rows: toSend.map(({ key, importErrors, ...row }) => ({ ...row, quantity: Number(row.quantity), budget: row.budget === '' ? null : Number(row.budget) })) }) })
      setOperationSummary(result)
      const failedIndexes = new Set(result.results.filter(item => item.status !== 'created').map(item => item.row - 1))
      const remainingKeys = new Set([...rows.filter((row, index) => errorsFor(row).length || duplicates.has(index)).map(row => row.key), ...toSend.filter((_, index) => failedIndexes.has(index)).map(row => row.key)])
      const remaining = rows.filter(row => remainingKeys.has(row.key))
      if (remaining.length) { setRows(remaining); setReview(false); setMessage(`${result.created} requirements submitted. Invalid or duplicate rows remain in the draft.`) }
      else {
        if (draftId) await request(`/ingredients/drafts/${draftId}`, { method: 'DELETE' }).catch(() => {})
        setRows([]); setDraftId(null); setReview(false); onSubmitted(); onClose()
        notify(`${result.created} requirements submitted successfully.`)
      }
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }

  const fields = ['ingredient', 'quantity', 'unit', 'budget', 'delivery_date']
  const lastPage = Math.max(0, Math.ceil(resultTotal / 50) - 1)
  return <div className="requirements-composer panel form-panel">
    <div className="panel-head"><div><div className="eyebrow">MULTI-INGREDIENT PROCUREMENT</div><h3>New Requirements</h3><p className="subtle">Add ingredients by search, manual entry, file import, or a previous list. Saved work remains a private draft until you post it.</p></div><button className="quiet-btn" onClick={onClose}>Close</button></div>
    {(error || message) && <div className={`alert ${error ? 'error' : 'success'}`} role="status">{error || message}<button className="alert-close" onClick={() => { setError(''); setMessage('') }} aria-label="Dismiss">×</button></div>}
    {operationSummary && <div className="bulk-summary"><strong>Submission results</strong><span>{operationSummary.created} created · {operationSummary.duplicates} duplicate · {operationSummary.invalid} invalid</span></div>}
    <section className="composer-tools">
      <div className="composer-tool-head"><div><div className="eyebrow">SEARCH &amp; ADD</div><h4>Existing ingredients</h4></div><label className="search-field"><Search size={15}/><input aria-label="Search saved ingredients" value={search} placeholder="Name, verified alias, or category" onChange={e => { setSearch(e.target.value); setSearchPage(0) }}/></label></div>
      <div className="form-grid search-filters"><label>Category<select value={filters.category} onChange={e => { setFilters({ ...filters, category: e.target.value }); setSearchPage(0) }}><option value="">All categories</option>{options.categories.map(value => <option key={value}>{value}</option>)}</select></label><label>Compatible unit<select value={filters.unit} onChange={e => { setFilters({ ...filters, unit: e.target.value }); setSearchPage(0) }}><option value="">All units</option>{options.units.map(value => <option key={value}>{value}</option>)}</select></label></div>
      <div className="selection-toolbar"><label><input type="checkbox" disabled={busy || !resultTotal} checked={allCurrentSelected} onChange={e => selectFiltered(e.target.checked)}/> Select all {resultTotal} filtered results</label><strong>{selectedIngredients.length} selected</strong><button className="btn secondary" disabled={!selectedIngredients.length} onClick={addSelected}>Add selected to form <Plus size={14}/></button></div>
      <div className="existing-list">{results.map(item => { const key = `${item.ingredient}|${item.unit}`; return <label key={key}><input type="checkbox" checked={selectedIngredients.includes(key)} onChange={e => { setSelectedIngredients(prev => e.target.checked ? [...new Set([...prev, key])] : prev.filter(value => value !== key)); setSelectedIngredientItems(prev => { const next = { ...prev }; if (e.target.checked) next[key] = item; else delete next[key]; return next }) }}/><span><strong>{item.ingredient}</strong><small>{item.unit} · {item.category} · {item.source === 'catalogue' ? 'Verified catalogue' : 'Your saved ingredient'}</small></span><small>{item.compatible_units?.join(', ')} {item.aliases?.length ? `· ${item.aliases.join(', ')}` : ''}</small></label> })}{!results.length && <p className="subtle">No matches. Create a new ingredient suggestion below.</p>}</div>
      <div className="manager-pager"><small>{resultTotal} matches · page {searchPage + 1} of {lastPage + 1}</small><button className="quiet-btn" disabled={!searchPage} onClick={() => setSearchPage(p => p - 1)}><ChevronLeft size={14}/>Previous</button><button className="quiet-btn" disabled={searchPage >= lastPage} onClick={() => setSearchPage(p => p + 1)}>Next<ChevronRight size={14}/></button></div>
      <form className="catalogue-suggest" onSubmit={addNewIngredient}><h4>Create a new ingredient</h4><p className="subtle">The name is added to this draft immediately; its shared catalogue suggestion remains pending review.</p><div className="form-grid"><label>Name<input required minLength="2" value={newIngredient.ingredient} onChange={e => setNewIngredient({ ...newIngredient, ingredient: e.target.value })}/></label><label>Category<input value={newIngredient.category} onChange={e => setNewIngredient({ ...newIngredient, category: e.target.value })}/></label><label>Unit<input required value={newIngredient.unit} onChange={e => setNewIngredient({ ...newIngredient, unit: e.target.value })}/></label><label>Aliases<input value={newIngredient.aliases} onChange={e => setNewIngredient({ ...newIngredient, aliases: e.target.value })}/></label></div><button className="btn secondary" disabled={busy}>Create and add row</button></form>
    </section>
    <section className="composer-tools"><div className="composer-tool-head"><div><div className="eyebrow">MANUAL / FILE ENTRY</div><h4>Import and previous lists</h4></div><div className="manager-toolbar"><button className="btn secondary" onClick={() => request('/ingredients/template?format=csv').then(blob => saveBlob(blob,'cpsid-restaurant-requirements.csv')).catch(e => setError(e.message))}><Download size={14}/>CSV template</button><button className="btn secondary" onClick={() => request('/ingredients/template?format=xlsx').then(blob => saveBlob(blob,'cpsid-restaurant-requirements.xlsx')).catch(e => setError(e.message))}><Download size={14}/>Excel template</button><label className="btn primary import-file"><Upload size={14}/>{busy ? 'Importing…' : 'Choose file'}<input type="file" accept=".csv,.xlsx" disabled={busy} onChange={e => { importFile(e.target.files?.[0]); e.target.value='' }}/></label></div></div><div className={`upload-drop ${draggingFile?'dragging':''}`} onDragOver={e=>{e.preventDefault();setDraggingFile(true)}} onDragLeave={()=>setDraggingFile(false)} onDrop={e=>{e.preventDefault();setDraggingFile(false);importFile(e.dataTransfer.files?.[0])}}><FileSpreadsheet size={20}/><strong>Drop your ingredient list here</strong><span>CSV or Excel · up to 2 MB · up to 500 rows. You’ll review it before anything is submitted.</span></div>
      <div className="form-grid"><label>Import previous requirement list<select value="" onChange={e => { const list = previous.find(item => String(item.date) === e.target.value); if (list) setChosenPrevious(Object.fromEntries(list.rows.map(row => [row.id, true]))) }}><option value="">Select a previous list</option>{previous.map(list => <option key={list.date} value={list.date}>{list.title} · {list.rows.length} items</option>)}</select></label><button type="button" className="btn secondary" disabled={!Object.values(chosenPrevious).some(Boolean)} onClick={() => { const ids = new Set(Object.entries(chosenPrevious).filter(([,chosen])=>chosen).map(([id])=>Number(id))); const list = previous.find(item => item.rows.some(row => ids.has(row.id))); if (list) { addRows(list.rows.filter(row => ids.has(row.id))); setChosenPrevious({}) } }}>Add selected previous ingredients <Plus size={14}/></button></div>
      {previous.map(list => <details className="previous-list" key={list.date}><summary>{list.title} · {list.rows.length} items</summary>{list.rows.map(row => <label key={row.id}><input type="checkbox" checked={!!chosenPrevious[row.id]} onChange={e => setChosenPrevious(prev => { const next={...prev}; if(e.target.checked)next[row.id]=true;else delete next[row.id];return next })}/><span>{row.ingredient}</span><small>{row.quantity} {row.unit} · {row.delivery_date}</small></label>)}</details>)}
      <div className="form-actions"><button className="btn secondary" onClick={() => addRow()}><Plus size={14}/>Add manual row</button><button className="quiet-btn" disabled={!drafts.length} onClick={() => { const draft = drafts.find(item => item.title === 'Requirements draft') || drafts[0]; if (draft) loadDraft(draft.id) }}><Save size={14}/>Resume saved draft ({drafts.length})</button><button className="quiet-btn" disabled={!rows.length || busy} onClick={saveDraft}><Save size={14}/>Save draft</button></div>
    </section>
    <div className="composer-counts"><strong>{validRows.length} valid</strong><span>{totalInvalid} invalid</span><span>{duplicates.size} duplicate rows</span><span>{rows.length} total rows</span></div>
    {rows.length ? <div className="table-wrap"><table className="smart-table"><thead><tr><th><input type="checkbox" checked={rows.length > 0 && selected.length === rows.length} onChange={e => setSelected(e.target.checked ? rows.map(row => row.key) : [])}/></th><th>#</th><th>INGREDIENT</th><th>QUANTITY</th><th>UNIT</th><th>MAX BUDGET (₹)</th><th>DELIVERY DATE</th><th>EDIT / DELETE</th></tr></thead><tbody>{rows.map((row, index) => { const issues = errorsFor(row); if (duplicates.has(index)) issues.push('Duplicate ingredient, unit, and delivery date in this draft.'); return <React.Fragment key={row.key}><tr className={issues.length ? 'row-error' : ''}><td><input type="checkbox" checked={selected.includes(row.key)} onChange={e => setSelected(prev => e.target.checked ? [...prev, row.key] : prev.filter(key => key !== row.key))}/></td><td>{index + 1}</td><td><input aria-label={`Ingredient row ${index + 1}`} value={row.ingredient} onChange={e => updateRow(row.key,'ingredient',e.target.value)}/></td><td><input aria-label={`Quantity row ${index + 1}`} type="number" min="0.001" step="any" value={row.quantity} onChange={e => updateRow(row.key,'quantity',e.target.value)}/></td><td><input aria-label={`Unit row ${index + 1}`} value={row.unit} onChange={e => updateRow(row.key,'unit',e.target.value)}/></td><td><input aria-label={`Budget row ${index + 1}`} type="number" min="1" step="1" inputMode="numeric" value={row.budget} onChange={e => updateRow(row.key,'budget',e.target.value)} placeholder="Optional"/></td><td><input aria-label={`Delivery date row ${index + 1}`} type="date" min={today()} value={row.delivery_date} onChange={e => updateRow(row.key,'delivery_date',e.target.value)}/></td><td><button className="quiet-btn danger-text" aria-label={`Delete row ${index + 1}`} onClick={() => setRows(prev => prev.filter(item => item.key !== row.key))}><Trash2 size={14}/></button></td></tr>{issues.length > 0 && <tr className="row-error"><td/><td colSpan="7">{issues.join(' ')}</td></tr>}</React.Fragment> })}</tbody></table></div> : <div className="empty"><FileSpreadsheet size={20}/><strong>No requirements in this draft</strong><p>Search, import a file, select a previous list, or add a manual row.</p></div>}
    {rows.length > 0 && <div className="composer-actions"><button className="btn secondary" disabled={!selected.length} onClick={() => setShowBulkEdit(v => !v)}>Bulk edit selected</button><button className="btn primary" disabled={!rows.length} onClick={() => setReview(true)}>Review &amp; Post All Requirements <Check size={15}/></button></div>}
    {showBulkEdit && <section className="composer-tools"><h4>Bulk edit {selected.length} selected rows</h4><div className="form-grid">{['quantity','unit','budget','delivery_date'].map(field => <label key={field}>{field.replaceAll('_',' ')}<input type={field === 'delivery_date' ? 'date' : field === 'unit' ? 'text' : 'number'} step={field === 'quantity' ? 'any' : '1'} min={field === 'budget' ? '1' : undefined} value={bulkEdit[field] || ''} placeholder="Leave blank to keep" onChange={e => setBulkEdit({ ...bulkEdit, [field]: e.target.value })}/></label>)}</div><button className="btn secondary" onClick={applyBulkEdit}>Apply changes to selected rows</button></section>}
    {review && <section className="review-panel"><div className="panel-head"><div><div className="eyebrow">FINAL REVIEW</div><h3>Review all requirements before posting</h3><p className="subtle">{validRows.length} will be submitted in one bulk request. Invalid and duplicate rows remain editable below.</p></div><button className="quiet-btn" onClick={() => setReview(false)}>Back to edit</button></div><div className="table-wrap"><table><thead><tr><th>INGREDIENT</th><th>QUANTITY / UNIT</th><th>BUDGET</th><th>DELIVERY</th><th>STATUS</th></tr></thead><tbody>{rows.map((row,index)=>{const issues=errorsFor(row);if(duplicates.has(index))issues.push('Duplicate');return <tr key={row.key} className={issues.length?'row-error':''}><td>{row.ingredient}</td><td>{row.quantity} {row.unit}</td><td>{row.budget ? `₹${Number(row.budget).toLocaleString('en-IN',{maximumFractionDigits:0})}` : 'Flexible'}</td><td>{row.delivery_date}</td><td>{issues.length ? issues.join(' ') : 'Ready'}</td></tr>})}</tbody></table></div><div className="form-actions"><button className="btn secondary" onClick={() => setReview(false)}>Edit rows</button><button className="btn primary" disabled={busy||!validRows.length} onClick={postAll}>{busy?'Submitting…':`Confirm and submit ${validRows.length} valid requirements`}<Check size={15}/></button></div></section>}
  </div>
}

function saveBlob(blob, filename) { const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = filename; link.click(); URL.revokeObjectURL(link.href) }
