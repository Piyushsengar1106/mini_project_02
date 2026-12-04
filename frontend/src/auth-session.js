export function clearCpsidSession(storage = localStorage) {
  storage.removeItem('cpsid_token')
}

export function saveCpsidSession(token, storage = localStorage) {
  storage.setItem('cpsid_token', token)
}

export function roleMismatchMessage(selectedRole, accountRole) {
  if (selectedRole === accountRole) return ''
  const label = role => ({ restaurant: 'Restaurant', supplier: 'Supplier', admin: 'Administrator' }[role] || 'unknown role')
  return `This email belongs to a ${label(accountRole)} account. Select ${label(accountRole)} and sign in again.`
}
