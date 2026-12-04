const inr = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})

const wholeInr = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  minimumFractionDigits: 0,
  maximumFractionDigits: 0,
})

export const formatInr = value => inr.format(value ?? 0)
export const formatWholeInr = value => wholeInr.format(value ?? 0)
export const formatBudgetInr = value => Number.isInteger(Number(value)) ? wholeInr.format(value ?? 0) : inr.format(value ?? 0)
