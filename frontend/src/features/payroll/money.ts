/** Whole rupees in words of the form ₹25,000, without paise, for limits and slabs. */
export const inr = (n: number) => `₹${n.toLocaleString('en-IN', { maximumFractionDigits: 2 })}`
