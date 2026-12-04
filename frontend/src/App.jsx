import React, { createContext, useContext, useEffect, useRef, useState } from 'react'

import { Link, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'

import { Activity, ArrowDownRight, ArrowRight, ArrowUpRight, Boxes, Building2, ChartNoAxesCombined, ChevronDown, CircleHelp, Clock3, Command, Compass, LayoutDashboard, Leaf, LogOut, Package, Plus, Route as RouteIcon, Search, Settings2, ShieldCheck, ShoppingBag, Sparkles, Truck, Users, WalletCards } from 'lucide-react'

import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'

import { validateOptionalWholeRupees, validatePositiveDecimal, validatePositiveQuantity } from './validation.js'

import { formatInr, formatBudgetInr } from './currency.js'

import { clearCpsidSession, roleMismatchMessage, saveCpsidSession } from './auth-session.js'
import RequirementsComposer from './RequirementsComposer.jsx'
import SmartIngredientManager from './SmartIngredientManager.jsx'



const API = import.meta.env.VITE_API_URL || 'http://localhost:8000/api'

const Ctx = createContext(null)

const useApp = () => useContext(Ctx)

function formatApiError(value) {
  if (typeof value === 'string') return value
  if (Array.isArray(value)) return value.map(formatApiError).filter(Boolean).join('\n')
  if (value && typeof value === 'object') {
    if (typeof value.msg === 'string') {
      const location = Array.isArray(value.loc) ? value.loc.filter(part => part !== 'body').join('.') : ''
      return location ? `${location}: ${value.msg}` : value.msg
    }
    if ('detail' in value) return formatApiError(value.detail)
    if (typeof value.message === 'string') return value.message
    if (typeof value.error === 'string') return value.error
    try { return JSON.stringify(value) } catch { return String(value) }
  }
  return value == null ? '' : String(value)
}

async function api(path, options = {}) {

  const token = localStorage.getItem('cpsid_token')

  let response

  try { response = await fetch(`${API}${path}`, { ...options, headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...options.headers } }) }

  catch { throw new Error(`CPSID API is unreachable at ${API}. Start the backend and try again.`) }

  const body = response.status === 204 ? null : await response.json().catch(() => ({}))

  if (!response.ok) { const error = new Error(body?.detail || `Request failed (${response.status})`); error.status = response.status; error.responseBody = body; throw error }

  return body

}

const fmt = formatInr

const fmtWhole = formatBudgetInr



function App() {

  const [user, setUser] = useState(null), [busy, setBusy] = useState(true), [toast, setToast] = useState(null)

  useEffect(() => { if (localStorage.getItem('cpsid_token')) api('/me').then(setUser).catch(e => { if ([401, 403].includes(e.status)) clearCpsidSession() }).finally(() => setBusy(false)); else setBusy(false) }, [])

  const signOut = () => { clearCpsidSession(); setUser(null) }

  const notify = (message, type = 'success') => { setToast({ message, type, id: Date.now() }) }

  if (busy) return <div className="loading-screen"><span className="brand-mark"><Leaf size={20}/></span> Loading CPSID</div>

  return <Ctx.Provider value={{ user, setUser, signOut, notify }}><Routes><Route path="/login" element={user ? <Navigate to="/"/> : <Auth/>}/><Route path="/register" element={user ? <Navigate to="/"/> : <Auth register/>}/><Route path="/*" element={user ? <Shell/> : <Navigate to="/login"/>}/></Routes><Toast toast={toast}/></Ctx.Provider>

}



function Toast({ toast }) { const [visible, setVisible] = useState(false); useEffect(() => { if (!toast) return; setVisible(true); const timer = setTimeout(() => setVisible(false), 3600); return () => clearTimeout(timer) }, [toast]); if (!toast || !visible) return null; return <div className={`toast ${toast.type}`} role="status" aria-live="polite"><span className="toast-mark">{toast.type === 'error' ? '!' : '✓'}</span>{toast.message}<button aria-label="Dismiss notification" onClick={() => setVisible(false)}>×</button></div> }



function Auth({ register = false }) {
  const { setUser } = useApp(), navigate = useNavigate()
  const [role, setRole] = useState('restaurant'), [error, setError] = useState(''), [success, setSuccess] = useState(''), [busy, setBusy] = useState(false)
  async function submit(event) {
    event.preventDefault(); setBusy(true); setError('')
    const fields = Object.fromEntries(new FormData(event.currentTarget))
    try {
      if (register && ['admin','delivery_partner'].includes(role)) {
        const result = await api('/auth/access-requests', { method: 'POST', body: JSON.stringify({ ...fields, role_requested: role }) })
        setSuccess(result.message || 'Your request is pending administrator approval. You can sign in after approval.')
        return
      }
      if (register) await api('/auth/register', { method: 'POST', body: JSON.stringify({ ...fields, role }) })
      const result = await api('/auth/login', { method: 'POST', body: JSON.stringify({ email: fields.email, password: fields.password }) })
      if (result.user.role !== role) { clearCpsidSession(); setError(roleMismatchMessage(role, result.user.role)); return }
      saveCpsidSession(result.access_token); setUser(result.user); navigate('/', { replace: true })
    } catch (e) { const message = register ? formatApiError(e.responseBody?.detail ?? e.message) : e.message; setError(message || (register ? `Registration failed (${e.status || 'unknown status'})` : e.message)) } finally { setBusy(false) }
  }
  return <div className="auth-layout"><section className="auth-story"><Link to="/login" className="brand"><span className="brand-mark"><Leaf size={19}/></span><span>CPSID</span></Link><div className="story-copy"><div className="eyebrow light"><span/>SMART PROCUREMENT</div><h1>Better buying<br/><em>starts together.</em></h1><p>Bring restaurant needs and supplier availability into one clear procurement workspace.</p><div className="story-card"><span className="story-icon"><ShoppingBag size={18}/></span><div><strong>Procurement made clearer</strong><small>Manage ingredients, compare offers, track deliveries.</small></div><ArrowRight size={16}/></div></div><div className="story-bottom"><span>RESTAURANTS · SUPPLIERS · DELIVERY PARTNERS</span><span>© CPSID</span></div></section><section className="auth-form-side"><form className="auth-form" onSubmit={submit}><div className="eyebrow"><span/>{register?'CREATE ACCOUNT':'WELCOME BACK'}</div><h2>{register?'Join CPSID':'Sign in to CPSID'}</h2><p className="subtle">{register?'Restaurant and Supplier accounts activate immediately. Administrator and delivery company accounts require approval.':'Choose your account type, then sign in.'}</p>{error&&<div className="alert error" role="alert">{error}</div>}{success?<><div className="alert success" role="status">{success}</div><Link className="btn primary auth-submit" to="/login">Go to sign in <ArrowRight size={15}/></Link></>:<><label>Account type<select value={role} onChange={e=>{setRole(e.target.value);setError('')}}><option value="restaurant">Restaurant</option><option value="supplier">Supplier</option>{register&&<><option value="admin">Administrator request</option><option value="delivery_partner">Delivery company request</option></>}{!register&&<><option value="delivery_partner">Contracted delivery company</option><option value="admin">Administrator</option></>}</select></label>{register&&<label>Business name<input name="business_name" minLength="2" required placeholder="Your business name"/></label>}{register&&role==='delivery_partner'&&<label>Phone (optional)<input name="phone" placeholder="Contact number"/></label>}<label>Email<input name="email" type="email" required autoComplete="email" placeholder="you@business.com"/></label><label>Password<input name="password" type="password" minLength={register?10:8} required autoComplete={register?'new-password':'current-password'} placeholder={register?'At least 10 characters':'Your password'}/></label><button className="btn primary auth-submit" disabled={busy}>{busy?'Please wait…':register&&['admin','delivery_partner'].includes(role)?'Request account':register?'Create account':'Sign in'}<ArrowRight size={15}/></button><p className="subtle">{register?'Already have an account?':'New to CPSID?'} <Link className="text-link" to={register?'/login':'/register'}>{register?'Sign in':'Create an account'}</Link></p></>}</form></section></div>
}

function Shell() {
  const { user, signOut } = useApp(), location = useLocation(), navigate = useNavigate()
  const [menu, setMenu] = useState(false), [apiStatus, setApiStatus] = useState('checking')
  useEffect(() => { api('/health').then(() => setApiStatus('online')).catch(() => setApiStatus('offline')) }, [])
  const nav = [{ label: 'Workspace', items: [
    ...(user.role === 'admin' ? [{ to: '/admin/catalogue', title: 'Catalogue review', icon: Boxes }, { to: '/admin/deliveries', title: 'Delivery dispatch', icon: Truck }, { to: '/admin/access-requests', title: 'Account approvals', icon: Users }] : user.role === 'delivery_partner' ? [] : [{ to: '/', title: 'Overview', icon: LayoutDashboard }]),
    ...(user.role === 'restaurant' ? [{ to: '/requirements', title: 'Smart Procurement', icon: ShoppingBag }] : []),
    ...(user.role === 'supplier' ? [{ to: '/catalogue', title: 'Ingredient catalogue', icon: Boxes }] : []),
    ...(user.role === 'delivery_partner' ? [{ to: '/deliveries', title: 'Assigned deliveries', icon: Truck }] : []),
    { to: '/orders', title: 'Orders', icon: Package },
    ...(user.role === 'restaurant' ? [{ to: '/forecast', title: 'Demand forecast', icon: ChartNoAxesCombined }] : []),
    { to: '/models', title: 'Model status', icon: Sparkles },
  ] }, ...(user.role === 'admin' ? [] : [{ label: 'Account', items: [{ to: '/profile', title: 'Business profile', icon: Settings2 }] }])]
  const pageTitle = nav.flatMap(group => group.items).find(item => item.to === location.pathname)?.title || 'Workspace'
  if (user.role === 'admin' && !['/admin/catalogue','/admin/deliveries','/admin/access-requests','/orders','/models'].includes(location.pathname)) return <Navigate to="/admin/catalogue" replace />
  if (user.role === 'delivery_partner' && location.pathname !== '/deliveries') return <Navigate to="/deliveries" replace />
  return <div className="app-shell"><aside className="sidebar"><Link to="/" className="brand"><span className="brand-mark"><Leaf size={19}/></span><span>CPSID</span></Link><div className="workspace-switch"><div className="avatar">{user.business_name?.[0]?.toUpperCase()}</div><div className="workspace-name"><strong>{user.business_name}</strong><small>{user.role} workspace</small></div><ChevronDown size={15}/></div><div className="side-scroll">{nav.map(group=><div className="nav-group" key={group.label}><div className="nav-label">{group.label}</div>{group.items.map(({to,title,icon:Icon})=><Link key={to} to={to} className={`nav-link ${location.pathname===to?'active':''}`}><Icon size={17}/><span>{title}</span></Link>)}</div>)}</div><div className="sidebar-bottom"><div className="help-box"><div className="help-icon"><ShieldCheck size={16}/></div><strong>Procurement workspace</strong><small>Your account data is protected by role and ownership checks.</small></div><button className="nav-link signout" onClick={()=>{signOut();navigate('/login',{replace:true})}}><ArrowRight size={17}/><span>Sign out</span></button></div></aside><main className="main-area"><header className="topbar"><div className="breadcrumbs">CPSID <span>/</span> <strong>{pageTitle}</strong></div><div className="top-actions"><div className={`today-tag api-indicator ${apiStatus}`}><span/>{apiStatus==='checking'?'Checking API…':apiStatus==='online'?'API connected':'API unavailable'}</div><div className="profile-wrap"><button className="top-avatar" aria-label="Open account menu" aria-expanded={menu} onClick={()=>setMenu(v=>!v)}>{user.business_name?.[0]?.toUpperCase()}</button>{menu&&<div className="profile-menu"><div className="profile-menu-head"><strong>{user.business_name}</strong><small>{user.email}</small><span className="role-tag">{user.role} account</span></div><Link to="/profile" onClick={()=>setMenu(false)}>Business profile</Link><button className="switch-account" onClick={()=>{signOut();setMenu(false);navigate('/login',{replace:true})}}><Users size={15}/> Switch account</button><button className="menu-signout" onClick={()=>{signOut();setMenu(false);navigate('/login',{replace:true})}}>Sign out</button></div>}</div></div></header><div className="content"><Routes><Route path="/" element={user.role==='admin'?<Navigate to="/admin/catalogue" replace/>:<Dashboard/>}/><Route path="/admin/catalogue" element={user.role==='admin'?<AdminCatalogue/>:<Navigate to="/" replace/>}/><Route path="/admin/deliveries" element={user.role==='admin'?<AdminDeliveryDispatch/>:<Navigate to="/" replace/>}/><Route path="/admin/access-requests" element={user.role==='admin'?<AdminAccessRequests/>:<Navigate to="/" replace/>}/><Route path="/deliveries" element={user.role==='delivery_partner'?<DeliveryPartnerPortal/>:<Navigate to="/" replace/>}/><Route path="/requirements" element={user.role==='restaurant'?<Requirements/>:<Navigate to="/" replace/>}/><Route path="/catalogue" element={user.role==='supplier'?<Catalogue/>:<Navigate to="/" replace/>}/><Route path="/ingredients" element={user.role==='restaurant'?<Navigate to="/requirements" replace/>:<SmartIngredientManager user={user}/>}/><Route path="/orders" element={user.role==='admin'?<AdminOrders/>:<Orders/>}/><Route path="/forecast" element={user.role==='restaurant'?<Forecast/>:<Navigate to="/" replace/>}/><Route path="/models" element={<Models/>}/><Route path="/profile" element={user.role==='admin'?<Navigate to="/admin/catalogue" replace/>:<Profile/>}/><Route path="*" element={<Navigate to={user.role==='admin'?'/admin/catalogue':user.role==='delivery_partner'?'/deliveries':'/'} replace/>}/></Routes></div><footer className="footer">© 2026 CPSID <span>•</span> Procurement workspace <span className="footer-right"><ShieldCheck size={13}/> Secure business workspace</span></footer></main></div>
}

