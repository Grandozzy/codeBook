// Used by checkout to compute what the customer is charged.
export function chargeAmount(price: number, quantity: number, taxRate: number): number {
  const subtotal = price * quantity;
  return subtotal + subtotal * taxRate;
}
