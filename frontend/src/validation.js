export function validateOptionalWholeRupees(value) {
  if (value === '' || value === null || value === undefined) return { value: null, error: '' }
  const amount = Number(value)
  if (!Number.isSafeInteger(amount) || amount < 1) {
    return { value: null, error: 'Enter a whole-rupee budget of at least ₹1.' }
  }
  return { value: amount, error: '' }
}

export function validatePositiveDecimal(value, label = 'Amount') {
  const amount = Number(value)
  if (value === '' || !Number.isFinite(amount) || amount <= 0) {
    return { value: null, error: `Enter a valid ${label.toLowerCase()} greater than zero.` }
  }
  return { value: amount, error: '' }
}

export function validatePositiveQuantity(value) {
  const quantity = Number(value)
  if (value === '' || !Number.isFinite(quantity) || quantity <= 0) {
    return { value: null, error: 'Enter a quantity greater than zero.' }
  }
  return { value: quantity, error: '' }
}