function useLoad(path) {
  const [data, setData] = useState(null), [error, setError] = useState('')
  const reload = async () => { setError(''); try { setData(await api(path)) } catch (e) { setError(e.message) } }
  useEffect(() => { let live = true; api(path).then(value=>{if(live)setData(value)}).catch(e=>{if(live)setError(e.message)}); return ()=>{live=false} }, [path])
  return { data, error, reload }
}

function PageTitle({ eyebrow, title, desc, action }) { return <div className="page-title"><div><div className="eyebrow"><span/>{eyebrow}</div><h1>{title}</h1><p>{desc}</p></div>{action}</div> }
function Status({ status }) { return <span className={`status status-${String(status||'').toLowerCase().replaceAll('_','-')}`}>{String(status||'').replaceAll('_',' ')}</span> }

function decodeRouteGeometry(encoded, precision=6){if(!encoded)return[];let index=0,lat=0,lng=0,coords=[];while(index<encoded.length){let result=0,shift=0,b;do{b=encoded.charCodeAt(index++)-63;result|=(b&0x1f)<<shift;shift+=5}while(b>=0x20&&index<encoded.length);lat+=(result&1)?~(result>>1):(result>>1);result=0;shift=0;do{b=encoded.charCodeAt(index++)-63;result|=(b&0x1f)<<shift;shift+=5}while(b>=0x20&&index<encoded.length);lng+=(result&1)?~(result>>1):(result>>1);coords.push([lat/10**precision,lng/10**precision])}return coords}
function RouteMap({route, focusOrder}){const node=useRef(null);useEffect(()=>{if(!node.current||!route)return;const points=decodeRouteGeometry(route.geometry);const stops=(route.stops||[]).filter(s=>!focusOrder||String(s.order_id)===String(focusOrder));const start=route.start_location;const map=L.map(node.current,{scrollWheelZoom:false});L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{attribution:'© OpenStreetMap contributors',maxZoom:19}).addTo(map);const layers=[];if(points.length>1){const line=L.polyline(points,{color:'#6547f5',weight:5,opacity:.88}).addTo(map);layers.push(line)}if(start?.length===2){layers.push(L.marker(start).addTo(map).bindPopup('Supplier pickup'))}for(const stop of stops){if(stop.latitude!=null&&stop.longitude!=null)layers.push(L.marker([stop.latitude,stop.longitude]).addTo(map).bindPopup(`${stop.stop_order}. ${stop.restaurant}`))}const bounds=layers.flatMap(x=>x.getLatLng? [x.getLatLng()]:x.getLatLngs().flat()).concat(points);if(bounds.length)map.fitBounds(bounds,{padding:[24,24],maxZoom:14});else map.setView(start||[20.5937,78.9629],5);return()=>map.remove()},[route,focusOrder]);return <div className="route-map" ref={node} role="img" aria-label="Optimized delivery route map"/>}
function Empty({ icon: Icon, title, text, action }) { return <div className="empty"><div className="empty-icon"><Icon size={19}/></div><strong>{title}</strong><p>{text}</p>{action}</div> }

