const integerFormat = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 0 });

export function formatTwd(amount: bigint): string {
  return amount < 0n
    ? `−NT$${integerFormat.format(-amount)}`
    : `NT$${integerFormat.format(amount)}`;
}

export function parseAmount(value: string): bigint | null {
  const digits = value.trim();
  if (!/^\d{1,18}$/.test(digits)) {
    return null;
  }

  const amount = BigInt(digits);
  return amount > 0n ? amount : null;
}

const taipeiDateFormat = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Taipei',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

export function taipeiDate(now = new Date()): string {
  return taipeiDateFormat.format(now);
}
