const UNITS = ["B", "KB", "MB", "GB"];

export function formatBytes(bytes?: number | null) {
  if (bytes === null || bytes === undefined) return "-";
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${parseFloat(value.toFixed(1))} ${UNITS[unit]}`;
}