function Dashboard() {
  const { user } = useApp(), { data: requirements, error: reqError, reload: reloadRequirements } = useLoad('/requirements')
  const { data: orders, error: orderError, reload: reloadOrders } = useLoad('/orders')
  const { data: listings } = useLoad('/listings')
  const restaurant = user.role === 'restaurant'
  const activity = orders || []
  const open = requirements?.filter(item => item.status === 'open') || []
  const metrics = restaurant ? [
    { label: 'Open requirements', value: requirements ? open.length : '—', note: 'Active kitchen needs' },
    { label: 'Active orders', value: orders ? orders.length : '—', note: 'Requests in fulfilment' },
    { label: 'Unsubmitted requirements', value: requirements ? open.length : '—', note: 'Open needs awaiting a supplier order' },
    { label: 'Ingredient items', value: requirements ? requirements.length : '—', note: 'Saved procurement requests' },
  ] : [
    { label: 'Active listings', value: listings ? listings.filter(item => item.active).length : '—', note: 'Available in your catalogue' },
    { label: 'Incoming orders', value: orders ? orders.length : '—', note: 'Requests to fulfil' },
    { label: 'Fulfilled orders', value: orders ? orders.filter(item => item.status === 'delivered').length : '—', note: 'Delivered to restaurants' },
    { label: 'Pending orders', value: orders ? orders.filter(item => item.status === 'pending_supplier').length : '—', note: 'Awaiting your response' },
  ]
  const weekly = Array.from({length:7}, (_, index) => {
    const d = new Date(); d.setDate(d.getDate() - (6-index))
    const key = d.toISOString().slice(0,10)
    return { d: d.toLocaleDateString('en-US',{weekday:'short'}), v: activity.filter(item => item.created_at?.slice(0,10) === key).length }
  })
  return <><PageTitle eyebrow={restaurant?'RESTAURANT OVERVIEW':'SUPPLIER OVERVIEW'} title={<>Good morning, <em>{user.business_name.split(' ')[0]}.</em></>} desc={restaurant?'Your ingredient needs, supplier offers and active orders.':'Your catalogue, incoming requests and fulfilment activity.'} action={<Link className="btn primary" to={restaurant?'/requirements':'/catalogue'}><Plus size={16}/>{restaurant?'New requirement':'Add ingredient'}</Link>}/>{(reqError||orderError)&&<div className="alert error">{reqError||orderError}</div>}<div className="stats-grid">{metrics.map(item=><article className="stat-card" key={item.label}><div className="stat-label">{item.label}</div><div className="stat-value">{item.value}</div><div className="stat-note">{item.note}</div></article>)}</div><div className="dashboard-grid"><section className="panel chart-panel"><div className="panel-head"><div><div className="eyebrow">WEEKLY ACTIVITY</div><h3>{restaurant?'Your procurement rhythm':'Your order activity'}</h3></div><span className="filter-btn">Last 7 days</span></div>{activity.length?<><div className="chart-legend"><span className="legend-dot"/> Requests &amp; orders</div><div className="chart-wrap"><ResponsiveContainer width="100%" height="100%"><AreaChart data={weekly} margin={{top:8,right:8,left:-24,bottom:0}}><defs><linearGradient id="fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#6547f5" stopOpacity={.2}/><stop offset="100%" stopColor="#3478f6" stopOpacity={0}/></linearGradient></defs><CartesianGrid stroke="#e9ebf5" vertical={false}/><XAxis dataKey="d" axisLine={false} tickLine={false} tick={{fill:'#7b849f',fontSize:12}} dy={10}/><YAxis allowDecimals={false} axisLine={false} tickLine={false} tick={{fill:'#7b849f',fontSize:11}}/><Tooltip/><Area type="monotone" dataKey="v" stroke="#6547f5" strokeWidth={2.5} fill="url(#fill)"/></AreaChart></ResponsiveContainer></div></>:<Empty icon={Activity} title="Activity starts here" text="Your real requests and orders from the last seven days will appear here."/>}</section><section className="panel insight-panel"><div className="insight-top"><div className="insight-orb"><Sparkles size={18}/></div><span className="soft-tag">CPSID INSIGHT</span></div><h3>{restaurant?'Your next best move':'Keep your catalogue ready'}</h3><p>{restaurant?'Add ingredient needs to compare supplier offers, ranked by price and delivery time.':'Keep stock, MOQ and lead times current so restaurants see accurate offers.'}</p><Link className="text-link" to={restaurant?'/requirements':'/catalogue'}>{restaurant?'Create a requirement':'Review catalogue'} <ArrowRight size={15}/></Link><div className="insight-decoration"><span/><span/><span/></div></section></div><section className="panel recent-panel"><div className="panel-head"><div><div className="eyebrow">LATEST ACTIVITY</div><h3>Recent orders</h3></div><div className="row-actions"><button className="quiet-btn" onClick={()=>{reloadOrders();reloadRequirements()}} aria-label="Refresh dashboard"><Activity size={14}/> Refresh</button><Link className="text-link" to="/orders">View all <ArrowRight size={14}/></Link></div></div>{activity.length?<div className="table-wrap"><table><thead><tr><th>INGREDIENT</th><th>{restaurant?'SUPPLIER':'RESTAURANT'}</th><th>QUANTITY</th><th>TOTAL</th><th>STATUS</th></tr></thead><tbody>{activity.slice(0,5).map(order=><tr key={order.id}><td><strong>{order.ingredient}</strong><small>Order #{String(order.id).padStart(4,'0')}</small></td><td>{restaurant?order.supplier:order.restaurant}</td><td>{order.quantity} {order.unit}</td><td>{fmt(order.total_price)}</td><td><Status status={order.status}/></td></tr>)}</tbody></table></div>:<Empty icon={Package} title="No orders yet" text="Orders will appear here after a supplier accepts a request." action={<Link className="btn secondary" to={restaurant?'/requirements':'/catalogue'}>{restaurant?'Create a requirement':'Add a listing'}</Link>}/>}</section></>
}

function Requirements() {
  const { notify } = useApp(), { data, error, reload } = useLoad('/requirements')
  const [composerOpen, setComposerOpen] = useState(false), [ingredient, setIngredient] = useState(null), [offers, setOffers] = useState(null), [err, setErr] = useState('')
  const [cart, setCart] = useState([]), [posting, setPosting] = useState(false)
  async function getOffers(req) { setIngredient(req); setOffers(null); setErr(''); try { setOffers(await api(`/requirements/${req.id}/offers`)) } catch (e) { setErr(e.message) } }
  function addOffer(offer) {
    setCart(current => current.some(row => row.requirement_id === ingredient.id) ? current : [...current, { requirement_id: ingredient.id, listing_id: offer.listing_id, ingredient: ingredient.ingredient, quantity: ingredient.quantity, unit: ingredient.unit, supplier: offer.supplier, total_price: offer.total_price }])
    setOffers(null); setIngredient(null); notify('Offer added to your order review.')
  }
  async function submitOrders() {
    setPosting(true); setErr('')
    try {
      const result = await api('/orders/bulk', { method: 'POST', body: JSON.stringify({ rows: cart.map(({ requirement_id, listing_id }) => ({ requirement_id, listing_id })) }) })
      if (!result.submitted) { setErr(result.results.filter(row => row.status !== 'valid').map(row => `Requirement #${row.requirement_id}: ${(row.errors || []).join(', ')}`).join(' · ') || 'Some orders could not be submitted.'); return }
      setCart([]); await reload(); notify(`${result.created} supplier order${result.created === 1 ? '' : 's'} submitted successfully.`)
    } catch (e) { setErr(formatApiError(e.responseBody?.detail ?? e.message)) } finally { setPosting(false) }
  }
  return <><PageTitle eyebrow="RESTAURANT PROCUREMENT" title="Smart Procurement" desc="Prepare requirements, compare offers, then review and submit supplier orders together." action={<button className="btn primary" onClick={()=>{setErr('');setComposerOpen(true)}}><Plus size={16}/> New Requirement</button>}/>{err&&<div className="alert error" role="alert">{err}</div>}{composerOpen&&<RequirementsComposer onClose={()=>setComposerOpen(false)} onSubmitted={reload} notify={notify}/>}<section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">YOUR KITCHEN NEEDS</div><h3>Open and past requirements</h3></div><button className="filter-btn" onClick={reload}>Refresh <Activity size={14}/></button></div>{data?.length?<div className="table-wrap"><table><thead><tr><th>INGREDIENT</th><th>QUANTITY</th><th>DELIVER BY</th><th>BUDGET</th><th>STATUS</th><th/></tr></thead><tbody>{data.map(r=><tr key={r.id}><td><strong>{r.ingredient}</strong><small>Request #{String(r.id).padStart(4,'0')}</small></td><td>{r.quantity} {r.unit}</td><td>{r.delivery_date}</td><td>{r.budget!=null?fmtWhole(r.budget):'Flexible'}</td><td><Status status={r.status}/></td><td>{r.status==='open'?<button className="text-link table-action" onClick={()=>getOffers(r)}>Review offers <ArrowRight size={14}/></button>:<span className="subtle">{r.status==='fulfilled'?'Fulfilled':'In progress'}</span>}</td></tr>)}</tbody></table></div>:error?<div className="alert error">{error}</div>:data===null?<div className="loading-inline">Loading requirements…</div>:<Empty icon={ShoppingBag} title="No requirements yet" text="Add your first multi-ingredient procurement request." action={<button className="btn secondary" onClick={()=>setComposerOpen(true)}><Plus size={15}/> New Requirement</button>}/>}</section>{cart.length>0&&<section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">ORDER REVIEW</div><h3>{cart.length} selected supplier offer{cart.length===1?'':'s'}</h3><p className="subtle">Review all selected orders before sending them together.</p></div><button className="btn primary" disabled={posting} onClick={()=>window.confirm(`Submit ${cart.length} supplier order${cart.length===1?'':'s'}?`)&&submitOrders()}>{posting?'Submitting…':'Submit all orders'} <ArrowRight size={15}/></button></div><div className="table-wrap"><table><thead><tr><th>INGREDIENT</th><th>SUPPLIER</th><th>QUANTITY</th><th>ESTIMATED TOTAL</th><th/></tr></thead><tbody>{cart.map(row=><tr key={row.requirement_id}><td><strong>{row.ingredient}</strong></td><td>{row.supplier}</td><td>{row.quantity} {row.unit}</td><td>{fmt(row.total_price)}</td><td><button className="quiet-btn danger-text" onClick={()=>setCart(rows=>rows.filter(item=>item.requirement_id!==row.requirement_id))}>Remove</button></td></tr>)}</tbody></table></div></section>}{ingredient&&<div className="modal-backdrop" onClick={()=>{setIngredient(null);setOffers(null)}}><section className="modal panel" onClick={e=>e.stopPropagation()}><div className="panel-head"><div><div className="eyebrow">SUPPLIER MATCHES</div><h3>Offers for {ingredient.ingredient}</h3><p>{ingredient.quantity} {ingredient.unit} · deliver by {ingredient.delivery_date}</p></div><button className="quiet-btn" onClick={()=>{setIngredient(null);setOffers(null)}}>Close</button></div>{offers===null?<div className="loading-inline">Checking compatible supplier stock…</div>:offers.length?<div className="offer-list">{offers.map(o=><div className="offer-card" key={o.listing_id}><div className="offer-avatar"><Building2 size={17}/></div><div className="offer-main"><strong>{o.supplier}</strong><small>{o.city||'Location not provided'} · {o.lead_time_days} day lead time</small><span>{o.stock} {o.unit} in stock · MOQ {o.moq} {o.unit}</span></div><div className="offer-price"><strong>{fmt(o.total_price)}</strong><small>{fmt(o.unit_price)} / {o.unit}</small></div><button className="btn secondary" onClick={()=>addOffer(o)}>Add to order review</button></div>)}</div>:<Empty icon={Search} title="No feasible offers yet" text="No listing currently meets your quantity, unit, budget and delivery window."/>}</section></div>}</>
}

function AdminAccessRequests(){
  const {notify}=useApp(),[rows,setRows]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
  async function load(){setError('');try{setRows(await api('/admin/access-requests'))}catch(e){setError(e.message)}}
  useEffect(()=>{load()},[])
  async function decide(row,approve,contractRef=''){
    setBusy(true);setError('')
    try{await api(`/admin/access-requests/${row.id}/${approve?'approve':'reject'}`,{method:'POST',body:JSON.stringify(approve?{contract_reference:contractRef||null}:{})});notify(approve?'Account approved and created.':'Account request rejected.');await load()}
    catch(e){setError(e.message)}finally{setBusy(false)}
  }
  return <><PageTitle eyebrow="PLATFORM ADMINISTRATION" title="Account approvals" desc="Review requests for additional administrator and contracted delivery company access." action={<button className="btn secondary" onClick={load}><Activity size={14}/> Refresh</button>}/>{error&&<div className="alert error" role="alert">{error}</div>}{rows===null?<div className="loading-inline">Loading access requests…</div>:rows.filter(r=>r.status==='pending').length===0?<Empty icon={Users} title="No pending requests" text="New administrator and delivery company requests will appear here."/>:<div className="offer-list">{rows.filter(r=>r.status==='pending').map(row=><AccessRequestCard key={row.id} row={row} busy={busy} onDecision={decide}/>)}</div>}</>
}

function AccessRequestCard({row,busy,onDecision}){
  const [contract,setContract]=useState('')
  return <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">{row.role_requested==='admin'?'ADMINISTRATOR REQUEST':'DELIVERY COMPANY REQUEST'}</div><h3>{row.business_name}</h3><p className="subtle">{row.email}{row.phone?` · ${row.phone}`:''} · received {row.created_at?new Date(row.created_at).toLocaleString():''}</p></div><span className="role-tag">Pending</span></div>{row.role_requested==='delivery_partner'&&<label>Contract reference<input value={contract} onChange={e=>setContract(e.target.value)} minLength="3" required placeholder="Approved CPSID contract reference"/></label>}<div className="row-actions"><button className="btn primary" disabled={busy||(row.role_requested==='delivery_partner'&&contract.trim().length<3)} onClick={()=>onDecision(row,true,contract.trim())}>Approve & create account</button><button className="btn destructive" disabled={busy} onClick={()=>window.confirm(`Reject the access request for ${row.email}?`)&&onDecision(row,false)}>Reject</button></div></section>
}

function AdminOrders(){
  const {data,error,reload}=useLoad('/admin/dispatchable-orders')
  const rows=data||[]
  return <><PageTitle eyebrow="PLATFORM OPERATIONS" title="Confirmed orders" desc="View supplier-confirmed orders that are ready for contracted delivery dispatch." action={<button className="btn secondary" onClick={reload}><Activity size={14}/> Refresh</button>}/>{error&&<div className="alert error" role="alert">{error}</div>}<section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">ORDER TRACKING</div><h3>Orders ready for delivery</h3><p className="subtle">Dispatch and assignment are managed in Delivery dispatch.</p></div></div>{data===null&&!error?<div className="loading-inline">Loading confirmed orders…</div>:rows.length?<div className="table-wrap"><table><thead><tr><th>ORDER</th><th>RESTAURANT</th><th>QUANTITY</th><th>DELIVER BY</th><th>STATUS</th><th>DISPATCH</th></tr></thead><tbody>{rows.map(row=><tr key={row.order_id}><td><strong>{row.ingredient}</strong><small>#{row.order_id}</small></td><td>{row.restaurant}</td><td>{row.quantity} {row.unit}</td><td>{row.delivery_date}</td><td><Status status={row.status}/></td><td>{row.assigned?'Assigned':'Awaiting assignment'}</td></tr>)}</tbody></table></div>:<Empty icon={Package} title="No confirmed orders" text="Supplier-confirmed orders will appear here when ready for delivery dispatch." action={<Link className="btn secondary" to="/admin/deliveries">Open delivery dispatch</Link>}/>}</section></>
}

function AdminDeliveryDispatch(){const {notify}=useApp(),[partners,setPartners]=useState([]),[orders,setOrders]=useState([]),[error,setError]=useState(''),[busy,setBusy]=useState(false);async function load(){try{const [p,o]=await Promise.all([api('/admin/delivery-partners'),api('/admin/dispatchable-orders')]);setPartners(p);setOrders(o)}catch(e){setError(e.message)}}useEffect(()=>{load()},[]);async function contract(e){e.preventDefault();setBusy(true);const data=Object.fromEntries(new FormData(e.currentTarget));try{await api('/admin/delivery-partners',{method:'POST',body:JSON.stringify(data)});e.currentTarget.reset();await load();notify('Contracted delivery company onboarded.')}catch(e){setError(e.message)}finally{setBusy(false)}}async function dispatch(e){e.preventDefault();const f=new FormData(e.currentTarget),ids=f.getAll('order_ids').map(Number);if(!ids.length)return setError('Select at least one confirmed order.');try{const r=await api('/admin/deliveries/dispatch',{method:'POST',body:JSON.stringify({partner_id:Number(f.get('partner_id')),order_ids:ids})});notify(`${r.assigned} deliveries dispatched.`);await load()}catch(e){setError(e.message)}}return <><PageTitle eyebrow="PLATFORM LOGISTICS" title="Contracted delivery dispatch" desc="Onboard contracted delivery companies and send supplier-confirmed orders to their private portal."/>{error&&<div className="alert error">{error}</div>}<form className="panel form-panel" onSubmit={contract}><div className="panel-head"><div><div className="eyebrow">NEW CONTRACT</div><h3>Onboard delivery company</h3></div></div><div className="form-grid"><label>Company name<input name="business_name" required minLength="2"/></label><label>Contract reference<input name="contract_reference" required minLength="3"/></label><label>Portal email<input name="email" type="email" required/></label><label>Temporary password<input name="password" type="password" minLength="10" required/></label><label>Phone<input name="phone"/></label></div><button className="btn primary" disabled={busy}>Create contracted portal account</button></form><form className="panel form-panel" onSubmit={dispatch}><div className="panel-head"><div><div className="eyebrow">DISPATCH</div><h3>Supplier-confirmed deliveries</h3><p className="subtle">Select orders and assign them to a contracted partner.</p></div></div><label>Contracted delivery company<select name="partner_id" required>{partners.filter(p=>p.active).map(p=><option key={p.id} value={p.id}>{p.business_name} · {p.contract_reference}</option>)}</select></label><div className="table-wrap"><table><thead><tr><th>Select</th><th>Order</th><th>Restaurant</th><th>Delivery date</th><th>Status</th></tr></thead><tbody>{orders.filter(o=>!o.assigned).map(o=><tr key={o.order_id}><td><input type="checkbox" name="order_ids" value={o.order_id}/></td><td>#{o.order_id} · {o.ingredient} · {o.quantity} {o.unit}</td><td>{o.restaurant}</td><td>{o.delivery_date}</td><td>{o.status}</td></tr>)}</tbody></table></div><button className="btn primary" disabled={!partners.some(p=>p.active)}>Send selected deliveries</button></form></>}

function DeliveryPartnerPortal(){const {notify}=useApp(),[rows,setRows]=useState(null),[error,setError]=useState(''),[routeBusy,setRouteBusy]=useState(false);async function load(){try{setRows(await api('/deliveries/assigned'))}catch(e){setError(e.message)}}useEffect(()=>{load()},[]);async function optimize(){setRouteBusy(true);setError('');try{const result=await api('/deliveries/optimize',{method:'POST',body:JSON.stringify({})});const routeByShipment=new Map((result.routes||[]).flatMap(route=>route.stops.map(stop=>[stop.shipment_id,route])));setRows(prev=>(prev||[]).map(row=>({...row,route:routeByShipment.get(row.shipment_id)||row.route})));notify(`${result.assigned_count||0} delivery stops routed.`)}catch(e){setError(e.message)}finally{setRouteBusy(false)}}async function status(id,value){try{await api(`/deliveries/${id}/status`,{method:'PATCH',body:JSON.stringify({status:value})});notify('Delivery status updated.');await load()}catch(e){setError(e.message)}}return <><PageTitle eyebrow="CONTRACTED LOGISTICS" title="Assigned deliveries" desc="CPSID sends confirmed pickup and drop details; your company manages delivery capacity and vehicles." action={<div className="row-actions"><button className="btn secondary" onClick={load}>Refresh</button><button className="btn primary" onClick={optimize} disabled={routeBusy||!rows?.length}>{routeBusy?'Optimizing…':'Optimize routes & view map'}</button></div>}/>{error&&<div className="alert error">{error}</div>}{rows===null?<div className="loading-inline">Loading dispatches…</div>:rows.length?rows.map(r=><section className="panel form-panel" key={r.shipment_id}><div className="panel-head"><div><div className="eyebrow">DELIVERY #{r.shipment_id} · {r.delivery_date}</div><h3>{r.ingredient} · {r.quantity} {r.unit}</h3><p className="subtle">Pickup: {r.pickup_address||r.supplier} · Drop: {r.restaurant_address||r.restaurant}</p></div><Status status={r.status}/></div>{r.route&&<><p className="subtle">Partner-managed optimized route · {r.route.stops?.length||0} stops · {r.route.distance_km==null?'distance unavailable':`${r.route.distance_km} km`} · {r.route.travel_minutes??'—'} min</p><RouteMap route={r.route}/></>}<div className="form-actions">{r.status==='assigned'&&<button className="btn primary" onClick={()=>status(r.shipment_id,'picked_up')}>Picked up</button>}{r.status==='picked_up'&&<button className="btn primary" onClick={()=>status(r.shipment_id,'in_transit')}>Start delivery</button>}{r.status==='in_transit'&&<button className="btn primary" onClick={()=>status(r.shipment_id,'delivered')}>Mark delivered</button>}</div></section>):<Empty icon={Truck} title="No deliveries assigned" text="CPSID dispatches will appear here after platform assignment."/>}</>}

function AdminCatalogue() {
  const { notify } = useApp()
  const [data, setData] = useState(null), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  async function reload() { setError(''); try { setData(await api('/ingredients/catalogue?include_pending=true&limit=100')) } catch (e) { setError(formatApiError(e.responseBody?.detail ?? e.message)) } }
  useEffect(() => { reload() }, [])
  async function verify(path, label) { setBusy(true); setError(''); try { await api(path, { method: 'PATCH', body: JSON.stringify({}) }); notify(`${label} verified.`); await reload() } catch (e) { setError(formatApiError(e.responseBody?.detail ?? e.message)) } finally { setBusy(false) } }
  const review = data?.items?.filter(item => !item.verified || item.alias_items?.some(alias => !alias.verified)) || []
  return <><PageTitle eyebrow="ADMINISTRATION" title="Catalogue review" desc="Review ingredient and alias suggestions before they become searchable by CPSID users." action={<button className="btn secondary" onClick={reload}><Activity size={15}/> Refresh</button>}/>{error&&<div className="alert error" role="alert">{error}</div>}{data===null&&!error?<div className="loading-inline">Loading catalogue suggestions…</div>:review.length?<section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">PENDING REVIEW</div><h3>{review.length} ingredient{review.length===1?'':'s'} need review</h3></div></div><div className="table-wrap"><table><thead><tr><th>STANDARD NAME</th><th>CATEGORY</th><th>COMPATIBLE UNITS</th><th>ALIASES</th><th>ACTION</th></tr></thead><tbody>{review.map(item=><tr key={item.id}><td><strong>{item.standard_name}</strong><small>{item.verified?'Verified ingredient':'Pending ingredient'} · #{item.id}</small></td><td>{item.category}</td><td>{item.compatible_units?.join(', ')}</td><td>{item.alias_items?.map(alias=><div key={alias.id} className="row-actions"><span>{alias.alias} {alias.verified?'· verified':'· pending'}</span>{item.verified&&!alias.verified&&<button className="quiet-btn" disabled={busy} onClick={()=>verify(`/ingredients/catalogue/aliases/${alias.id}/verify`, `Alias “${alias.alias}”`)}>Verify alias</button>}</div>)}</td><td>{!item.verified?<button className="btn secondary" disabled={busy} onClick={()=>verify(`/ingredients/catalogue/${item.id}/verify`, item.standard_name)}>Verify ingredient</button>:<span className="subtle">No pending action</span>}</td></tr>)}</tbody></table></div></section>:<Empty icon={Boxes} title="No pending suggestions" text="New ingredient suggestions will appear here for administrator review."/>}</>
}

function Catalogue() {

 const { notify }=useApp(), { data, error, reload }=useLoad('/listings'), [open,setOpen]=useState(false), [err,setErr]=useState(''), [priceError,setPriceError]=useState(''), [edit,setEdit]=useState(null), [removeTarget,setRemoveTarget]=useState(null), [saving,setSaving]=useState(false)

 async function save(e){e.preventDefault();const d=Object.fromEntries(new FormData(e.currentTarget));const price=validatePositiveDecimal(d.price,'price');setPriceError(price.error);if(price.error)return;d.price=price.value;for(const k of ['stock','moq','lead_time_days','delivery_capacity'])d[k]=d[k]?Number(d[k]):null;for(const k of ['pool_discount_min_quantity','pool_discount_percent'])d[k]=d[k]?Number(d[k]):null;setSaving(true);setErr('');try{await api(edit?`/listings/${edit.id}`:'/listings',{method:edit?'PATCH':'POST',body:JSON.stringify(d)});setOpen(false);setEdit(null);setPriceError('');reload();notify(edit?'Listing updated.':'Ingredient added to your catalogue.')}catch(x){setErr(x.message)}finally{setSaving(false)}}

 async function remove(){try{await api(`/listings/${removeTarget.id}`,{method:'DELETE'});setRemoveTarget(null);reload();notify('Listing removed from your catalogue.')}catch(x){setErr(x.message);setRemoveTarget(null)}}

 return <><PageTitle eyebrow="SUPPLIER CATALOGUE" title="Ingredient catalogue" desc="Keep stock, prices, pooled quantity targets and delivery details current." action={<div className="row-actions"><Link className="btn secondary" to="/ingredients">Bulk stock tools</Link><button className="btn primary" onClick={()=>{setEdit(null);setErr('');setPriceError('');setOpen(true)}}><Plus size={16}/> Add ingredient</button></div>}/>{(err||error)&&<div className="alert error" role="alert">{err||error}</div>}<div className="catalogue-note"><div className="note-icon"><Compass size={17}/></div><div><strong>Publish a cooperative price break.</strong><span>Set the combined pooled quantity and discount that make an order worthwhile for your supply business.</span></div></div><section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">YOUR PRODUCTS</div><h3>Listed ingredients <span className="count-pill">{data?.length??'—'}</span></h3></div><button className="filter-btn" onClick={reload}>Refresh <Activity size={14}/></button></div>{data?.length?<div className="table-wrap"><table><thead><tr><th>INGREDIENT</th><th>AVAILABLE STOCK</th><th>PRICE / UNIT</th><th>POOL DEAL</th><th>MOQ</th><th>LEAD TIME</th><th></th></tr></thead><tbody>{data.map(x=><tr key={x.id}><td><strong>{x.ingredient}</strong><small>Listing #{String(x.id).padStart(4,'0')}</small></td><td>{x.stock} {x.unit}</td><td>{fmt(x.price)} / {x.unit}</td><td>{x.pool_discount_min_quantity?`${x.pool_discount_min_quantity} ${x.unit} → ${x.pool_discount_percent}% off`:'No pool discount'}</td><td>{x.moq} {x.unit}</td><td>{x.lead_time_days} days</td><td><button className="quiet-btn" onClick={()=>{setErr('');setPriceError('');setEdit(x);setOpen(true)}}>Edit</button><button className="quiet-btn danger-text" onClick={()=>setRemoveTarget(x)}>Remove</button></td></tr>)}</tbody></table></div>:error?<div className="alert error">{error}</div>:data===null?<div className="loading-inline">Loading your catalogue…</div>:<Empty icon={Boxes} title="Your catalogue is ready" text="Add the ingredients you supply to start receiving compatible requests." action={<button className="btn secondary" onClick={()=>setOpen(true)}><Plus size={15}/> Add an ingredient</button>}/>}</section>{open&&<div className="modal-backdrop" onClick={()=>setOpen(false)}><form className="modal panel" onSubmit={save} onClick={e=>e.stopPropagation()}><div className="panel-head"><div><div className="eyebrow">SUPPLIER LISTING</div><h3>{edit?'Edit ingredient':'Add an ingredient'}</h3></div><button type="button" className="quiet-btn" onClick={()=>setOpen(false)}>Close</button></div>{err&&<div className="alert error" role="alert">{err}</div>}<div className="form-grid"><label>Ingredient<input name="ingredient" defaultValue={edit?.ingredient} required/></label><label>Available stock<input name="stock" type="number" min="0.01" step="any" defaultValue={edit?.stock} required/></label><label>Unit<input name="unit" defaultValue={edit?.unit} placeholder="kg, box, litre…" required/></label><label>Price per unit (INR)<input name="price" type="number" min="0.01" step="any" defaultValue={edit?.price} onChange={e=>setPriceError(validatePositiveDecimal(e.target.value,'price').error)} aria-describedby="listing-price-error" required/>{priceError&&<small className="validation-error" id="listing-price-error" role="alert">{priceError}</small>}<small className="field-hint">Decimal prices are supported and saved as entered.</small></label><label>Minimum order quantity<input name="moq" type="number" min="0" step="any" defaultValue={edit?.moq??0}/></label><label>Lead time in days<input name="lead_time_days" type="number" min="0" defaultValue={edit?.lead_time_days??1}/></label><label>Delivery capacity <small>optional, same unit</small><input name="delivery_capacity" type="number" min="0.01" step="any" defaultValue={edit?.delivery_capacity??''}/></label><label>Minimum pooled quantity to unlock discount<input name="pool_discount_min_quantity" type="number" min="0.01" step="any" defaultValue={edit?.pool_discount_min_quantity??''} placeholder={`e.g. 100 ${edit?.unit||'kg'}`}/><small className="field-hint">This is the supplier's pooled order threshold.</small></label><label>Discount at that target (%)<input name="pool_discount_percent" type="number" min="0.01" max="50" step="0.01" defaultValue={edit?.pool_discount_percent??''} placeholder="e.g. 8"/><small className="field-hint">Maximum 50%; leave both discount fields blank to remove the deal.</small></label></div><div className="form-actions"><button className="btn primary" disabled={saving}>{saving?'Saving…':'Save listing'} <ArrowRight size={15}/></button></div></form></div>}{removeTarget&&<div className="modal-backdrop" onClick={()=>setRemoveTarget(null)}><section className="confirm-dialog panel" role="dialog" aria-modal="true" aria-labelledby="remove-title" onClick={e=>e.stopPropagation()}><div className="confirm-icon"><Boxes size={18}/></div><h3 id="remove-title">Remove this listing?</h3><p>{removeTarget.ingredient} will no longer appear in supplier matches. Existing orders remain unchanged.</p><div className="confirm-actions"><button className="btn secondary" onClick={()=>setRemoveTarget(null)}>Keep listing</button><button className="btn destructive" onClick={remove}>Remove listing</button></div></section></div>}</>

}

function RestaurantDeliveryTracking({orders}){const [tracking,setTracking]=useState([]);const ids=orders.filter(o=>['accepted','preparing','dispatched','delivered'].includes(o.status)).map(o=>o.id).join(',');useEffect(()=>{let active=true;if(!ids){setTracking([]);return}Promise.all(ids.split(',').map(id=>api(`/orders/${id}/delivery`).catch(()=>null))).then(rows=>{if(active)setTracking(rows.filter(Boolean))});return()=>{active=false}},[ids]);if(!tracking.length)return null;return <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">DELIVERY TRACKING</div><h3>Your assigned deliveries</h3><p className="subtle">Each map shows the optimized route and only your own stop details.</p></div></div>{tracking.map(t=><div className="tracking-card" key={t.order_id}><div className="row-actions"><strong>Order #{t.order_id}</strong><Status status={t.delivery_status}/><span className="subtle">{t.partner||'Contracted partner'}</span></div>{t.route?<RouteMap route={t.route} focusOrder={t.order_id}/>:<p className="subtle">Route map appears after CPSID dispatches this delivery and a route is optimized.</p>}</div>)}</section>}
function Orders(){const { user,notify }=useApp(),{data,error,reload}=useLoad('/orders'),[err,setErr]=useState(''),[query,setQuery]=useState(''),[statusFilter,setStatusFilter]=useState('all'),[page,setPage]=useState(1);async function update(id,status){try{await api(`/orders/${id}/status`,{method:'PATCH',body:JSON.stringify({status})});reload();notify(`Order updated: ${status.replaceAll('_',' ')}.`)}catch(x){setErr(x.message)}}const isR=user.role==='restaurant',orders=data||[],statuses=[...new Set(orders.map(o=>o.status).filter(Boolean))],filtered=orders.filter(o=>{const haystack=[o.ingredient,o.supplier,o.restaurant,String(o.id),o.status,o.delivery_status].join(' ').toLowerCase();return haystack.includes(query.trim().toLowerCase())&&(statusFilter==='all'||o.status===statusFilter)}),pageSize=10,pageCount=Math.max(1,Math.ceil(filtered.length/pageSize)),visible=filtered.slice((page-1)*pageSize,page*pageSize);return <><PageTitle eyebrow="PROCUREMENT WORKFLOW" title="Orders & delivery" desc="Track every request from supplier response through delivery." action={<button className="btn secondary" onClick={reload}>Refresh <Activity size={15}/></button>}/>{(error||err)&&<div className="alert error" role="alert">{err||error}</div>}{data?.length>0&&<div className="order-toolbar"><label className="search-field"><Search size={15}/><input aria-label="Search orders" placeholder="Search ingredient, partner or order ID" value={query} onChange={e=>{setQuery(e.target.value);setPage(1)}}/></label><label className="filter-select"><span>Status</span><select value={statusFilter} onChange={e=>{setStatusFilter(e.target.value);setPage(1)}}><option value="all">All statuses</option>{statuses.map(s=><option key={s} value={s}>{s.replaceAll('_',' ')}</option>)}</select></label><span className="subtle order-count">{filtered.length} of {orders.length} orders</span></div>}<section className="panel table-panel">{data?.length?filtered.length?<><div className="table-wrap"><table><thead><tr><th>ORDER</th><th>{isR?'SUPPLIER':'RESTAURANT'}</th><th>QUANTITY</th><th>TOTAL</th><th>STATUS</th><th>DELIVERY</th><th>ACTION</th></tr></thead><tbody>{visible.map(o=><tr key={o.id}><td><strong>{o.ingredient}</strong><small>#{String(o.id).padStart(4,'0')} · {o.created_at?.slice(0,10)}</small></td><td>{isR?o.supplier:o.restaurant}</td><td>{o.quantity} {o.unit}</td><td>{fmt(o.total_price)}</td><td><Status status={o.status}/></td><td><Status status={o.delivery_status}/></td><td><div className="row-actions">{!isR&&o.status==='pending_supplier'&&o.cooperative_deal_id&&<Link className="text-link" to="/models">Review complete pool</Link>}{!isR&&o.status==='pending_supplier'&&!o.cooperative_deal_id&&<><button className="btn tiny-btn primary" onClick={()=>update(o.id,'accepted')}>Accept</button><button className="quiet-btn danger-text" onClick={()=>update(o.id,'rejected')}>Reject</button></>}{!isR&&o.status==='accepted'&&<button className="quiet-btn" onClick={()=>update(o.id,'preparing')}>Preparing</button>}{!isR&&o.status==='preparing'&&<button className="quiet-btn" onClick={()=>update(o.id,'dispatched')}>Dispatch</button>}{!isR&&o.status==='dispatched'&&<button className="quiet-btn" onClick={()=>update(o.id,'delivered')}>Delivered</button>}{isR&&['pending_supplier','accepted'].includes(o.status)&&!o.cooperative_deal_id&&<button className="quiet-btn danger-text" onClick={()=>update(o.id,'cancelled')}>Cancel</button>}{isR&&['pending_supplier','accepted'].includes(o.status)&&o.cooperative_deal_id&&<span className="subtle">Pooled · cancel through the cooperative deal</span>}{(isR&&['delivered','rejected','cancelled'].includes(o.status)||!isR&&['delivered','rejected','cancelled'].includes(o.status))&&'—'}</div></td></tr>)}</tbody></table></div><div className="manager-pager"><small>Showing {(page-1)*pageSize+1}–{Math.min(page*pageSize,filtered.length)} of {filtered.length}</small><button className="btn secondary" disabled={page<=1} onClick={()=>setPage(p=>p-1)}>Previous</button><span className="subtle">Page {page} / {pageCount}</span><button className="btn secondary" disabled={page>=pageCount} onClick={()=>setPage(p=>p+1)}>Next</button></div></>:<Empty icon={Search} title="No matching orders" text="Try another search or clear the status filter." action={<button className="btn secondary" onClick={()=>{setQuery('');setStatusFilter('all');setPage(1)}}>Clear filters</button>}/>:error?<div className="alert error">{error}</div>:data===null?<div className="loading-inline">Loading orders…</div>:<Empty icon={Truck} title="No orders to track" text="When a restaurant requests an offer, the order lifecycle will show up here."/>}</section>{isR&&<RestaurantDeliveryTracking orders={orders}/>}<div className="workflow-steps"><div><span>01</span><strong>Request sent</strong><small>Awaiting supplier response</small></div><ArrowRight size={15}/><div><span>02</span><strong>Accepted</strong><small>Supplier confirms the order</small></div><ArrowRight size={15}/><div><span>03</span><strong>In delivery</strong><small>Preparing → dispatched → delivered</small></div></div></>}

function Models(){
  const {data,error}=useLoad('/ai/models'),{user,notify}=useApp()
  const [fresh,setFresh]=useState(null),[busy,setBusy]=useState(false),[msg,setMsg]=useState('')
  const [radiusKm,setRadiusKm]=useState('5'),[minRestaurants,setMinRestaurants]=useState('2')
  const [pooling,setPooling]=useState(null),[poolingBusy,setPoolingBusy]=useState(false),[poolingError,setPoolingError]=useState(null)
  const [poolDeals,setPoolDeals]=useState([]),[joiningPool,setJoiningPool]=useState(''),[poolDealError,setPoolDealError]=useState('')
  const [supplierPoolDeals,setSupplierPoolDeals]=useState([])
  const [vehicles,setVehicles]=useState([]),[vehicleBusy,setVehicleBusy]=useState(false),[vehicleError,setVehicleError]=useState(''),[editingVehicle,setEditingVehicle]=useState(null)
  const [routeResult,setRouteResult]=useState(null),[routeBusy,setRouteBusy]=useState(false),[routeError,setRouteError]=useState('')

  async function loadRoutingData(){
    if(user.role!=='supplier')return
    setVehicleError('')
    try{
      const [fleet,history,pools]=await Promise.all([api('/delivery/vehicles'),api('/ai/route-optimization/history'),api('/ai/order-pooling/supplier-deals')])
      setVehicles(fleet)
      setSupplierPoolDeals(pools)
      if(history.length&&!routeResult)setRouteResult({model:'VROOM + OpenRouteService',routes:history.flatMap(plan=>plan.routes||[]),unassigned:history.flatMap(plan=>plan.unassigned||[]),assigned_count:history.reduce((n,plan)=>n+(plan.routes||[]).reduce((x,route)=>x+(route.stops||[]).length,0),0),eligible_count:history.reduce((n,plan)=>n+(plan.routes||[]).reduce((x,route)=>x+(route.stops||[]).length,0)+(plan.unassigned||[]).length,0),message:'Showing saved route plans.'})
    }catch(e){setVehicleError(e.message)}
  }

  useEffect(()=>{loadRoutingData()},[user.role])

  async function loadPoolDeals(){if(user.role!=='restaurant')return;try{setPoolDealError('');setPoolDeals(await api('/ai/order-pooling/deals'))}catch(e){setPoolDealError(e.message)}}
  useEffect(()=>{loadPoolDeals()},[user.role])

  async function saveVehicle(event){
    event.preventDefault();setVehicleError('');setVehicleBusy(true)
    const form=event.currentTarget
    const values=Object.fromEntries(new FormData(form))
    values.capacity_weight_kg=Number(values.capacity_weight_kg||0);values.capacity_volume_liters=Number(values.capacity_volume_liters||0)
    try{
      await api(editingVehicle?`/delivery/vehicles/${editingVehicle.id}`:'/delivery/vehicles',{method:editingVehicle?'PUT':'POST',body:JSON.stringify(values)})
      setEditingVehicle(null);form.reset();await loadRoutingData()
    }catch(e){setVehicleError(e.message)}finally{setVehicleBusy(false)}
  }

  async function deactivateVehicle(vehicle){
    setVehicleError('')
    try{await api(`/delivery/vehicles/${vehicle.id}`,{method:'DELETE'});await loadRoutingData()}catch(e){setVehicleError(e.message)}
  }

  async function optimizeRoutes(){
    setRouteError('');setRouteResult(null);setRouteBusy(true)
    try{setRouteResult(await api('/ai/route-optimization',{method:'POST',body:JSON.stringify({})}))}
    catch(e){setRouteError(e.status===401?'Your session expired. Sign in again and retry.':e.status===403?'Route planning is available to Supplier accounts only.':e.status===422||e.status===409?e.message:e.status===503?`Model 3 service unavailable: ${e.message}`:e.message)}
    finally{setRouteBusy(false)}
  }

  async function respondSupplierPool(deal,action){
    setVehicleError('')
    const verb=action==='accept'?'Accept':'Reject'
    if(!window.confirm(`${verb} the complete ${deal.pooled_quantity} ${deal.unit} cooperative order for ${deal.orders.length} restaurants?`))return
    try{
      const result=await api(`/ai/order-pooling/supplier-deals/${deal.deal_id}/${action}`,{method:'POST'})
      notify(action==='accept'?`Accepted the full pool. ${result.accepted_orders} restaurant orders are ready for delivery planning.`:'Rejected the full pool; all restaurant requirements were reopened.')
      await loadRoutingData()
    }catch(e){setVehicleError(e.message)}
  }

  async function refresh(){setBusy(true);setMsg('');try{const r=await api('/ai/models/reload',{method:'POST'});setFresh(r);setMsg(r.map(x=>`${x.name}: ${x.status}${x.detail&&x.status!=='Available'?` — ${x.detail}`:''}`).join(' · '))}catch(e){setMsg(e.message)}finally{setBusy(false)}}

  async function runPooling(event){
    event.preventDefault();setPooling(null);setPoolingError(null)
    const radius=Number(radiusKm),minimum=Number(minRestaurants)
    if(!Number.isFinite(radius)||radius<=0||radius>500){setPoolingError({status:422,message:'Radius must be greater than 0 and no more than 500 km.'});return}
    if(!Number.isInteger(minimum)||minimum<2||minimum>100){setPoolingError({status:422,message:'Minimum restaurants must be a whole number from 2 to 100.'});return}
    const query=new URLSearchParams({radius_km:String(radius),min_restaurants:String(minimum)})
    setPoolingBusy(true)
    try{setPooling(await api(`/ai/order-pooling?${query.toString()}`,{method:'POST'}));await loadPoolDeals()}
    catch(e){setPoolingError({status:e.status||null,message:e.message})}
    finally{setPoolingBusy(false)}
  }

  async function confirmPool(groupId,listingId){
    const key=`${groupId}:${listingId}`;setJoiningPool(key);setPoolDealError('')
    const query=new URLSearchParams({radius_km:String(Number(radiusKm)),min_restaurants:String(Number(minRestaurants))})
    try{
      const result=await api(`/ai/order-pooling/confirm?${query.toString()}`,{method:'POST',body:JSON.stringify({group_id:groupId,listing_id:listingId})})
      await loadPoolDeals();notify(result.message||'Your cooperative pool response was recorded.')
      if(result.status==='sent_to_supplier')setPooling(current=>current?{...current,groups:current.groups.filter(group=>group.group_id!==groupId),allocations:current.allocations.filter(row=>row.group_id!==groupId),supplier_recommendations:current.supplier_recommendations?.filter(row=>row.group_id!==groupId)}:current)
    }catch(e){setPoolDealError(e.status===401?'Your session expired. Sign in again.':e.status===403?'Restaurant accounts only can join pooled purchases.':e.status===409?e.message:e.message)}
    finally{setJoiningPool('')}
  }

  async function withdrawPool(deal){try{await api(`/ai/order-pooling/deals/${deal.deal_id}/participation`,{method:'DELETE'});await loadPoolDeals();notify('Your confirmation was withdrawn. The pool remains open for review.')}catch(e){setPoolDealError(e.message)}}
  async function cancelPool(deal){if(!window.confirm(`Cancel the complete pooled order for ${deal.pooled_quantity} ${deal.unit}? This affects every restaurant and restores the supplier's reserved stock.`))return;try{const result=await api(`/ai/order-pooling/deals/${deal.deal_id}/cancel`,{method:'POST'});await loadPoolDeals();notify(result.message)}catch(e){setPoolDealError(e.message)}}

  const ownAllocations=(pooling?.allocations||[]).filter(row=>String(row.restaurant_id)===String(user.id))
  const ownUnpooled=(pooling?.unpooled||[]).filter(row=>String(row.restaurant_id)===String(user.id))
  const visibleGroupIds=new Set(ownAllocations.map(row=>row.group_id))
  const visibleGroups=(pooling?.groups||[]).filter(row=>visibleGroupIds.has(row.group_id))
  const visibleRecommendations=(pooling?.supplier_recommendations||[]).filter(row=>visibleGroupIds.has(row.group_id))
  const locationIsSet=user.latitude!=null&&user.longitude!=null
  const locationText=locationIsSet?`${Number(user.latitude).toFixed(5)}, ${Number(user.longitude).toFixed(5)}`:'Location not set'
  const poolingErrorHint=poolingError?.status===401?'Your session may have expired. Sign in again and retry.':poolingError?.status===403?'This operation is available to Restaurant accounts only.':poolingError?.status===422?'Check the radius and minimum restaurant values, then try again.':poolingError?.status===503?'Model 2 is currently unavailable. Reload model health and try again.':''

  return <>
    <PageTitle eyebrow="AI INTEGRATION" title="Model status" desc="Transparent status for registered models. Predictions only run after a trusted artifact loads and passes its adapter health check." action={user.role==='admin'?null:<button className="btn primary" onClick={refresh} disabled={busy}><Activity size={15}/>{busy?'Checking…':'Reload & health check'}</button>}/>
    {user.role==='admin'&&<div className="callout"><ShieldCheck size={17}/><span>Administrator view is read-only. Model reload and prediction controls remain available to Restaurant or Supplier accounts.</span></div>}
    {msg&&<div className={`alert ${msg.includes('Error:')?'error':'success'}`} role="status">{msg}</div>}
    {error&&<div className="alert error">{error}</div>}
    <div className="ai-banner"><div className="ai-banner-icon"><Sparkles size={20}/></div><div><strong>Models stay in control.</strong><span>Only configured adapters are loaded. Model files are never retrained or repeatedly loaded per request.</span></div><span className="soft-tag">REGISTRY CONNECTED</span></div>
    <div className="model-grid">{(fresh||data)?.map((m,i)=><article className="panel model-card" key={m.name}><div className="model-top"><div className={`model-symbol model-${i}`}><IconForModel index={i}/></div><ModelStatus state={m.status}/></div><div className="model-kind">MODEL {String(i+1).padStart(2,'0')} · {m.version}</div><h3>{m.name.replaceAll('_',' ')}</h3><p>{m.purpose}</p><div className="model-state">{m.detail}</div><div className="model-path"><span>{m.name==='order_pooling'||m.name==='route_optimization'?'MODEL DIRECTORY':'REGISTERED ARTIFACT'}</span><code>{m.model_file}</code></div>{i===0&&<div className="metrics"><div><span>Historical MAE</span><strong>0.5866</strong></div><div><span>Historical RMSE</span><strong>0.7535</strong></div><div><span>Historical WAPE</span><strong>39.94%</strong></div><small>Past evaluation only; production accuracy is not guaranteed.</small></div>}</article>)}{!(fresh||data)&&!error&&<div className="panel loading-inline">Loading registry status…</div>}</div>

    <section className="panel form-panel">
      <div className="panel-head"><div><div className="eyebrow">MODEL 2 · COOPERATIVE ORDER POOLING</div><h3>Location-based ingredient pooling</h3><p className="subtle">Find nearby restaurants with matching open requirements. The request uses your saved profile location and does not change procurement records.</p></div><ModelStatus state={(fresh||data)?.find(model=>model.name==='order_pooling')?.status||'Checking'}/></div>
      {user.role==='restaurant'?<>
        <div className="catalogue-note"><div className="note-icon"><Compass size={17}/></div><div><strong>{user.business_name} location</strong><span>{locationText}{locationIsSet?' · from your saved business profile':` · update it in Business profile to join location clusters`}</span></div>{!locationIsSet&&<Link className="text-link" to="/profile">Edit profile <ArrowRight size={14}/></Link>}</div>
        <form onSubmit={runPooling}>
          <div className="form-grid"><label>Location radius (km)<input aria-label="Location radius in kilometers" type="number" min="0.01" max="500" step="any" value={radiusKm} onChange={e=>setRadiusKm(e.target.value)}/><small className="field-hint">Backend default: 5 km</small></label><label>Minimum restaurants<input aria-label="Minimum restaurants for a pool" type="number" min="2" max="100" step="1" value={minRestaurants} onChange={e=>setMinRestaurants(e.target.value)}/><small className="field-hint">Backend default: 2</small></label></div>
          <div className="form-actions"><button className="btn primary" disabled={poolingBusy}>{poolingBusy?'Finding cooperative pools…':'Run cooperative pooling'}<ArrowRight size={15}/></button></div>
        </form>
        {poolingBusy&&<div className="loading-inline" role="status">Reading open requirements and clustering restaurant locations…</div>}
        {poolingError&&<div className="alert error" role="alert"><strong>{poolingError.status?`Request failed (${poolingError.status})`:'Request failed'}</strong><div>{poolingError.message}</div>{poolingErrorHint&&<small>{poolingErrorHint}</small>}</div>}
        {poolDealError&&<div className="alert error" role="alert">{poolDealError}</div>}
        {poolDeals.length>0&&<section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">COOPERATIVE CHECKOUT</div><h3>Pool confirmations</h3><p className="subtle">The supplier receives pooled orders only after each restaurant confirms.</p></div></div><div className="table-wrap"><table><thead><tr><th>ITEM</th><th>POOLED QUANTITY</th><th>SUPPLIER</th><th>DISCOUNT</th><th>CONFIRMATIONS</th><th>ACTION</th></tr></thead><tbody>{poolDeals.map(deal=><tr key={deal.deal_id}><td><strong>{deal.ingredient}</strong><small>{deal.your_requirement_ids.map(id=>`#${id}`).join(', ')} · deliver {deal.delivery_date}</small></td><td>{deal.pooled_quantity} {deal.unit}</td><td>{deal.supplier}</td><td>{deal.discount_percent}% · {fmt(deal.discounted_unit_price)}/{deal.unit}</td><td>{deal.status==='accepted'?'Supplier accepted':`${deal.accepted_restaurants} / ${deal.required_restaurants}`}</td><td>{deal.status==='accepted'?<button className="quiet-btn danger-text" onClick={()=>cancelPool(deal)}>Cancel full pool</button>:deal.you_confirmed?<button className="quiet-btn danger-text" onClick={()=>withdrawPool(deal)}>Withdraw confirmation</button>:<button className="btn secondary" disabled={!!joiningPool} onClick={()=>confirmPool(deal.group_id,deal.listing_id)}>{joiningPool?'Saving…':'Confirm & join pool'}</button>}</td></tr>)}</tbody></table></div></section>}
        {pooling&&<>
          <div className="alert success" role="status">AI-assisted pooling complete{pooling.message?` · ${pooling.message}`:''}</div>
          <div className="metrics"><div><span>Pooled groups</span><strong>{visibleGroups.length}</strong></div><div><span>Your allocations</span><strong>{ownAllocations.length}</strong></div><div><span>Your unpooled requests</span><strong>{ownUnpooled.length}</strong></div><small>Group totals include participating restaurants; allocation rows below are restricted to your account.</small></div>
          <section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">COOPERATIVE TOTALS</div><h3>Pooled ingredient groups</h3></div></div>{visibleGroups.length?<div className="table-wrap"><table><thead><tr><th>CLUSTER</th><th>INGREDIENT</th><th>POOLED QUANTITY</th><th>RESTAURANTS</th><th>DELIVER BY</th></tr></thead><tbody>{visibleGroups.map(group=><tr key={group.group_id}><td>Cluster {Number(group.cluster_id)+1}</td><td><strong>{group.ingredient}</strong><small>{group.requirement_count} requirements</small></td><td>{group.total_pooled_quantity} {group.unit}</td><td>{group.restaurant_count}</td><td>{group.delivery_date}</td></tr>)}</tbody></table></div>:<Empty icon={Boxes} title="No pooled groups for your requirements" text="Matching open requests from enough nearby restaurants are needed to form a group."/>}</section>
          {visibleRecommendations.length>0&&<section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">SUPPLIER MATCHING</div><h3>Best suppliers for pooled demand</h3><p className="subtle">Ranks eligible nearby listings by hitting the supplier's pooled discount target, then pooled cost, supplier distance, and lead time.</p></div></div>{visibleRecommendations.map(rec=>{const group=visibleGroups.find(item=>item.group_id===rec.group_id),deal=poolDeals.find(item=>item.group_id===rec.group_id);return <div key={rec.group_id} className="table-wrap"><h4>{group?.ingredient} · {group?.total_pooled_quantity} {group?.unit}</h4>{deal?<p className="subtle">{deal.supplier} selected · confirm below to join the same supplier deal.</p>:rec.candidates?.length?<table><thead><tr><th>RANK</th><th>SUPPLIER</th><th>DISTANCE</th><th>PRICE / UNIT</th><th>POOL TARGET</th><th>EST. SAVING</th><th/></tr></thead><tbody>{rec.candidates.map((candidate,index)=><tr key={candidate.listing_id}><td>{index===0?'Best match':`Option ${index+1}`}</td><td><strong>{candidate.supplier}</strong><small>{candidate.ranking_reason}</small></td><td>{candidate.supplier_distance_km} km</td><td>{fmt(candidate.discounted_unit_price)}{candidate.discount_percent>0&&<small>was {fmt(candidate.unit_price)}</small>}</td><td>{candidate.discount_target_quantity?`${candidate.discount_target_quantity} ${group?.unit} · ${candidate.discount_target_hit?'Hit':'Not hit'}${candidate.discount_target_hit?` (${candidate.discount_percent}% off)`:''}`:'No volume discount set'}</td><td>{fmt(candidate.estimated_savings)}</td><td><button className="btn secondary" disabled={!!joiningPool} onClick={()=>confirmPool(rec.group_id,candidate.listing_id)}>{joiningPool===`${rec.group_id}:${candidate.listing_id}`?'Confirming…':'Choose & confirm'}</button></td></tr>)}</tbody></table>:<div className="empty-state">{rec.reason}</div>}</div>})}</section>}
          <section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">YOUR ALLOCATION</div><h3>Restaurant-wise allocation details</h3></div></div>{ownAllocations.length?<div className="table-wrap"><table><thead><tr><th>REQUIREMENT</th><th>INGREDIENT</th><th>YOUR QUANTITY</th><th>DELIVERY DATE</th></tr></thead><tbody>{ownAllocations.map(row=><tr key={`${row.group_id}-${row.requirement_id}`}><td>#{row.requirement_id}</td><td><strong>{row.ingredient}</strong></td><td>{row.quantity} {row.unit}</td><td>{row.delivery_date}</td></tr>)}</tbody></table></div>:<Empty icon={ShoppingBag} title="No allocations for this restaurant" text="Your requirement allocations will appear here when they join a cooperative pool."/>}</section>
          <section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">NOT POOLED</div><h3>Your unpooled requirements</h3></div></div>{ownUnpooled.length?<div className="table-wrap"><table><thead><tr><th>REQUIREMENT</th><th>REASON</th></tr></thead><tbody>{ownUnpooled.map(row=><tr key={row.requirement_id}><td>#{row.requirement_id}</td><td>{row.reason}</td></tr>)}</tbody></table></div>:<Empty icon={ShieldCheck} title="No unpooled requirements" text="There are no unpooled requests for your account in this result."/>}</section>
        </>}
      </>:<><div className="callout"><ShieldCheck size={17}/><span>Restaurants choose their share of a recommended pool. Confirmed cooperative orders appear here so you can review the pooled target and fulfilment demand.</span></div>{supplierPoolDeals.length>0&&<section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">CONFIRMED COOPERATIVE ORDERS</div><h3>Pool targets reached</h3><p className="subtle">Accepting reserves stock for the entire group; rejecting reopens every participating requirement.</p></div></div><div className="table-wrap"><table><thead><tr><th>INGREDIENT</th><th>POOLED QTY</th><th>DELIVER BY</th><th>DISCOUNT</th><th>RESTAURANT ALLOCATIONS</th><th>ACTION</th></tr></thead><tbody>{supplierPoolDeals.map(deal=><tr key={deal.deal_id}><td><strong>{deal.ingredient}</strong><small>Deal #{deal.deal_id}</small></td><td>{deal.pooled_quantity} {deal.unit}</td><td>{deal.delivery_date}</td><td>{deal.discount_percent}% · {fmt(deal.unit_price)}/{deal.unit}</td><td>{deal.orders.map(order=><div key={order.id}>{order.restaurant}: {order.quantity} {order.unit} · Order #{order.id}</div>)}</td><td><div className="row-actions"><button className="btn tiny-btn primary" onClick={()=>respondSupplierPool(deal,'accept')}>Accept all</button><button className="quiet-btn danger-text" onClick={()=>respondSupplierPool(deal,'reject')}>Reject all</button></div></td></tr>)}</tbody></table></div></section>}</>}
    </section>

    {user.role==='supplier'&&<section className="panel form-panel">
      <div className="panel-head"><div><div className="eyebrow">MODEL 3 · VROOM + OPENROUTESERVICE</div><h3>Delivery fleet & route optimization</h3><p className="subtle">Assign accepted supplier orders to your vehicles, validate capacity, and optimize multi-stop delivery routes by delivery date.</p></div><ModelStatus state={(fresh||data)?.find(model=>model.name==='route_optimization')?.status||'Checking'}/></div>
      <div className="catalogue-note"><div className="note-icon"><Compass size={17}/></div><div><strong>{user.business_name} dispatch location</strong><span>{user.latitude!=null&&user.longitude!=null?`${Number(user.latitude).toFixed(5)}, ${Number(user.longitude).toFixed(5)} · saved profile coordinates`:'Set latitude and longitude in Business profile before route planning.'}</span></div>{(user.latitude==null||user.longitude==null)&&<Link className="text-link" to="/profile">Edit profile <ArrowRight size={14}/></Link>}</div>
      {vehicleError&&<div className="alert error" role="alert">{vehicleError}</div>}
      <form key={editingVehicle?.id||'new-vehicle'} onSubmit={saveVehicle}>
        <h4>{editingVehicle?'Update delivery vehicle':'Add a delivery vehicle'}</h4>
        <div className="form-grid"><label>Vehicle / delivery partner name<input name="name" required minLength="2" maxLength="120" defaultValue={editingVehicle?.name||''} placeholder="Van 1"/></label><label>Maximum weight (kg)<input name="capacity_weight_kg" type="number" min="0" step="any" defaultValue={editingVehicle?.capacity_weight_kg||0}/></label><label>Maximum volume (liters)<input name="capacity_volume_liters" type="number" min="0" step="any" defaultValue={editingVehicle?.capacity_volume_liters||0}/></label></div>
        <small className="field-hint">Set at least one capacity. Order units supported for routing: kg, g, mg, tonne, L and ml. Up to three active vehicles per supplier.</small>
        <div className="form-actions"><button className="btn secondary" disabled={vehicleBusy}>{vehicleBusy?'Saving vehicle…':editingVehicle?'Save vehicle':'Add vehicle'} <Plus size={15}/></button>{editingVehicle&&<button type="button" className="quiet-btn" onClick={()=>setEditingVehicle(null)}>Cancel edit</button>}</div>
      </form>
      <div className="panel-head"><div><div className="eyebrow">YOUR FLEET</div><h3>Active and archived vehicles</h3></div><button className="filter-btn" onClick={loadRoutingData}>Refresh <Activity size={14}/></button></div>
      {vehicles.length?<div className="table-wrap"><table><thead><tr><th>VEHICLE</th><th>WEIGHT CAPACITY</th><th>VOLUME CAPACITY</th><th>STATUS</th><th>ACTION</th></tr></thead><tbody>{vehicles.map(vehicle=><tr key={vehicle.id}><td><strong>{vehicle.name}</strong></td><td>{vehicle.capacity_weight_kg} kg</td><td>{vehicle.capacity_volume_liters} L</td><td><Status status={vehicle.active?'active':'archived'}/></td><td>{vehicle.active&&<div className="row-actions"><button className="quiet-btn" onClick={()=>setEditingVehicle(vehicle)}>Edit</button><button className="quiet-btn danger-text" onClick={()=>deactivateVehicle(vehicle)}>Deactivate</button></div>}</td></tr>)}</tbody></table></div>:<Empty icon={Truck} title="No delivery vehicles configured" text="Add vehicle capacities before assigning accepted deliveries to optimized routes."/>}
      <div className="form-actions"><button className="btn primary" onClick={optimizeRoutes} disabled={routeBusy||vehicles.filter(vehicle=>vehicle.active).length===0||((fresh||data)?.find(model=>model.name==='route_optimization')?.status!=='Available')}>{routeBusy?'Optimizing delivery routes…':'Assign vehicles & optimize routes'} <RouteIcon size={15}/></button><button className="btn secondary" onClick={()=>{setBusy(true);api('/ai/models/reload',{method:'POST'}).then(setFresh).catch(e=>setRouteError(e.message)).finally(()=>setBusy(false))}} disabled={busy}><Activity size={15}/> Load Model 3</button></div>
      {routeBusy&&<div className="loading-inline" role="status">Checking accepted orders, vehicle capacity and road-network routes…</div>}
      {routeError&&<div className="alert error" role="alert">{routeError}</div>}
      {routeResult&&<>
        <div className="metrics"><div><span>Assigned deliveries</span><strong>{routeResult.assigned_count||0}</strong></div><div><span>Eligible orders</span><strong>{routeResult.eligible_count||0}</strong></div><div><span>Unassigned</span><strong>{routeResult.unassigned?.length||0}</strong></div><small>{routeResult.message||'Each vehicle route is constrained by configured weight and volume capacities. Routes are optimized independently per delivery date.'}</small></div>
        {routeResult.routes?.length?routeResult.routes.map((route,index)=><section className="panel table-panel" key={`${route.vehicle_id}-${route.route_date}-${index}`}><div className="panel-head"><div><div className="eyebrow">{route.route_date}</div><h3>{route.vehicle_name} · {route.stops.length} stops</h3><p className="subtle">{route.distance_km==null?'Distance unavailable':`${route.distance_km} km`} · {route.travel_minutes==null?'Travel time unavailable':`${route.travel_minutes} minutes`}</p></div></div><RouteMap route={route}/><div className="table-wrap"><table><thead><tr><th>STOP</th><th>RESTAURANT</th><th>INGREDIENT</th><th>DELIVERY</th></tr></thead><tbody>{route.stops.map(stop=><tr key={stop.order_id}><td>{stop.stop_order}</td><td><strong>{stop.restaurant}</strong><small>Order #{stop.order_id}</small></td><td>{stop.ingredient}</td><td>{stop.quantity} {stop.unit}</td></tr>)}</tbody></table></div></section>):<Empty icon={RouteIcon} title="No vehicle routes returned" text="Add accepted orders with supported units and valid restaurant locations to create routes."/>}
        {routeResult.unassigned?.length>0&&<section className="panel table-panel"><div className="panel-head"><div><div className="eyebrow">NEEDS REVIEW</div><h3>Unassigned deliveries</h3></div></div><div className="table-wrap"><table><thead><tr><th>ORDER</th><th>RESTAURANT</th><th>INGREDIENT</th><th>REASON</th></tr></thead><tbody>{routeResult.unassigned.map(item=><tr key={item.order_id}><td>#{item.order_id}</td><td>{item.restaurant}</td><td>{item.ingredient} · {item.quantity} {item.unit}</td><td>{item.reason}</td></tr>)}</tbody></table></div></section>}
      </>}
    </section>}

    <div className="callout"><ShieldCheck size={17}/><span>Forecast outputs estimate product units sold. They do not directly predict ingredient quantities. Recipe-based calculations require validated recipes and unit conversions.</span></div>
  </>
}

function ModelStatus({state}){const cls=state?.toLowerCase().replaceAll(' ','-');return <span className={`model-status ${cls}`}><i/>{state}</span>}

function IconForModel({index}){return [<ChartNoAxesCombined size={18}/>,<Boxes size={18}/>,<Truck size={18}/>][index]||<Sparkles size={18}/>}

function Forecast() {

  const { user } = useApp(), { data: models, reload: reloadModels } = useLoad('/ai/models')

  const [error, setError] = useState(''), [result, setResult] = useState(null), [loading, setLoading] = useState(false), [reloading, setReloading] = useState(false), [saved, setSaved] = useState('')

  const model = models?.find(x => x.name === 'demand_forecasting')

  async function reloadModel() { setReloading(true); setError(''); try { const r = await api('/ai/models/reload', { method: 'POST' }); reloadModels(); const state = r.find(x => x.name === 'demand_forecasting'); if (state?.status !== 'Available') setError(state?.detail || 'Forecast model is unavailable.') } catch (e) { setError(e.message) } finally { setReloading(false) } }

  async function saveRecord(e, path, transform = x => x) { e.preventDefault(); setError(''); setSaved(''); const form=e.currentTarget; const payload=transform(Object.fromEntries(new FormData(form))); try { await api(path,{method:path.endsWith('/inventory')?'PUT':'POST',body:JSON.stringify(payload)}); form.reset(); setSaved('Record saved to your restaurant account.'); } catch(e) { setError(e.message) } }

  async function submitForecast() { setLoading(true); setError(''); setResult(null); try { setResult(await api('/ai/ingredient-forecast',{method:'POST',body:JSON.stringify({})})) } catch(e) { setError(e.message) } finally { setLoading(false) } }

  const num = x => Number(x)

  return <><PageTitle eyebrow="DEMAND PLANNING" title="Ingredient demand forecast" desc="Forecast seven days of ingredient demand from recorded daily sales and verified recipes." action={<button className="btn secondary" onClick={reloadModel} disabled={reloading}><Activity size={15}/>{reloading?'Checking…':'Load Model 1'}</button>}/>

    <div className="forecast-note"><Sparkles size={17}/><span>Model 1 recursively forecasts product servings. Only your explicit sales records and restaurant-verified recipe mappings are used.</span></div>

    {error&&<div className="alert error" role="alert">{error}</div>}{saved&&<div className="alert success" role="status">{saved}</div>}

    <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">MODEL STATUS</div><h3>Demand forecasting · Random Forest</h3><p className="subtle">{model?.detail||'Checking registered artifact…'}</p></div><ModelStatus state={model?.status||'Checking'}/></div>

      <button className="btn primary" onClick={submitForecast} disabled={loading||model?.status!=='Available'}>{loading?'Calculating…':'Generate 7-day ingredient forecast'}<ArrowRight size={15}/></button>

    </section>

    {result&&<><div className="forecast-note"><ShieldCheck size={17}/><span>{result.method} · horizon: {result.horizon_days} days · safety stock defaults to zero unless configured.</span></div>

      {result.warnings?.map((w,i)=><div className="model-unavailable" role="status" key={i}><strong>Data limitation</strong><span>{w}</span></div>)}

      {result.ingredients?.length>0?<section className="panel recent-panel"><div className="panel-head"><div><div className="eyebrow">INGREDIENT PLAN</div><h3>Predicted demand and purchase suggestions</h3></div></div><div className="table-wrap"><table><thead><tr><th>INGREDIENT</th><th>7-DAY DEMAND</th><th>USABLE STOCK</th><th>CONFIRMED INCOMING</th><th>SUGGESTED PURCHASE</th></tr></thead><tbody>{result.ingredients.map(x=><React.Fragment key={x.ingredient}><tr><td><strong>{x.ingredient}</strong><small>Safety stock: {x.safety_stock} {x.unit}</small></td><td>{x.total_demand.toFixed(2)} {x.unit}</td><td>{x.usable_stock==null?'Unavailable':`${x.usable_stock.toFixed(2)} ${x.unit}`}</td><td>{x.confirmed_incoming.toFixed(2)} {x.unit}</td><td>{x.suggested_purchase==null?'Unavailable':`${x.suggested_purchase.toFixed(2)} ${x.unit}`}</td></tr><tr><td colSpan="5"><small>{x.daily_demand.map(d=>`${d.date}: ${d.quantity.toFixed(2)} ${x.unit}`).join(' · ')}</small></td></tr></React.Fragment>)}</tbody></table></div></section>:<div className="empty"><div className="empty-icon"><Boxes size={20}/></div><strong>No reliable ingredient forecast yet</strong><p>Provide continuous sales records and verify product recipes below. No missing data is treated as zero.</p></div>}</>}

    <section className="panel form-panel"><div className="panel-head"><div><div className="eyebrow">SOURCE RECORDS</div><h3>Record actual sales, recipes and stock</h3><p className="subtle">All records are scoped to {user.business_name}. Enter a daily row for every date; record zero explicitly when sales were zero.</p></div></div>

      <form onSubmit={e=>saveRecord(e,'/ai/sales',d=>({...d,units_sold:num(d.units_sold)}))}><h4>Daily product sales</h4><div className="form-grid"><label>Model outlet code<input name="outlet_code" required maxLength="120" placeholder="Outlet identifier used by Model 1"/></label><label>Product ID<input name="product_id" type="number" min="0" step="1" required/></label><label>Sales date<input name="sales_date" type="date" required/></label><label>Units sold<input name="units_sold" type="number" min="0" step="any" required/><small className="field-hint">Fractional quantities are accepted.</small></label></div><div className="form-actions"><button className="btn secondary">Save sales day</button></div></form>

      <form onSubmit={e=>saveRecord(e,'/ai/recipes',d=>({...d,quantity_per_serving:num(d.quantity_per_serving),verified:Boolean(d.verified)}))}><h4>Recipe / bill of materials</h4><div className="form-grid"><label>Product ID<input name="product_id" type="number" min="0" step="1" required/></label><label>Ingredient<input name="ingredient" required maxLength="160"/></label><label>Quantity per serving<input name="quantity_per_serving" type="number" min="0.000001" step="any" required/></label><label>Unit<input name="unit" required placeholder="g, kg, ml, L, each"/></label></div><label className="field-hint"><input name="verified" type="checkbox"/> I confirm this mapping matches the restaurant's measured recipe.</label><div className="form-actions"><button className="btn secondary">Save recipe mapping</button></div></form>

      <form onSubmit={e=>saveRecord(e,'/ai/inventory',d=>({...d,current_stock:num(d.current_stock),reserved_stock:num(d.reserved_stock||0),safety_stock:num(d.safety_stock||0)}))}><h4>Current ingredient inventory</h4><div className="form-grid"><label>Ingredient<input name="ingredient" required maxLength="160"/></label><label>Unit<input name="unit" required/></label><label>Current stock<input name="current_stock" type="number" min="0" step="any" required/></label><label>Reserved stock<input name="reserved_stock" type="number" min="0" step="any" defaultValue="0"/></label><label>Safety stock<input name="safety_stock" type="number" min="0" step="any" defaultValue="0"/></label></div><div className="form-actions"><button className="btn secondary">Save inventory</button></div></form>

    </section>

    <div className="forecast-disclaimer"><ShieldCheck size={15}/><span>Forecast requires 14 consecutive explicitly recorded sales days for each product. Missing dates, unverified BOM rows and incompatible units are excluded with warnings. Only accepted, preparing and dispatched procurement orders count as confirmed incoming.</span></div>

  </>

}

function Profile(){const {user,setUser}=useApp(),[msg,setMsg]=useState(''),[err,setErr]=useState('');async function save(e){e.preventDefault();const d=Object.fromEntries(new FormData(e.currentTarget));for(const x of ['latitude','longitude'])d[x]=d[x]?Number(d[x]):null;try{const updated=await api('/me',{method:'PATCH',body:JSON.stringify(d)});setUser(updated);setMsg('Business profile saved.');setErr('')}catch(x){setErr(x.message);setMsg('')}}return <><PageTitle eyebrow="ACCOUNT SETTINGS" title="Business profile" desc="Saved business and delivery location details for your CPSID workspace."/>{msg&&<div className="alert success">{msg}</div>}{err&&<div className="alert error">{err}</div>}<form className="panel form-panel profile-form" onSubmit={save}><div className="panel-head"><div><div className="eyebrow">BUSINESS DETAILS</div><h3>How suppliers see your business</h3></div><span className="role-tag">{user.role}</span></div><div className="form-grid"><label>Business name<input name="business_name" defaultValue={user.business_name} required/></label><label>Account email<input value={user.email} disabled/></label><label>Phone<input name="phone" defaultValue={user.phone||''} placeholder="Contact number"/></label><label>Street address<input name="address" defaultValue={user.address||''} placeholder="Street and building"/></label><label>City<input name="city" defaultValue={user.city||''}/></label><label>State<input name="state" defaultValue={user.state||''}/></label><label>PIN code<input name="pin_code" defaultValue={user.pin_code||''}/></label><label>Latitude<input name="latitude" type="number" step="any" min="-90" max="90" defaultValue={user.latitude??''}/></label><label>Longitude<input name="longitude" type="number" step="any" min="-180" max="180" defaultValue={user.longitude??''}/></label></div><div className="form-actions"><button className="btn primary">Save profile <ArrowRight size={15}/></button></div></form></>}



export default App

